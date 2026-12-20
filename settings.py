"""
API 키와 토큰 설정 관리.

- 값은 config.local.json 한 곳에만 저장 (.gitignore로 커밋 제외, 파일 권한 600)
- 브라우저에는 값 전체를 절대 돌려주지 않고 끝 4자리만 보여 줌
"""
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.local.json")

# 화면에 보여 줄 순서대로
FIELDS = [
    {"name": "instagram_token", "group": "instagram", "label": "Instagram 액세스 토큰",
     "help": "Meta 개발자 앱에서 발급한 장기 토큰. 60일마다 갱신 필요", "test": "instagram",
     "expires_days": 60},
    {"name": "anthropic_key", "group": "anthropic", "label": "Anthropic API 키",
     "help": "console.anthropic.com의 API Keys 메뉴에서 발급 (sk-ant-로 시작)", "test": "anthropic"},
    {"name": "kling_access_key", "group": "kling", "label": "Kling Access Key",
     "help": "Kling 개발자 플랫폼에서 발급", "test": None},
    {"name": "kling_secret_key", "group": "kling", "label": "Kling Secret Key",
     "help": "Access Key와 함께 발급되는 비밀 키", "test": None},
]
FIELD_NAMES = {f["name"] for f in FIELDS}


def _load():
    if not os.path.exists(CONFIG_PATH):
        return {"values": {}, "saved_at": {}}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("values", {})
        data.setdefault("saved_at", {})
        return data
    except (OSError, ValueError):
        return {"values": {}, "saved_at": {}}


def _save(data):
    tmp = CONFIG_PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)
    os.chmod(CONFIG_PATH, 0o600)


def get(name):
    """서버 안에서만 쓰는 실제 값."""
    return _load()["values"].get(name, "")


def public_view():
    """브라우저에 보낼 정보. 값은 끝 4자리만."""
    data = _load()
    out = []
    for f in FIELDS:
        v = data["values"].get(f["name"], "")
        saved = data["saved_at"].get(f["name"])
        item = {k: f[k] for k in ("name", "group", "label", "help")}
        item.update(set=bool(v), hint=("····" + v[-4:]) if len(v) >= 8 else ("설정됨" if v else ""),
                    saved=saved[:10].replace("-", ". ") + "." if saved else None,
                    testable=bool(f["test"]))
        if v and saved and f.get("expires_days"):
            exp = datetime.fromisoformat(saved) + timedelta(days=f["expires_days"])
            left = (exp - datetime.now()).days
            item["expires"] = exp.strftime("%Y. %m. %d.")
            item["days_left"] = left
        out.append(item)
    return out


def update(values=None, clear=None):
    data = _load()
    now = datetime.now().isoformat(timespec="seconds")
    for name, v in (values or {}).items():
        if name in FIELD_NAMES and isinstance(v, str) and v.strip():
            data["values"][name] = v.strip()
            data["saved_at"][name] = now
    for name in clear or []:
        data["values"].pop(name, None)
        data["saved_at"].pop(name, None)
    _save(data)


def _request(url, headers):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            body = {}
        return e.code, body
    except (urllib.error.URLError, TimeoutError) as e:
        return 0, {"error": {"message": str(e)}}


def test(name):
    """저장된 값으로 실제 서비스에 연결해 봄. (성공 여부, 안내 문구)"""
    field = next((f for f in FIELDS if f["name"] == name), None)
    if not field or not field["test"]:
        return False, "이 항목은 아직 연결 확인을 지원하지 않습니다."
    value = get(name)
    if not value:
        return False, "먼저 값을 저장해 주세요."

    if field["test"] == "anthropic":
        # 모델 목록 조회는 토큰을 쓰지 않아 비용이 들지 않음
        code, body = _request("https://api.anthropic.com/v1/models?limit=1",
                              {"x-api-key": value, "anthropic-version": "2023-06-01"})
        if code == 200:
            return True, "연결 성공: Anthropic API를 쓸 수 있습니다."
        if code in (401, 403):
            return False, "키가 올바르지 않거나 권한이 없습니다. 키를 다시 확인해 주세요."
        if code == 0:
            return False, "인터넷 연결을 확인해 주세요."
        return False, f"확인 실패 (코드 {code}): {body.get('error', {}).get('message', '')}"

    if field["test"] == "instagram":
        code, body = _request("https://graph.instagram.com/me?fields=user_id,username",
                              {"Authorization": f"Bearer {value}"})
        if code == 200 and body.get("username"):
            return True, f"연결 성공: @{body['username']} 계정으로 연결됩니다."
        if code == 0:
            return False, "인터넷 연결을 확인해 주세요."
        msg = body.get("error", {}).get("message", "")
        return False, f"토큰이 올바르지 않거나 만료되었습니다. ({msg})" if msg else f"확인 실패 (코드 {code})"

    return False, "알 수 없는 항목입니다."
