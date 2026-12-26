"""照明とエアコンの API のテスト。照明は偽物（conftest.py）、RM4 への送信は記録だけにする。"""
import importlib.util
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import dotenv
import pytest
from conftest import FAKE_KEY

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
HEADERS = {"X-Secret-Token": "test-token"}
FAKE_RM4_IP = "192.0.2.10"  # 説明用に予約された、実在しない IP


@pytest.fixture()
def env(monkeypatch, fake_light):
    """機器の設定を偽物に向けてから app.py を読み込む。"""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("SMARTHOME_TOKEN", HEADERS["X-Secret-Token"])
    monkeypatch.setenv("SCHEDULER_DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("LIGHT_IP", fake_light.address)
    monkeypatch.setenv("MEROSS_KEY", FAKE_KEY)
    monkeypatch.setenv("RM4_IP", FAKE_RM4_IP)

    spec = importlib.util.spec_from_file_location("app_under_test", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    rm4 = SimpleNamespace(calls=[], returncode=0)

    def fake_run(*args, **kwargs):
        rm4.calls.append((args, kwargs))
        return SimpleNamespace(returncode=rm4.returncode)

    monkeypatch.setattr(module, "subprocess", SimpleNamespace(run=fake_run))

    def post(path, value=None):
        body = {} if value is None else {"value": value}
        return module.app.test_client().post(path, json=body, headers=HEADERS)

    def get(path):
        return module.app.test_client().get(path, headers=HEADERS)

    yield SimpleNamespace(module=module, light=fake_light, rm4=rm4, post=post, get=get)

    module.scheduler.shutdown()
    module._light_worker.shutdown()


def wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def brightness_values(light):
    return [payload["light"]["luminance"] for payload in light.payloads]


# ==================== 照明 ====================
def test_success_responses(env):
    for path, value, text in [
        ("/light/on", None, "電気をつけました"),
        ("/light/off", None, "電気を消しました"),
        ("/light/brightness", 40, "明るさを40に変更しました"),
        ("/light/temperature", 60, "色温度を60に変更しました"),
    ]:
        response = env.post(path, value)
        assert (response.status_code, response.get_data(as_text=True)) == (200, text)
    assert env.light.payloads == [
        {"togglex": {"channel": 0, "onoff": 1}},
        {"togglex": {"channel": 0, "onoff": 0}},
        {"light": {"channel": 0, "capacity": 4, "luminance": 40, "gradual": 0}},
        {"light": {"channel": 0, "capacity": 2, "temperature": 60, "gradual": 0}},
    ]


def test_value_is_accepted_from_form_and_query(env):
    # 操作画面と予約は form、Homebridge は JSON で送る
    client = env.module.app.test_client()
    assert client.post("/light/brightness", data={"value": "30"}, headers=HEADERS).status_code == 200
    assert client.post("/light/brightness?value=31", headers=HEADERS).status_code == 200
    assert brightness_values(env.light) == [30, 31]


@pytest.mark.parametrize("path", ["/light/brightness", "/light/temperature"])
@pytest.mark.parametrize("value, status", [(0, 400), (101, 400), (None, 500), ("abc", 500)])
def test_invalid_value_is_not_sent(env, path, value, status):
    assert env.post(path, value).status_code == status
    assert env.light.messages == []


def test_status(env):
    env.post("/light/on")
    response = env.get("/light/status")
    assert response.status_code == 200
    assert response.get_json() == {"name": "msl210", "uuid": "fake-uuid", "is_on": True}


def test_error_reply_becomes_500(env):
    env.light.error_code = 5009
    for path, value in [("/light/on", None), ("/light/off", None),
                        ("/light/brightness", 50), ("/light/temperature", 50)]:
        response = env.post(path, value)
        assert response.status_code == 500
        assert response.get_data(as_text=True) == (
            "照明の操作に失敗しました: 照明がエラーを返しました（エラー 5009）"
        )
    assert env.get("/light/status").status_code == 500


def test_concurrent_commands_all_succeed_one_at_a_time(env):
    env.light.delay = 0.02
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
    assert len(env.light.messages) == len(requests)
    assert env.light.max_active == 1


def test_commands_run_in_arrival_order(env):
    env.light.delay = 0.1
    with ThreadPoolExecutor(10) as pool:
        futures = []
        for value in range(1, 11):
            futures.append(pool.submit(env.post, "/light/brightness", value))
            time.sleep(0.03)  # 1件(0.1秒)より短い間隔で送り、待ち行列を作る
        assert [f.result().status_code for f in futures] == [200] * 10
    assert brightness_values(env.light) == list(range(1, 11))


def test_time_limits_are_shorter_than_homebridge(env):
    # Homebridge は 8 秒で待つのをやめる
    assert env.module.LIGHT_COMMAND_TIMEOUT < env.module.LIGHT_TOTAL_TIMEOUT < 8


def test_next_command_works_after_timeout(env, monkeypatch):
    monkeypatch.setattr(env.module, "LIGHT_COMMAND_TIMEOUT", 0.2)
    env.light.hang_next = True

    with ThreadPoolExecutor(2) as pool:
        stuck = pool.submit(env.post, "/light/on")
        wait_until(lambda: len(env.light.messages) == 1)
        queued = pool.submit(env.post, "/light/brightness", 30)

    assert stuck.result().status_code == 500
    assert "時間切れ" in stuck.result().get_data(as_text=True)
    assert "0.2秒" in stuck.result().get_data(as_text=True)
    assert queued.result().status_code == 200
    assert env.post("/light/off").status_code == 200


def test_command_waiting_too_long_is_not_sent(env, monkeypatch):
    monkeypatch.setattr(env.module, "LIGHT_TOTAL_TIMEOUT", 0.3)

    # 先の操作が照明の係をふさいだまま、後の操作の合計時間が切れる状態を作る
    release = threading.Event()
    blocker = env.module._light_worker.submit(release.wait, 5)
    response = env.post("/light/brightness", 30)
    assert response.status_code == 500
    assert "この操作は送っていません" in response.get_data(as_text=True)
    release.set()
    blocker.result(timeout=2)

    # 取り消した操作は、係が空いた後も送られない
    assert env.post("/light/off").status_code == 200
    assert env.light.payloads == [{"togglex": {"channel": 0, "onoff": 0}}]


def test_waiting_time_counts_toward_total(env, monkeypatch):
    # 1件の上限が長くても、順番待ちを含めた合計で打ち切る
    monkeypatch.setattr(env.module, "LIGHT_TOTAL_TIMEOUT", 0.6)
    blocker = env.module._light_worker.submit(time.sleep, 0.3)
    env.light.hang_next = True
    started = time.monotonic()
    response = env.post("/light/on")
    assert time.monotonic() - started < 1
    assert response.status_code == 500
    assert "時間切れ" in response.get_data(as_text=True)
    blocker.result(timeout=2)
    assert env.post("/light/off").status_code == 200


# ==================== エアコン ====================
def test_aircon_passes_ip_as_one_argument(env, monkeypatch):
    # 記号が混ざっていても、シェルの命令として解釈されない
    monkeypatch.setenv("RM4_IP", "192.0.2.10; echo bad")
    for path, signal, text in [
        ("/aircon/on", env.module.HEX_ON, "エアコンをオンにしました（冷房26度）"),
        ("/aircon/off", env.module.HEX_OFF, "エアコンを停止しました"),
        ("/aircon/heat24", env.module.HEX_HEAT_24, "エアコンをオンにしました（暖房24度）"),
    ]:
        response = env.post(path)
        assert (response.status_code, response.get_data(as_text=True)) == (200, text)
        args, kwargs = env.rm4.calls[-1]
        assert args == (["python3", "rm4_client.py", "send", "192.0.2.10; echo bad", signal],)
        assert not kwargs.get("shell")


def test_aircon_failure_response(env):
    env.rm4.returncode = 1
    response = env.post("/aircon/on")
    assert response.status_code == 500
    assert response.get_data(as_text=True) == "RM4 miniへの送信に失敗しました"


# ==================== 設定不足 ====================
@pytest.mark.parametrize("missing", [["LIGHT_IP"], ["MEROSS_KEY"], ["LIGHT_IP", "MEROSS_KEY"]])
def test_missing_light_settings_do_not_stop_aircon(env, monkeypatch, missing):
    monkeypatch.delenv(missing[0])
    for name in missing[1:]:
        monkeypatch.setenv(name, " ")  # 空の値も、ないのと同じ

    for response in [env.post("/light/on"), env.post("/light/brightness", 50), env.get("/light/status")]:
        text = response.get_data(as_text=True)
        assert response.status_code == 500
        assert text.endswith(f"サーバーの設定が足りません: {', '.join(missing)}")
        assert FAKE_KEY not in text and env.light.address not in text
    assert env.light.messages == []

    assert env.post("/aircon/on").status_code == 200


def test_missing_rm4_ip_does_not_stop_light(env, monkeypatch):
    monkeypatch.delenv("RM4_IP")
    for path in ["/aircon/on", "/aircon/off", "/aircon/heat24"]:
        response = env.post(path)
        assert response.status_code == 500
        assert response.get_data(as_text=True) == (
            "RM4 miniへの送信に失敗しました: サーバーの設定が足りません: RM4_IP"
        )
    assert env.rm4.calls == []

    assert env.post("/light/on").status_code == 200
