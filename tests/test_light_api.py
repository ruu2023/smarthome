"""照明 API のテスト。Meross には接続せず、偽の機器を使う。"""
import asyncio
import importlib.util
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import dotenv
import meross_iot.device_factory
import meross_iot.http_api
import meross_iot.manager
import pytest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
HEADERS = {"X-Secret-Token": "test-token"}


class EmptyMessageError(Exception):
    def __str__(self):
        return ""


class FakeLight:
    name = "fake"
    uuid = "fake-uuid"

    def __init__(self):
        self.started = []
        self.finished = []
        self.active = 0
        self.max_active = 0
        self.hang_on = set()
        self.error = None
        self.delay = 0.02
        self.background_done = threading.Event()

    async def _command(self, name):
        self.started.append(name)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.error:
                raise self.error
            if name in self.hang_on:
                await asyncio.Event().wait()
            await asyncio.sleep(self.delay)
            self.finished.append(name)
        finally:
            self.active -= 1

    async def async_turn_on(self, channel=0):
        await self._command("on")

    async def async_turn_off(self, channel=0):
        # meross_iot が接続直後に始める裏の処理の代わり
        async def background():
            await asyncio.sleep(0.05)
            self.background_done.set()

        self._background = asyncio.ensure_future(background())
        await self._command("off")

    async def async_set_light_color(self, channel=0, luminance=None, temperature=None):
        if luminance is not None:
            await self._command(f"brightness={luminance}")
        else:
            await self._command(f"temperature={temperature}")


@pytest.fixture()
def env(monkeypatch):
    """接続に使う部品をすべて偽物に替えてから app.py を読み込む。"""
    light = FakeLight()
    init_gate = threading.Event()

    class FakeHttpClient:
        @classmethod
        async def async_from_user_password(cls, **kwargs):
            while not init_gate.is_set():
                await asyncio.sleep(0.005)
            return cls()

        async def async_list_devices(self):
            return [SimpleNamespace(device_type="msl210")]

    class FakeManager:
        def __init__(self, http_client):
            self.devices = []
            self._device_registry = SimpleNamespace(enroll_device=self.devices.append)

        async def async_init(self):
            pass

        def find_devices(self, device_type):
            return list(self.devices)

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(meross_iot.http_api, "MerossHttpClient", FakeHttpClient)
    monkeypatch.setattr(meross_iot.manager, "MerossManager", FakeManager)
    monkeypatch.setattr(
        meross_iot.device_factory, "build_meross_device_from_abilities", lambda **kwargs: light
    )
    monkeypatch.setenv("SMARTHOME_TOKEN", HEADERS["X-Secret-Token"])
    monkeypatch.setenv("SCHEDULER_DATABASE_URL", "sqlite:///:memory:")

    spec = importlib.util.spec_from_file_location("app_under_test", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def post(path, value=None):
        body = {} if value is None else {"value": value}
        return module.app.test_client().post(path, json=body, headers=HEADERS)

    def finish_init():
        init_gate.set()
        deadline = time.monotonic() + 5
        while not module._meross_initialized:
            assert time.monotonic() < deadline, "初期化が終わらない"
            time.sleep(0.005)

    yield SimpleNamespace(module=module, light=light, post=post, finish_init=finish_init)

    finish_init()
    module.scheduler.shutdown()
    if module._meross_loop.is_running():
        async def cancel_background():
            for task in asyncio.all_tasks() - {asyncio.current_task()}:
                task.cancel()

        asyncio.run_coroutine_threadsafe(cancel_background(), module._meross_loop).result(timeout=5)
        module._meross_loop.call_soon_threadsafe(module._meross_loop.stop)
    module.init_thread.join(timeout=5)


def wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_returns_202_while_initializing(env):
    for path, value in [("/light/on", None), ("/light/off", None),
                        ("/light/brightness", 50), ("/light/temperature", 50)]:
        response = env.post(path, value)
        assert response.status_code == 202
        assert response.get_data(as_text=True) == "Merossを初期化中です。もう一度お試しください。"
    assert env.light.started == []


def test_success_responses(env):
    env.finish_init()
    for path, value, text in [
        ("/light/on", None, "電気をつけました"),
        ("/light/off", None, "電気を消しました"),
        ("/light/brightness", 40, "明るさを40に変更しました"),
        ("/light/temperature", 60, "色温度を60に変更しました"),
    ]:
        response = env.post(path, value)
        assert (response.status_code, response.get_data(as_text=True)) == (200, text)
    assert env.light.finished == ["on", "off", "brightness=40", "temperature=60"]


def test_concurrent_commands_all_succeed_one_at_a_time(env):
    env.finish_init()
    requests = [("/light/on", None), ("/light/off", None)]
    requests += [("/light/brightness", value) for value in range(1, 21)]
    requests += [("/light/temperature", value) for value in range(1, 11)]
    barrier = threading.Barrier(len(requests))

    def send(request):
        barrier.wait()
        return env.post(*request)

    with ThreadPoolExecutor(len(requests)) as pool:
        responses = list(pool.map(send, requests))

    assert [r.status_code for r in responses] == [200] * len(requests)
    assert len(env.light.finished) == len(requests)
    assert env.light.max_active == 1


def test_commands_run_in_arrival_order(env):
    env.finish_init()
    env.light.delay = 0.1
    with ThreadPoolExecutor(10) as pool:
        futures = []
        for value in range(1, 11):
            futures.append(pool.submit(env.post, "/light/brightness", value))
            time.sleep(0.03)  # 1件(0.1秒)より短い間隔で送り、待ち行列を作る
        assert [f.result().status_code for f in futures] == [200] * 10
    assert env.light.finished == [f"brightness={value}" for value in range(1, 11)]


def test_background_work_progresses_between_commands(env):
    env.finish_init()
    assert env.post("/light/off").status_code == 200
    # 次のリクエストを送らなくても裏の処理が終わる
    assert env.light.background_done.wait(timeout=2)


def test_next_command_works_after_timeout(env, monkeypatch):
    env.finish_init()
    monkeypatch.setattr(env.module, "LIGHT_COMMAND_TIMEOUT", 0.2)
    env.light.hang_on.add("on")

    with ThreadPoolExecutor(2) as pool:
        stuck = pool.submit(env.post, "/light/on")
        wait_until(lambda: env.light.started == ["on"])
        queued = pool.submit(env.post, "/light/brightness", 30)

    assert stuck.result().status_code == 500
    assert "時間切れ" in stuck.result().get_data(as_text=True)
    assert "0.2秒" in stuck.result().get_data(as_text=True)
    assert queued.result().status_code == 200
    assert env.post("/light/off").status_code == 200
    assert env.light.max_active == 1


def test_command_waiting_too_long_is_not_sent(env, monkeypatch):
    env.finish_init()
    monkeypatch.setattr(env.module, "LIGHT_COMMAND_TIMEOUT", 0.6)
    monkeypatch.setattr(env.module, "LIGHT_TOTAL_TIMEOUT", 0.3)
    env.light.hang_on.add("on")

    # 先の操作が順番を占有したまま、後の操作の合計時間が切れる状態を作る
    blocker = asyncio.run_coroutine_threadsafe(
        env.module._meross_lock.acquire(), env.module._meross_loop
    )
    blocker.result(timeout=2)
    response = env.post("/light/brightness", 30)
    assert response.status_code == 500
    assert "この操作は送っていません" in response.get_data(as_text=True)
    env.module._meross_loop.call_soon_threadsafe(env.module._meross_lock.release)

    # 実行中の操作が合計時間を超えた場合も取り消され、次の操作が動く
    response = env.post("/light/on")
    assert response.status_code == 500
    assert "操作が終わりませんでした" in response.get_data(as_text=True)
    assert env.post("/light/off").status_code == 200
    assert env.light.started == ["on", "off"]


def test_error_with_empty_message_is_described(env):
    env.finish_init()
    env.light.error = EmptyMessageError()
    response = env.post("/light/on")
    assert response.status_code == 500
    assert response.get_data(as_text=True) == "照明の操作に失敗しました: EmptyMessageError"
