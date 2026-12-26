"""照明との通信（meross_lan.py）のテスト。偽の照明（conftest.py）に送る。"""
import json
import socket
import time

import pytest
from conftest import FAKE_KEY

from meross_lan import LightError, LightTimeoutError, MerossLight, make_sign


def make_light(fake_light, key=FAKE_KEY, timeout=2):
    return MerossLight(fake_light.address, key, timeout)


def test_sign_is_md5_of_message_id_key_and_timestamp():
    # printf 'abckey123' | md5 の結果
    assert make_sign("abc", "key", 123) == "8dbf0c2e92c2087c6029e903c3d5a001"


@pytest.mark.parametrize(
    "operate, namespace, payload",
    [
        (lambda light: light.turn_on(), "Appliance.Control.ToggleX",
         {"togglex": {"channel": 0, "onoff": 1}}),
        (lambda light: light.turn_off(), "Appliance.Control.ToggleX",
         {"togglex": {"channel": 0, "onoff": 0}}),
        (lambda light: light.set_brightness(40), "Appliance.Control.Light",
         {"light": {"channel": 0, "capacity": 4, "luminance": 40, "gradual": 0}}),
        (lambda light: light.set_temperature(60), "Appliance.Control.Light",
         {"light": {"channel": 0, "capacity": 2, "temperature": 60, "gradual": 0}}),
    ],
)
def test_set_message(fake_light, operate, namespace, payload):
    before = int(time.time())
    operate(make_light(fake_light))

    [message] = fake_light.messages
    header = message["header"]
    assert message["payload"] == payload
    assert (header["method"], header["namespace"]) == ("SET", namespace)
    assert header["payloadVersion"] == 1
    assert header["from"].startswith("http://")
    assert len(header["messageId"]) == 32
    assert isinstance(header["timestamp"], int)
    assert before <= header["timestamp"] <= time.time()
    assert header["sign"] == make_sign(header["messageId"], FAKE_KEY, header["timestamp"])


def test_get_status(fake_light):
    light = make_light(fake_light)
    assert light.get_status() == {"name": "msl210", "uuid": "fake-uuid", "is_on": False}
    light.turn_on()
    assert light.get_status()["is_on"] is True
    header = fake_light.messages[0]["header"]
    assert (header["method"], header["namespace"]) == ("GET", "Appliance.System.All")


def test_wrong_key_is_reported_without_showing_it(fake_light):
    with pytest.raises(LightError, match="5001.*MEROSS_KEY") as error:
        make_light(fake_light, key="wrong-key").turn_on()
    assert "wrong-key" not in str(error.value)


def test_error_reply_is_failure_even_if_http_200(fake_light):
    fake_light.error_code = 5009
    with pytest.raises(LightError, match="5009"):
        make_light(fake_light).turn_on()


@pytest.mark.parametrize(
    "status, body",
    [
        (200, "not json"),
        (200, "[]"),
        (200, "{}"),
        (200, json.dumps({"header": {"method": "ERROR"}, "payload": {}})),
        (200, json.dumps({"header": {"method": "GETACK"}, "payload": {}})),  # SET への返事ではない
        (500, json.dumps({"header": {"method": "SETACK"}, "payload": {}})),
    ],
)
def test_unexpected_reply_is_failure(fake_light, status, body):
    fake_light.raw_reply = (status, body)
    with pytest.raises(LightError):
        make_light(fake_light).turn_on()


def test_status_without_expected_fields_is_failure(fake_light):
    fake_light.raw_reply = (200, json.dumps({"header": {"method": "GETACK"}, "payload": {}}))
    with pytest.raises(LightError, match="状態"):
        make_light(fake_light).get_status()


def test_no_reply_times_out(fake_light):
    fake_light.hang_next = True
    started = time.monotonic()
    with pytest.raises(LightTimeoutError, match="0.2秒"):
        make_light(fake_light, timeout=0.2).turn_on()
    assert time.monotonic() - started < 1


def test_endless_slow_reply_times_out(fake_light):
    # 少しずつ届き続ける返事でも、全体の上限で打ち切る
    fake_light.drip = True
    started = time.monotonic()
    with pytest.raises(LightTimeoutError):
        make_light(fake_light, timeout=0.3).turn_on()
    assert time.monotonic() - started < 1


def test_connection_refused_is_reported():
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{unused.getsockname()[1]}"
    # 閉じたポートなので、つなぐと断られる
    with pytest.raises(LightError, match="LIGHT_IP"):
        MerossLight(address, FAKE_KEY, 2).turn_on()


def test_invalid_ip_is_reported():
    with pytest.raises(LightError, match="LIGHT_IP"):
        MerossLight("http://192.0.2.1", FAKE_KEY, 2).turn_on()
