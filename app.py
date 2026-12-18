import os
import subprocess
import asyncio
import threading
from typing import Optional
from flask import Flask, Response, request
from dotenv import load_dotenv
from scheduler_api import create_scheduler, register_scheduler_api
from auth import register_token_auth

# Meross SDK のインポート
from meross_iot.http_api import MerossHttpClient
from meross_iot.manager import MerossManager
from meross_iot.device_factory import build_meross_device_from_abilities
from meross_iot.model.enums import Namespace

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
# [エアコン] RM4 mini の設定
RM4_IP   = "192.168.40.191"
HEX_ON   = "2600260168340d0d0d0e0d270c0d0d280d0d0c0e0c0e0c280d270c0e0c0d0d0d0e270c270d0d0e0d0d0d0c0e0c0d0d0d0d0e0d0d0c0e0c0d0d0d0d0e0d0d0c280c0d0d0d0e0d0c0e0c0e0c0d0d0d0e270c0e0c0d0d0d0e0d0d270c270d280c280c280d270c270d280c280c0d0d280d0d0c0e0c0d0d0d0d280c0e0c0e0c0d0d0e0d0d0c280c0d0d280c0e0c0e0c0d0d280d0d0c0e0c270e270c0e0c0e0c0d0d0e0d0d0c0e0c0e0c0d0d0e0d0d0c0e0c270d0d0e0d0d0d0c0e0c0d0d0d0e0d0d0d0c0e0c0e0c0d0d0e0d0d0c0e0c0e0c0d0d0e0d0d0d0d0c0e0c0e0c0e0d0d0d0d0c0e0c0e0c0d0e0d0d0d0d0d0c0e0c0d0e0d0d0d0d0d0c0e0c280d0d0d0d0c280c0e0d0d0d0d0d270c280d0d0d0d0c0e0c0e0d0d0d0d0d0d0c0e0c0e0d270d0d0d0d0c0e0c0e0d000d05"
HEX_OFF  = "2600760067360c0e0c0d0d270d0e0c280c0d0d0d0d0d0d280b280d0d0c0f0c0e0c270d280c0e0c0d0d0d0d0d0d0d0d0e0c0e0c0d0d0d0d0d0c0f0c0e0c0d0d270c0f0c0e0c0d0d0d0d0d0d0d0d0e0c270d0d0d0d0d0e0c0e0c270d0d0c0f0c0e0c0d0d0d0d0d0c290b0e0d270d280c270d270c290c270d000d05"
HEX_HEAT_24 = "2600260169350c0e0c0e0d280c0e0c280c0e0c0f0c0e0c280c280c0e0c0f0c0e0c280c280c0e0c0f0c0e0c0e0c0e0d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0d0d270e0d0d0d0d0d0d0d0d0d0d0d0d0d0e270d0d0d0d0d0d0d0d0d280d270d280c290c280c280c280d280c280c0e0c280d0e0c0e0c0e0c0e0c280c0e0d0e0c0e0c0e0c0e0c280c0f0d270d0d0d0d0d270d280d270d270d0d0d0e0d0d0d270d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0e0c0e0c290c0e0c0e0c0e0c0e0c0e0c0e0d0e0c0e0c0e0c0e0c0e0c0e0c0f0c0e0c0e0c0e0c0e0c0e0c0e0c0f0c0e0c0e0c0e0d0d0d0d0d0d0d0e0d0d0d0d0d0d0d0d0d0d0d0d0e0d0d0d0d0d0d270d0d0d0d0e270d0e0c0e0c0e0c280d280c280c0e0c0e0c0f0c0e0c0e0c280c0e0c0e0c290c280c0e0c0e0d0d0d000d05"
# [照明] Meross の設定
EMAIL = os.environ.get("MEROSS_EMAIL")
PASSWORD = os.environ.get("MEROSS_PASSWORD")
API_BASE_URL = "https://iotx-eu.meross.com"

# このデバイス(msl210)はクラウドMQTT経由のAppliance.System.Ability/System.AllなどのGETクエリが
# 構造的に必ずタイムアウトする(複数ネットワークから再現確認済み)。async_device_discovery()は
# 内部でAbilityクエリを行うため常に失敗する。回避策として、msl210の既知アビリティを手動指定して
# デバイスオブジェクトを直接構築する。SET系コマンド(on/off/brightness/temperature)はこの方法で
# 正常動作することを実機で確認済み。GETクエリに依存する状態取得(async_update())は使えないため、
# is_on はこのプロセス内で実行したコマンドの結果を返すのみ。
_MSL210_ABILITIES = {
    Namespace.SYSTEM_ALL.value: {},
    Namespace.SYSTEM_ONLINE.value: {},
    Namespace.CONTROL_TOGGLEX.value: {},
    Namespace.CONTROL_LIGHT.value: {"capacity": 6},  # 温度 + 輝度 (RGBなし)
}

# Merossのモジュールレベル・シングルトン
_http_client: Optional[MerossHttpClient] = None
_manager: Optional[MerossManager] = None
_meross_initialized = False
_meross_loop = None

# ==================== バックグラウンドでのMeross初期化 ====================
def _background_init_meross():
    global _http_client, _manager, _meross_initialized, _meross_loop
    print("Background initializing Meross Manager...")

    # このバックグラウンドスレッド専用のイベントループを作成してセット
    _meross_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_meross_loop)

    async def _init():
        global _http_client, _manager
        _http_client = await MerossHttpClient.async_from_user_password(
            api_base_url=API_BASE_URL,
            email=EMAIL,
            password=PASSWORD,
        )
        _manager = MerossManager(http_client=_http_client)
        await _manager.async_init()

        devices_info = await _http_client.async_list_devices()
        target = next(d for d in devices_info if d.device_type == "msl210")
        device = build_meross_device_from_abilities(
            http_device_info=target, device_abilities=_MSL210_ABILITIES, manager=_manager
        )
        _manager._device_registry.enroll_device(device)

    try:
        _meross_loop.run_until_complete(_init())
        _meross_initialized = True
        print("Meross Manager initialized successfully in background!")
    except Exception as e:
        print(f"Failed to initialize Meross Manager in background: {e}")

# Flask起動時（正確にはこのスクリプトが読み込まれた時）に別スレッドで初期化を開始
init_thread = threading.Thread(target=_background_init_meross, daemon=True)
init_thread.start()


def _get_light(channel: int = 0):
    if _manager is None or not _meross_initialized:
        raise RuntimeError("Meross Manager is not fully initialized yet")
    devices = _manager.find_devices(device_type="msl210")
    if not devices:
        raise RuntimeError("No MSL210 found")
    return devices[0], channel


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
    # まだ初期化が終わっていない場合のガード
    if not _meross_initialized:
        print("Warning: Alexa request received, but Meross is still initializing...")
        return "Merossを初期化中です。もう一度お試しください。", 202

    try:
        if _meross_loop is None:
            raise RuntimeError("Meross loop is missing")

        dev, ch = _get_light()
        _meross_loop.run_until_complete(dev.async_turn_on(channel=ch))
        return "電気をつけました"
    except Exception as e:
        print(f"Error in light_on: {e}")
        return f"照明の操作に失敗しました: {e}", 500

@app.route('/light/off', methods=['POST'])
def light_off():
    if not _meross_initialized:
        print("Warning: Alexa request received, but Meross is still initializing...")
        return "Merossを初期化中です。もう一度お試しください。", 202

    try:
        if _meross_loop is None:
            raise RuntimeError("Meross loop is missing")

        dev, ch = _get_light()
        _meross_loop.run_until_complete(dev.async_turn_off(channel=ch))
        return "電気を消しました"
    except Exception as e:
        print(f"Error in light_off: {e}")
        return f"照明の操作に失敗しました: {e}", 500



@app.route('/light/brightness', methods=['POST'])
def light_brightness():
    if not _meross_initialized or _meross_loop is None:
        return "Merossを初期化中です。もう一度お試しください。", 202

    try:
        value = _get_value_from_request()
        if not 1 <= value <= 100:
            return f"value は 1-100 で指定してください", 400

        dev, ch = _get_light()

        # run_coroutine_threadsafe だと、このループを駆動するスレッドが他にいない限り
        # キューに積まれたまま実行されない。light_on/light_off と同じく、リクエストスレッドで
        # 直接 run_until_complete してループを駆動する。
        _meross_loop.run_until_complete(dev.async_set_light_color(channel=ch, luminance=value))

        return f"明るさを{value}に変更しました"
    except Exception as e:
        print(f"Error in light_brightness: {e}")
        return f"照明の操作に失敗しました: {e}", 500


@app.route('/light/temperature', methods=['POST'])
def light_temperature():
    """色温度変更。value: 1(暖色)-100(寒色) (JSON body / form / query paramのいずれか)"""
    if not _meross_initialized:
        print("Warning: Alexa request received, but Meross is still initializing...")
        return "Merossを初期化中です。もう一度お試しください。", 202

    try:
        if _meross_loop is None:
            raise RuntimeError("Meross loop is missing")

        value = _get_value_from_request()
        if not 1 <= value <= 100:
            return f"value は 1-100 で指定してください（受信値: {value}）", 400

        dev, ch = _get_light()
        _meross_loop.run_until_complete(dev.async_set_light_color(channel=ch, temperature=value))
        return f"色温度を{value}に変更しました"
    except Exception as e:
        print(f"Error in light_temperature: {e}")
        return f"照明の操作に失敗しました: {e}", 500


@app.route('/light/status', methods=['GET'])
def light_status():
    """照明の現在状態を取得（name, uuid, is_on）
    注意: このデバイスはGETクエリが構造的にタイムアウトするため、is_on はこのプロセスで
    実行したコマンドの結果を返すのみで、外部要因によるハードの実状態とは同期しない。
    """
    if not _meross_initialized:
        print("Warning: Alexa request received, but Meross is still initializing...")
        return "Merossを初期化中です。もう一度お試しください。", 202

    try:
        if _meross_loop is None:
            raise RuntimeError("Meross loop is missing")

        dev, ch = _get_light()
        return {
            "name": dev.name,
            "uuid": dev.uuid,
            "is_on": dev.is_on(channel=ch),
        }
    except Exception as e:
        print(f"Error in light_status: {e}")
        return f"照明の状態取得に失敗しました: {e}", 500


# ==================== ユーティリティ ====================
def send_to_rm4(hex_code):
    result = subprocess.run(f"python3 rm4_client.py send {RM4_IP} {hex_code}", shell=True)
    return result.returncode == 0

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
