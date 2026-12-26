import os
import subprocess
import concurrent.futures
import time
from typing import Optional
from flask import Flask, Response, request
from dotenv import load_dotenv
from scheduler_api import create_scheduler, register_scheduler_api
from auth import register_token_auth
from meross_lan import LightTimeoutError, MerossLight

load_dotenv()

app = Flask(__name__)
register_token_auth(app)

scheduler = create_scheduler()
register_scheduler_api(app, scheduler)


@app.get('/health')
def health():
    """Liveness endpoint used by the deployment process."""
    return {"status": "ok"}

# ==================== 設定情報 ====================
# 機器の IP と鍵は環境変数から読む。使うときに確かめるので、照明の設定が足りなくても
# エアコンは動く（逆も同じ）。
class SettingsError(Exception):
    """必要な環境変数が設定されていない"""


def _get_settings(*names):
    """環境変数の値を、頼まれた順に返す。足りないときは名前だけを知らせる。"""
    values = [os.environ.get(name, "").strip() for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    if missing:
        raise SettingsError(f"サーバーの設定が足りません: {', '.join(missing)}")
    return values


# [エアコン] RM4 mini から送る赤外線の信号
HEX_ON   = "2600260168340d0d0d0e0d270c0d0d280d0d0c0e0c0e0c280d270c0e0c0d0d0d0e270c270d0d0e0d0d0d0c0e0c0d0d0d0d0e0d0d0c0e0c0d0d0d0d0e0d0d0c280c0d0d0d0e0d0c0e0c0e0c0d0d0d0e270c0e0c0d0d0d0e0d0d270c270d280c280c280d270c270d280c280c0d0d280d0d0c0e0c0d0d0d0d280c0e0c0e0c0d0d0e0d0d0c280c0d0d280c0e0c0e0c0d0d280d0d0c0e0c270e270c0e0c0e0c0d0d0e0d0d0c0e0c0e0c0d0d0e0d0d0c0e0c270d0d0e0d0d0d0c0e0c0d0d0d0e0d0d0d0c0e0c0e0c0d0d0e0d0d0c0e0c0e0c0d0d0e0d0d0d0d0c0e0c0e0c0e0d0d0d0d0c0e0c0e0c0d0e0d0d0d0d0d0c0e0c0d0e0d0d0d0d0d0c0e0c280d0d0d0d0c280c0e0d0d0d0d0d270c280d0d0d0d0c0e0c0e0d0d0d0d0d0d0c0e0c0e0d270d0d0d0d0c0e0c0e0d000d05"
HEX_OFF  = "2600760067360c0e0c0d0d270d0e0c280c0d0d0d0d0d0d280b280d0d0c0f0c0e0c270d280c0e0c0d0d0d0d0d0d0d0d0e0c0e0c0d0d0d0d0d0c0f0c0e0c0d0d270c0f0c0e0c0d0d0d0d0d0d0d0d0e0c270d0d0d0d0d0e0c0e0c270d0d0c0f0c0e0c0d0d0d0d0d0c290b0e0d270d280c270d270c290c270d000d05"
HEX_HEAT_24 = "2600260169350c0e0c0e0d280c0e0c280c0e0c0f0c0e0c280c280c0e0c0f0c0e0c280c280c0e0c0f0c0e0c0e0c0e0d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0d0d270e0d0d0d0d0d0d0d0d0d0d0d0d0d0e270d0d0d0d0d0d0d0d0d280d270d280c290c280c280c280d280c280c0e0c280d0e0c0e0c0e0c0e0c280c0e0d0e0c0e0c0e0c0e0c280c0f0d270d0d0d0d0d270d280d270d270d0d0d0e0d0d0d270d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0e0c0e0c290c0e0c0e0c0e0c0e0c0e0c0e0d0e0c0e0c0e0c0e0c0e0c0e0c0f0c0e0c0e0c0e0c0e0c0e0c0e0c0f0c0e0c0e0c0e0d0d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0d0d0d0d0e0d0d0d0d0d0d270d0d0d0d0e270d0e0c0e0c0e0c280d280c280c0e0c0e0c0f0c0e0c0e0c280c0e0c0e0c290c280c0e0c0e0d0d0d000d05"

# 照明操作の時間の上限(秒)。Homebridge は 8 秒、予約は 30 秒で待つのをやめるため、
# 順番待ちを含めた合計を 8 秒より短くする。1件の上限はさらに短くし、応答のない操作が
# あっても、待っている次の操作に時間が残るようにする。
LIGHT_COMMAND_TIMEOUT = 5.0
LIGHT_TOTAL_TIMEOUT = 7.0

# 照明の操作を実行する係。1人だけなので、同時に来た操作も1つずつ、来た順に進む。
_light_worker = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="light")


def _run_light_command(command):
    """command(light) を照明の係に渡し、終わるまで待って結果を返す。"""
    ip, key = _get_settings("LIGHT_IP", "MEROSS_KEY")
    deadline = time.monotonic() + LIGHT_TOTAL_TIMEOUT
    not_sent = LightTimeoutError(
        f"時間切れ: {LIGHT_TOTAL_TIMEOUT:g}秒以内に前の操作が終わらず、この操作は送っていません"
    )

    def execute():
        # 順番待ちで使った時間を引き、合計の上限を超えて照明を待たないようにする
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise not_sent
        return command(MerossLight(ip, key, timeout=min(LIGHT_COMMAND_TIMEOUT, remaining)))

    future = _light_worker.submit(execute)
    try:
        return future.result(timeout=LIGHT_TOTAL_TIMEOUT)
    except concurrent.futures.TimeoutError:
        if future.cancel():  # まだ順番待ちだったので、取り消せた
            raise not_sent from None
        raise LightTimeoutError(
            f"時間切れ: {LIGHT_TOTAL_TIMEOUT:g}秒以内に操作が終わりませんでした"
        ) from None


def _get_value_from_request(default: Optional[int] = None) -> int:
    """JSON body / form body / query string のいずれからも 'value' を取得する"""
    value = None
    if request.is_json:
        data = request.get_json(silent=True) or {}
        value = data.get("value")
    if value is None:
        value = request.form.get("value")
    if value is None:
        value = request.args.get("value")
    if value is None:
        if default is not None:
            return default
        raise ValueError("'value' パラメータが指定されていません")
    return int(value)


# ==================== 照明（POSTエンドポイント） ====================
@app.route('/light/on', methods=['POST'])
def light_on():
    try:
        _run_light_command(lambda light: light.turn_on())
        return "電気をつけました"
    except Exception as e:
        print(f"Error in light_on: {e}")
        return f"照明の操作に失敗しました: {e}", 500

@app.route('/light/off', methods=['POST'])
def light_off():
    try:
        _run_light_command(lambda light: light.turn_off())
        return "電気を消しました"
    except Exception as e:
        print(f"Error in light_off: {e}")
        return f"照明の操作に失敗しました: {e}", 500



@app.route('/light/brightness', methods=['POST'])
def light_brightness():
    try:
        value = _get_value_from_request()
        if not 1 <= value <= 100:
            return f"value は 1-100 で指定してください", 400

        _run_light_command(lambda light: light.set_brightness(value))

        return f"明るさを{value}に変更しました"
    except Exception as e:
        print(f"Error in light_brightness: {e}")
        return f"照明の操作に失敗しました: {e}", 500


@app.route('/light/temperature', methods=['POST'])
def light_temperature():
    """色温度変更。value: 1(暖色)-100(寒色) (JSON body / form / query paramのいずれか)"""
    try:
        value = _get_value_from_request()
        if not 1 <= value <= 100:
            return f"value は 1-100 で指定してください（受信値: {value}）", 400

        _run_light_command(lambda light: light.set_temperature(value))
        return f"色温度を{value}に変更しました"
    except Exception as e:
        print(f"Error in light_temperature: {e}")
        return f"照明の操作に失敗しました: {e}", 500


@app.route('/light/status', methods=['GET'])
def light_status():
    """照明の現在状態を照明に問い合わせて返す（name, uuid, is_on）"""
    try:
        return _run_light_command(lambda light: light.get_status())
    except Exception as e:
        print(f"Error in light_status: {e}")
        return f"照明の状態取得に失敗しました: {e}", 500


# ==================== ユーティリティ ====================
def send_to_rm4(hex_code):
    [rm4_ip] = _get_settings("RM4_IP")
    result = subprocess.run(["python3", "rm4_client.py", "send", rm4_ip, hex_code])
    return result.returncode == 0


@app.errorhandler(SettingsError)
def aircon_settings_missing(e):
    """RM4_IP がないとき。照明の設定不足は、照明の各入口がほかの失敗と同じ形で返す。"""
    print(f"Error in aircon: {e}")
    return Response(f"RM4 miniへの送信に失敗しました: {e}", status=500, mimetype='text/plain; charset=utf-8')

# ==================== エアコン（POSTエンドポイント） ====================
@app.route('/aircon/on', methods=['POST'])
def aircon_on():
    if send_to_rm4(HEX_ON):
        return Response("エアコンをオンにしました（冷房26度）", status=200, mimetype='text/plain; charset=utf-8')
    else:
        return Response("RM4 miniへの送信に失敗しました", status=500, mimetype='text/plain; charset=utf-8')

@app.route('/aircon/off', methods=['POST'])
def aircon_off():
    if send_to_rm4(HEX_OFF):
        return Response("エアコンを停止しました", status=200, mimetype='text/plain; charset=utf-8')
    else:
        return Response("RM4 miniへの送信に失敗しました", status=500, mimetype='text/plain; charset=utf-8')

@app.route('/aircon/heat24', methods=['POST'])
def aircon_heat24():
    if send_to_rm4(HEX_HEAT_24):
        return Response("エアコンをオンにしました（暖房24度）", status=200, mimetype='text/plain; charset=utf-8')
    else:
        return Response("RM4 miniへの送信に失敗しました", status=500, mimetype='text/plain; charset=utf-8')
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=4567)
