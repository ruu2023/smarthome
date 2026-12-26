"""Meross の照明（MSL210）を、クラウドを通さず家の LAN から直接操作する。

照明は小さな HTTP サーバーを持っていて、http://<照明のIP>/config に JSON を POST すると動く。
JSON は、宛名と署名を書く header と、操作の中身を書く payload の2つでできている。
"""
import hashlib
import http.client
import json
import socket
import threading
import time
import uuid

CHANNEL = 0  # MSL210 の照明は1つだけなので、番号はいつも 0

# Appliance.Control.Light の capacity。どの値を変えるのかを照明に伝える番号
CAPACITY_TEMPERATURE = 2
CAPACITY_LUMINANCE = 4

SIGN_ERROR = 5001


class LightError(Exception):
    """照明の操作に失敗した"""


class LightTimeoutError(LightError):
    """照明が時間内に返事をしなかった"""


def make_sign(message_id, key, timestamp):
    """鍵を知っている人からの操作だと、照明に示すための署名を作る。"""
    return hashlib.md5(f"{message_id}{key}{timestamp}".encode()).hexdigest()


class MerossLight:
    def __init__(self, ip, key, timeout):
        self.ip = ip
        self.key = key
        self.timeout = timeout  # つなぎ始めてから返事を読み終えるまでの上限（秒）

    def turn_on(self):
        self._request("SET", "Appliance.Control.ToggleX",
                      {"togglex": {"channel": CHANNEL, "onoff": 1}})

    def turn_off(self):
        self._request("SET", "Appliance.Control.ToggleX",
                      {"togglex": {"channel": CHANNEL, "onoff": 0}})

    def set_brightness(self, value):
        self._set_light(capacity=CAPACITY_LUMINANCE, luminance=value)

    def set_temperature(self, value):
        self._set_light(capacity=CAPACITY_TEMPERATURE, temperature=value)

    def get_status(self):
        payload = self._request("GET", "Appliance.System.All", {})
        try:
            hardware = payload["all"]["system"]["hardware"]
            switch = next(item for item in payload["all"]["digest"]["togglex"]
                          if item["channel"] == CHANNEL)
            return {
                "name": hardware["type"],
                "uuid": hardware["uuid"],
                "is_on": switch["onoff"] == 1,
            }
        except (KeyError, TypeError, StopIteration):
            raise LightError("照明の返事に、状態が入っていませんでした") from None

    def _set_light(self, **values):
        self._request("SET", "Appliance.Control.Light",
                      {"light": {"channel": CHANNEL, "gradual": 0, **values}})

    def _request(self, method, namespace, payload):
        """操作を1つ送り、成功の返事なら payload を返す。それ以外は LightError にする。"""
        message_id = uuid.uuid4().hex
        timestamp = int(time.time())
        body = self._post({
            "header": {
                "from": f"http://{self.ip}/config",
                "messageId": message_id,
                "method": method,
                "namespace": namespace,
                "payloadVersion": 1,
                "sign": make_sign(message_id, self.key, timestamp),
                "timestamp": timestamp,
            },
            "payload": payload,
        })

        # 失敗でも HTTP の番号は 200 なので、返事の中の method を見て判定する
        try:
            reply = json.loads(body)
            reply_method = reply["header"]["method"]
            reply_payload = reply["payload"]
            error_code = reply_payload["error"]["code"] if reply_method == "ERROR" else None
        except (ValueError, KeyError, TypeError):
            raise LightError("照明の返事を読み取れませんでした") from None

        if error_code == SIGN_ERROR:
            raise LightError(f"照明が署名を受け付けませんでした（エラー {SIGN_ERROR}）。"
                             "MEROSS_KEY を確かめてください")
        if reply_method == "ERROR":
            raise LightError(f"照明がエラーを返しました（エラー {error_code}）")
        if reply_method != method + "ACK":  # SET には SETACK、GET には GETACK が返る
            raise LightError("照明から思っていたものと違う返事が来ました")
        return reply_payload

    def _post(self, message):
        """/config に送り、返事の本文を返す。"""
        deadline = time.monotonic() + self.timeout
        connection = None
        timer = None
        try:
            connection = http.client.HTTPConnection(self.ip, timeout=self.timeout)
            connection.connect()
            # HTTPConnection の timeout は「次のデータが届くまで」の上限で、少しずつ届くと延びる。
            # 全体の上限を守るため、時間が来たら接続を切る。
            timer = threading.Timer(max(0, deadline - time.monotonic()),
                                    _shutdown, [connection.sock])
            timer.daemon = True
            timer.start()
            connection.request("POST", "/config", json.dumps(message),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read()
            if time.monotonic() >= deadline:  # 切られた接続は、返事の終わりに見えることがある
                raise TimeoutError
        except (OSError, ValueError, http.client.HTTPException) as e:
            if isinstance(e, TimeoutError) or time.monotonic() >= deadline:
                raise LightTimeoutError(
                    f"時間切れ: 照明から{self.timeout:.3g}秒以内に応答がありませんでした"
                ) from None
            raise LightError(
                f"照明と通信できませんでした（{type(e).__name__}）。LIGHT_IP と照明の電源を確かめてください"
            ) from None
        finally:
            if timer:
                timer.cancel()
            if connection:
                connection.close()
        if response.status != 200:
            raise LightError(f"照明が HTTP {response.status} を返しました")
        return body


def _shutdown(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # もう閉じている
