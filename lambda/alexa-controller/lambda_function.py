    
import urllib.request
import json
import os
import time

API_BASE_URL = "https://srv118.ruu-dev.com"
# REQUESTY_URL = "https://router.requesty.ai/v1/chat/completions"
# REQUESTY_API_KEY = os.environ.get("REQUESTY_API_KEY", "")
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_API_KEY = os.environ.get("JEV_API_KEY", "")
SMARTHOME_TOKEN = os.environ.get("SMARTHOME_TOKEN", "")

AVAILABLE_ENDPOINTS = [
    {"path": "/aircon/on", "description": "エアコンをオンにする(冷房26度固定)"},
    {"path": "/aircon/off", "description": "エアコンをオフにする"},
    {"path": "/aircon/heat24", "description": "エアコンを暖房でオンにする(24度固定)"},
    {"path": "/light/on", "description": "照明をオンにする"},
    {"path": "/light/off", "description": "照明をオフにする"},
    {"path": "/light/brightness", "description": "照明の明るさを変更する。valueは0-100の整数(例: 50, 100)"},
    {"path": "/light/temperature", "description": "照明の色温度を変更する。valueは0(暖色)-100(寒色)の整数"},
]
ALLOWED_PATHS = {ep["path"] for ep in AVAILABLE_ENDPOINTS}

SYSTEM_PROMPT = f"""You are an assistant that converts voice commands into API calls.
Select corresponding endpoints from the list below and return as a JSON array.

{json.dumps(AVAILABLE_ENDPOINTS, ensure_ascii=False, indent=2)}

Rules:
- Return a JSON array of objects with "path" and "value".
- If the user specifies brightness (e.g. "明るさを50にして", "電気を100%にして"), select "/light/brightness" and set "value" to an integer between 0 and 100.
- If the user specifies color temperature, select "/light/temperature" and set "value" to an integer between 0 and 100.
- For endpoints that do not require a value (like on/off), set "value" to null.
- If multiple commands exist, include all of them in the array.
- "ただいま" or "帰った" -> /aircon/on AND /light/on
- "行ってきます" or "出かける" -> /aircon/off AND /light/off
- If unknown, return empty array [].
- Output ONLY valid JSON array. No markdown, no prose.

Examples:
- User: "照明の明るさを80にして" -> [{{"path": "/light/brightness", "value": 80}}]
- User: "エアコンをつけて電気を30%にして" -> [{{"path": "/aircon/on", "value": null}}, {{"path": "/light/brightness", "value": 30}}]
"""


def lambda_handler(event, context):
    print("Received event: " + json.dumps(event, ensure_ascii=False))

    try:
        request_type = event['request']['type']
    except KeyError as e:
        print(f"KeyError in request_type: {e}")
        return build_response("リクエストの形式が不正です")

    if request_type not in ["LaunchRequest", "IntentRequest"]:
        return build_response("わかりませんでした")

    intent_name = event['request'].get('intent', {}).get('name', '')
    slots = event['request'].get('intent', {}).get('slots', {})
    command_text = slots.get('RawCommand', {}).get('value', '')

    if not command_text:
        return build_response("コマンドを聞き取れませんでした")

    print(f"Command text: {command_text}")


    state = command_text

    payload =  {
        "state": state,
            "model": "jev-latest",
            "questions": {
            "aircon": {
                "type": "choice",
                "instructions": "ユーザーの発話で、エアコンをオン（冷房または暖房）またはオフにするよう明示的に指示していますか？「暖房」「あたためて」「寒い」など暖房を求めていれば heat、それ以外でつける指示なら on を選んでください。エアコンへの指示がなければ none を選んでください。",
                "criteria": {
                    "on": "エアコンをつける（冷房、または暖房の指定がない）",
                    "heat": "エアコンを暖房でつける",
                    "off": "エアコンを消す、停止する",
                    "none": "エアコンへの操作指示はない"
                }
            },
            "light": {
                "type": "choice",
                "instructions": "ユーザーの発話で、照明をオンまたはオフにするよう明示的に指示していますか？照明への指示がなければ none を選んでください。",
                "criteria": {
                    "on": "照明をつける",
                    "off": "照明を消す、停止する",
                    "none": "照明への操作指示はない"
                }
            }
        }
    }

    json_str = json.dumps(payload, ensure_ascii=True)
    body_bytes = json_str.encode('ascii')

    req = urllib.request.Request(
        JEV_URL,
        data=body_bytes,
        headers={
            "Authorization": f"Bearer {JEV_API_KEY}",
            "Content-Type": "application/json"
        },
        method="POST"
    )


    try:
        # commands = call_llm(command_text)
        res = urllib.request.urlopen(req, timeout=5)
        result = json.loads(res.read().decode("utf-8"))
        answers = result["answers"]
        print(f"JEV answers: {answers}")
        commands = []
        for device in ("aircon", "light"):
            action = answers[device]["choice"]

            if action in ("on", "off"):
                commands.append({"path": f"/{device}/{action}"})
            elif device == "aircon" and action == "heat":
                commands.append({"path": "/aircon/heat24"})

    except Exception as e:
        print(f"LLM error: {e}")
        return build_response("コマンドの解釈に失敗しました")

    if not isinstance(commands, list) or len(commands) == 0:
        return build_response("わかりませんでした")

    errors = []
    for cmd in commands:
        path = cmd.get("path")
        value = cmd.get("value")

        if path not in ALLOWED_PATHS:
            print(f"Rejected path (not in whitelist): {path}")
            continue

        try:
            status = call_ds118_api(path, value)
            if status != 200:
                errors.append(status)
        except Exception as e:
            print(f"DS118 call error: {e}")
            errors.append("エラー")

        time.sleep(0.5)

    speech_text = "" if len(errors) == 0 else "一部の操作に失敗しました"
    return build_response(speech_text)


def call_llm(user_text):
    payload = {
        "model": "azure/gpt-4.1-nano@francecentral",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text}
        ]
    }

    json_str = json.dumps(payload, ensure_ascii=True)
    body_bytes = json_str.encode('ascii')

    req = urllib.request.Request(
        REQUESTY_URL,
        data=body_bytes,
        headers={
            "Authorization": f"Bearer {REQUESTY_API_KEY}",
            "Content-Type": "application/json"
        },
        method="POST"
        # comment
    )

    with urllib.request.urlopen(req, timeout=5) as res:
        res_body = res.read().decode('utf-8')
        result = json.loads(res_body)
        content = result["choices"][0]["message"]["content"].strip()

        if content.startswith("```"):
            content = content.split("\n", 1)[1]
            content = content.rsplit("```", 1)[0]
        content = content.strip()

        return json.loads(content)


def call_ds118_api(path, value=None):
    if path == "/aircon/off":
        first_status = _call_once(path, value)
        time.sleep(0.5)
        second_status = _call_once(path, value)
        return 200 if (first_status == 200 or second_status == 200) else second_status

    return _call_once(path, value)


def _call_once(path, value=None):
    url = f"{API_BASE_URL}{path}"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)',
        'X-Secret-Token': SMARTHOME_TOKEN,
        'Content-Type': 'application/json'
    }

    # valueが存在する場合は数値（またはnull）を含めてJSON化
    if value is not None:
        data_bytes = json.dumps({"value": int(value)}, ensure_ascii=True).encode('ascii')
    else:
        data_bytes = None

    print(f"Calling API: {url} body={data_bytes}")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req) as res:
            return res.getcode()
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        print(f"API Connection Error: {e}")
        return "接続失敗"


def build_response(speech_text):
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {
                "type": "PlainText",
                "text": speech_text
            },
            "shouldEndSession": True
        }
    }