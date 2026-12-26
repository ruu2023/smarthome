"""テスト用の偽の照明。実物と同じように HTTP で返事をするので、家の機器には何も送らない。"""
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

FAKE_KEY = "fake-key-for-tests"


class FakeLight:
    def __init__(self):
        self.messages = []  # 届いた JSON（届いた順）
        self.onoff = 0
        self.delay = 0  # 返事をするまでの秒数
        self.error_code = None  # 入れておくと ERROR を返す
        self.raw_reply = None  # 入れておくと、この (HTTP の番号, 本文) をそのまま返す
        self.drip = False  # True にすると、返事を少しずつ、いつまでも送り続ける
        self.hang_next = False  # True にすると、次の1件だけ返事をしない
        self.active = 0
        self.max_active = 0
        self.stopping = threading.Event()
        self._lock = threading.Lock()

        light = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                light._handle(self)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        self.thread.start()

    def close(self):
        self.stopping.set()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    @property
    def payloads(self):
        return [message["payload"] for message in self.messages]

    def _handle(self, handler):
        body = handler.rfile.read(int(handler.headers["Content-Length"]))
        message = json.loads(body)
        with self._lock:
            self.messages.append(message)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            hang, self.hang_next = self.hang_next, False
        try:
            if hang:
                # 実物が黙り込んだ状態。相手が接続を切るまで待つ
                handler.connection.settimeout(5)
                handler.rfile.read(1)
                return
            time.sleep(self.delay)
            status, reply = self.raw_reply or (200, json.dumps(self._reply(handler.path, message)))
        finally:
            # 返事を送る前に数え終える。送った後だと、次の操作と重なって見えることがある
            with self._lock:
                self.active -= 1

        try:
            handler.send_response(status)
            if self.drip:
                handler.end_headers()
                while not self.stopping.wait(0.05):
                    handler.wfile.write(b" ")
                return
            handler.send_header("Content-Length", str(len(reply.encode())))
            handler.end_headers()
            handler.wfile.write(reply.encode())
        except OSError:
            pass  # 相手が先に接続を切った

    def _reply(self, path, message):
        header = message["header"]
        text = header["messageId"] + FAKE_KEY + str(header["timestamp"])
        error_code = self.error_code
        if header["sign"] != hashlib.md5(text.encode()).hexdigest():
            error_code = 5001
        if path != "/config":
            error_code = 5000
        if error_code is not None:
            return {"header": {"method": "ERROR"},
                    "payload": {"error": {"code": error_code, "detail": "error"}}}

        if header["method"] == "GET":
            return {"header": {"method": "GETACK"}, "payload": {"all": {
                "system": {"hardware": {"type": "msl210", "uuid": "fake-uuid"}},
                "digest": {"togglex": [{"channel": 0, "onoff": self.onoff}]},
            }}}
        if "togglex" in message["payload"]:
            self.onoff = message["payload"]["togglex"]["onoff"]
        return {"header": {"method": "SETACK"}, "payload": {}}


@pytest.fixture()
def fake_light():
    light = FakeLight()
    yield light
    light.close()
