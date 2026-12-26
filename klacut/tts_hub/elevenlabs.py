"""ElevenLabs (API chính thức, HTTPS) cho TTS chung của KLACUT.

- API key: lưu bằng Windows DPAPI (voicestudio.crypto) ở ~/.klacut/secrets/elevenlabs.key — KHÔNG ghi vào dự án, log,
  Git; không bao giờ in ra. Ngoài Windows chỉ lưu được khi bật chế độ kiểm thử (KLACUT_VOICE_ALLOW_PLAIN=1).
- Danh sách model / voice / hạn mức lấy từ chính tài khoản (GET, không tính phí). Không ghi cứng danh sách model.
- Tạo giọng (POST, TÍNH PHÍ): chỉ khi người dùng đã xác nhận. KHÔNG tự gọi lại: nếu mạng đứt sau khi đã gửi, tra lịch sử
  ElevenLabs (GET) xem bản đã được tạo chưa -> có thì tải bản đó (không tính phí lần nữa), không thì báo "chưa rõ".
- Chỉ gửi lời cần đọc + tham số giọng.
Địa chỉ API đổi được cho kiểm thử bằng KLACUT_ELEVENLABS_BASE (máy chủ giả có nhãn rõ).
"""
from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..util import home_dir

BASE = "https://api.elevenlabs.io"
SECRET_ID = "elevenlabs-api-key"
GET_TIMEOUT = 15
POST_TIMEOUT = 120
GET_RETRIES = 2


class ElevenLabsError(RuntimeError):
    def __init__(self, msg: str, kind: str = "error", status: int | None = None):
        super().__init__(msg)
        self.kind, self.status = kind, status


# ------------------------------------------------------------------ khóa API
def key_path() -> Path:
    return home_dir() / "secrets" / "elevenlabs.key"


def save_key(key: str) -> None:
    from ..voicestudio import crypto
    key = (key or "").strip()
    if len(key) < 20:
        raise ElevenLabsError("API key không hợp lệ (quá ngắn)", "invalid_key")
    d = key_path().parent
    d.mkdir(parents=True, exist_ok=True)
    try:
        crypto.restrict_dir(d)
    except Exception:
        pass
    blob = crypto.protect(key.encode("utf-8"), SECRET_ID)
    tmp = key_path().with_suffix(".part")
    tmp.write_bytes(blob)
    tmp.replace(key_path())


def clear_key() -> bool:
    p = key_path()
    if p.exists():
        p.unlink()
        return True
    return False


def has_key() -> bool:
    return key_path().is_file()


def _key() -> str:
    from ..voicestudio import crypto
    if not has_key():
        raise ElevenLabsError("Chưa nhập API key ElevenLabs (Cài đặt › ElevenLabs)", "no_key")
    try:
        return crypto.unprotect(key_path().read_bytes(), SECRET_ID).decode("utf-8")
    except crypto.CryptoUnavailable as e:
        raise ElevenLabsError(f"Không mở được API key đã lưu: {e}", "no_key") from e


def base_url() -> str:
    return (os.environ.get("KLACUT_ELEVENLABS_BASE") or BASE).rstrip("/")


# ------------------------------------------------------------------ HTTP
def _err(e: urllib.error.HTTPError) -> ElevenLabsError:
    try:
        body = json.loads(e.read().decode("utf-8", "replace"))
        det = body.get("detail", body)
        msg = det.get("message") if isinstance(det, dict) else (det[0].get("msg") if isinstance(det, list) and det else det)
        status = det.get("status") if isinstance(det, dict) else None
    except Exception:
        msg, status = "", None
    kind = {401: "auth", 403: "auth", 404: "not_found", 422: "invalid", 429: "rate_limit"}.get(e.code, "http")
    if status in ("quota_exceeded",) or "quota" in str(msg).lower() or "credits" in str(msg).lower():
        kind = "quota"
    text = {"auth": "API key sai hoặc không có quyền", "quota": "Tài khoản hết hạn mức ký tự",
            "rate_limit": "ElevenLabs đang giới hạn tốc độ / quá nhiều yêu cầu cùng lúc"}.get(kind, f"HTTP {e.code}")
    return ElevenLabsError(f"{text}: {msg}" if msg else text, kind, e.code)


def _get(path: str, params: dict | None = None, raw: bool = False):
    """GET (không tính phí): thử lại an toàn khi lỗi mạng / 5xx / 429."""
    url = base_url() + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    from ..ai_hub import cost
    cost.guard(url, "GET")                                    # chỉ endpoint đọc (không tính phí) mới qua
    last = None
    for i in range(GET_RETRIES + 1):
        req = urllib.request.Request(url, headers={"xi-api-key": _key(), "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=GET_TIMEOUT) as r:
                data = r.read()
                return data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            last = _err(e)
            if e.code < 500 and e.code != 429:
                raise last
        except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as e:
            last = ElevenLabsError(f"Không kết nối được ElevenLabs: {getattr(e, 'reason', e)}", "network")
        time.sleep(1.0 * (i + 1))
    raise last


# ------------------------------------------------------------------ đọc tài khoản (miễn phí)
def subscription() -> dict:
    s = _get("/v1/user/subscription")
    used, lim = s.get("character_count"), s.get("character_limit")
    return {"tier": s.get("tier"), "character_count": used, "character_limit": lim,
            "remaining": (lim - used) if isinstance(lim, int) and isinstance(used, int) else None,
            "reset_unix": s.get("next_character_count_reset_unix"), "status": s.get("status")}


def models() -> list[dict]:
    out = []
    for m in _get("/v1/models"):
        if not m.get("can_do_text_to_speech", True):
            continue
        rates = m.get("model_rates") or {}
        out.append({"id": m["model_id"], "name": m.get("name") or m["model_id"],
                    "languages": [x.get("language_id") for x in m.get("languages") or []],
                    "multiplier": rates.get("character_cost_multiplier"),
                    "max_chars": m.get("max_characters_request_subscribed_user") or m.get(
                        "max_characters_request_free_user"),
                    "can_use_style": m.get("can_use_style"), "can_use_speaker_boost": m.get("can_use_speaker_boost"),
                    "description": m.get("description") or ""})
    return out


def voices(limit_pages: int = 10) -> list[dict]:
    out, token = [], None
    for _ in range(limit_pages):
        params = {"page_size": 100}
        if token:
            params["next_page_token"] = token
        d = _get("/v2/voices", params)
        for v in d.get("voices") or []:
            lab = v.get("labels") or {}
            out.append({"id": v["voice_id"], "name": v.get("name") or v["voice_id"], "category": v.get("category"),
                        "labels": ", ".join(str(x) for x in lab.values() if x)[:80]})
        if not d.get("has_more"):
            break
        token = d.get("next_page_token")
    return out


def check() -> dict:
    """Kiểm tra kết nối: chỉ gọi GET (không tính phí)."""
    try:
        return {"ok": True, "subscription": subscription()}
    except ElevenLabsError as error:
        if error.status not in (401, 403) or not re.search(r"\buser_read\b", str(error)):
            raise
    return {"ok": True, "subscription": None, "voices": voices(), "models": models()}


def estimate(text: str, model: dict | None) -> dict:
    """Số ký tự sẽ bị trừ. Chỉ nhân hệ số khi API trả hệ số của model; KHÔNG quy ra tiền (giá khác theo gói)."""
    n = len(text)
    mult = (model or {}).get("multiplier")
    return {"chars": n, "multiplier": mult, "charged_chars": round(n * float(mult)) if mult is not None else None}


# ------------------------------------------------------------------ tạo giọng (TÍNH PHÍ)
VOICE_SETTINGS = ("stability", "similarity_boost", "style", "use_speaker_boost", "speed")


def _find_in_history(text: str, voice_id: str, model_id: str, since_unix: float) -> dict | None:
    try:
        d = _get("/v1/history", {"page_size": 20})
    except ElevenLabsError:
        return None
    for h in d.get("history") or []:
        if h.get("text") == text and h.get("voice_id") == voice_id and (h.get("model_id") in (None, model_id)) \
                and float(h.get("date_unix") or 0) >= since_unix - 5:
            return h
    return None


def synthesize(text: str, voice_id: str, model_id: str, out_path: Path, settings: dict | None = None,
               seed: int | None = None, language_code: str | None = None,
               output_format: str = "mp3_44100_128") -> dict:
    """Gọi 1 lần (không tự gọi lại). Trả {path, request_id, character_cost, recovered}."""
    body = {"text": text, "model_id": model_id}
    vs = {k: v for k, v in (settings or {}).items() if k in VOICE_SETTINGS and v is not None}
    if vs:
        body["voice_settings"] = vs
    if seed is not None:
        body["seed"] = int(seed)
    if language_code:
        body["language_code"] = language_code
    url = f"{base_url()}/v1/text-to-speech/{urllib.parse.quote(voice_id)}?output_format={output_format}"
    from ..ai_hub import cost
    cost.guard(url, "POST", model_id)                         # Mốc 5: phải có vé duyệt đúng model
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"xi-api-key": _key(), "Content-Type": "application/json",
                                          "Accept": "audio/mpeg"})
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".part")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=POST_TIMEOUT) as r:
            data = r.read()
            hdr = {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        raise _err(e)                                         # máy chủ đã trả lời -> trạng thái rõ, không gọi lại
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ConnectionRefusedError):
            raise ElevenLabsError("Không kết nối được ElevenLabs (yêu cầu chưa được gửi)", "network") from e
        return _recover(text, voice_id, model_id, out_path, t0, e)
    except (socket.timeout, TimeoutError, ConnectionError) as e:
        return _recover(text, voice_id, model_id, out_path, t0, e)
    if not data:
        raise ElevenLabsError("ElevenLabs trả về âm thanh rỗng", "empty")
    tmp.write_bytes(data)
    tmp.replace(out_path)
    cost = hdr.get("character-cost") or hdr.get("x-character-count")
    if cost and str(cost).isdigit():
        from ..ai_hub import cost as _cost
        _cost.record_actual(characters=int(cost))           # ký tự THỰC TẾ ElevenLabs báo trừ
    return {"path": str(out_path), "request_id": hdr.get("request-id") or hdr.get("history-item-id"),
            "character_cost": int(cost) if cost and str(cost).isdigit() else None, "recovered": False,
            "seconds": round(time.time() - t0, 2)}


def _recover(text, voice_id, model_id, out_path: Path, t0: float, e) -> dict:
    """Mạng đứt SAU KHI đã gửi: không gọi lại POST. Tra lịch sử (GET, miễn phí) -> có bản thì tải về."""
    h = _find_in_history(text, voice_id, model_id, t0)
    if h is None:
        from ..ai_hub import cost
        cost.mark_unknown()
        raise ElevenLabsError(f"Mất kết nối trong lúc tạo giọng ({e}). CHƯA RÕ ElevenLabs đã tạo / tính phí hay chưa — "
                              "xem Lịch sử trên elevenlabs.io trước khi bấm tạo lại.", "unknown")
    data = _get(f"/v1/history/{urllib.parse.quote(h['history_item_id'])}/audio", raw=True)
    out_path.write_bytes(data)
    return {"path": str(out_path), "request_id": h["history_item_id"], "character_cost": None, "recovered": True,
            "seconds": round(time.time() - t0, 2)}
