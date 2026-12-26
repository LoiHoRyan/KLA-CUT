"""KLACUT Voice V2 – Fine-tune: client gọi AI Render Server (mặc định máy này local) để tạo giọng.

Engine: VoxCPM2 + LoRA fine-tune bước 126 (r32/a32) + câu tham chiếu s0522.
Ở đây chỉ: áp từ điển phát âm, gửi job, chờ, tải WAV về (kiểm SHA-256), ghi kèm file .json mô tả.

Cấu hình (~/.klacut/config.json, đều có mặc định):
  "render_server_mode": "local" | "remote"   (mặc định local = máy này)
  "render_server_url": "http://127.0.0.1:8770"                 (máy phụ / LAN nếu tự cấu hình)
  "render_server_token_file": "~/.klacut/render-server-token.txt"
  "render_server_local_url": "http://127.0.0.1:8770"             (AI Render Server chạy trên chính máy này)
  "render_server_local_token_file": "~/.klacut/render-server-token-local.txt"
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import random
import socket
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .util import home_dir, load_config

NAME = "KLACUT Voice V2 – Fine-tune"
ENGINE_ID = "klacut_voice_v2_ft126"
OPERATION = "tts_klacut_v2"
DEFAULT_URL = "http://127.0.0.1:8770"
DEFAULT_LOCAL_URL = "http://127.0.0.1:8770"
MODES = {"local": "Máy này (local)", "remote": "Máy phụ (LAN)"}
WHERE = {"local": "máy này", "remote": "máy phụ"}


class VoiceV2Error(RuntimeError):
    pass


def settings() -> dict:
    """Máy render đang dùng + cả hai cấu hình. mode lạ / thiếu -> local."""
    cfg = load_config()
    mode = cfg.get("render_server_mode") or "local"
    if mode not in MODES:
        mode = "local"
    remote = {"url": cfg.get("render_server_url") or DEFAULT_URL,
              "token_file": Path(cfg.get("render_server_token_file")
                                 or str(home_dir() / "render-server-token.txt")).expanduser()}
    local = {"url": cfg.get("render_server_local_url") or DEFAULT_LOCAL_URL,
             "token_file": Path(cfg.get("render_server_local_token_file")
                                or str(home_dir() / "render-server-token-local.txt")).expanduser()}
    cur = local if mode == "local" else remote
    return {"mode": mode, "mode_name": MODES[mode], "where": WHERE[mode], "url": cur["url"],
            "token_file": cur["token_file"], "local": local, "remote": remote}


def where() -> str:
    """'máy này' / 'máy phụ' — dùng trong thông báo (không ghi cứng 'máy phụ' khi đang chạy local)."""
    return settings()["where"]


def set_mode(mode: str) -> dict:
    """Đổi máy render (local | remote). Chỉ ghi khóa render_server_mode; URL / token hai bên giữ nguyên."""
    if mode not in MODES:
        raise VoiceV2Error(f"Chế độ máy render không hợp lệ: {mode}. Có: {', '.join(MODES)}")
    from .util import save_config
    cfg = load_config()
    if cfg.get("render_server_mode") != mode:
        cfg["render_server_mode"] = mode
        save_config(cfg)
    return settings()


_RESOLVED: dict[str, tuple[str, float]] = {}


def _resolved_url(url: str) -> str:
    """Đổi tên máy LAN sang IPv4 một lần / 10 phút: trên Windows mỗi lần phân giải tên LAN có thể mất
    hàng chục giây, nếu để http.client tự phân giải thì mỗi lần hỏi trạng thái job đều chậm theo."""
    u = urlsplit(url)
    host = u.hostname or ""
    try:
        ipaddress.ip_address(host)
        return url
    except ValueError:
        pass
    hit = _RESOLVED.get(host)
    if not hit or time.monotonic() - hit[1] > 600:
        try:
            ip = socket.getaddrinfo(host, u.port or 80, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        except OSError as e:
            raise VoiceV2Error(f"Không tìm thấy máy render '{host}' trong mạng LAN: {e}") from e
        hit = _RESOLVED[host] = (ip, time.monotonic())
    netloc = hit[0] + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, netloc, u.path, u.query, u.fragment))


def client(timeout: float = 30):
    from .remote_render import RenderClient
    st = settings()
    if not st["token_file"].is_file():
        if st["mode"] == "local":
            raise VoiceV2Error(f"Chưa có token AI Render Server local: {st['token_file']}. Bật "
                               "START_AI_RENDER_LOCAL.bat rồi chạy tools\\render_local_1_kiem_thu_server.bat "
                               "(tự chép token, không in ra).")
        raise VoiceV2Error(f"Chưa có token máy render: {st['token_file']}. Chép data\\server-token.txt của AI Render "
                           "Server (máy phụ) về đường dẫn này.")
    return RenderClient(st["token_file"].read_text(encoding="utf-8"), _resolved_url(st["url"]), timeout=timeout)


def release_tts(reason: str, wait_s: float = 20.0) -> dict:
    """Nhường GPU: xin AI Render Server nhả model giọng V2/V3/V4 (chỉ khi không câu nào đang tạo / chờ).
    Server cũ chưa có chức năng này -> {"ok": False, "unsupported": True}."""
    try:
        return client(timeout=wait_s + 40).release_gpu(reason, wait_s)
    except RuntimeError as e:
        if "HTTP 404" in str(e):
            return {"ok": False, "unsupported": True, "busy": "AI Render Server chưa hỗ trợ nhường GPU (cần cập nhật)"}
        raise


def to_tts(text: str) -> tuple[str, int | None]:
    """Từ điển phát âm ở mức chữ (như lúc đánh giá VoxCPM2): thuật ngữ có cách đọc chữ Việt thì thay (KLACUT -> da ta,
    mã ZT012 -> dét tê không một hai, size L -> size lờ…); thuật ngữ chỉ có IPA (vd. Comfort) giữ nguyên chữ gốc."""
    from .voicestudio import lexicon as LX
    st = LX.Store(home_dir() / "voice_lexicon")
    try:
        lex = st.load()
    except Exception:                       # chưa có từ điển -> dùng chữ gốc (không chặn tạo giọng)
        return text.strip(), None
    t, _mp, hits = LX.apply(text, lex, use_say_equivalent=True)
    for h in hits:
        if h.get("placeholder"):
            t = t.replace(h["placeholder"], text[h["start"]:h["end"]], 1)
    if any(p in t for p in LX.PLACEHOLDERS):
        raise VoiceV2Error(f"Từ điển phát âm còn từ giữ chỗ không đọc được: {t}")
    return t.strip(), lex.get("_version")


def status() -> dict:
    """Tình trạng engine trên máy phụ (không nạp model)."""
    st = settings()
    base = {"mode": st["mode"], "mode_name": st["mode_name"], "url": st["url"]}
    try:
        h = client(timeout=5).health()
    except Exception as e:
        return {**base, "ok": False, "error": f"{st['mode_name']} {st['url']}: {e}"}
    return {**base, "ok": OPERATION in h.get("operations", []), "health": h,
            "error": None if OPERATION in h.get("operations", []) else "AI Render Server chưa bật engine KLACUT Voice V2"}


def new_seed() -> int:
    return random.randrange(1, 2 ** 31 - 1)


def cache_key(text: str, seed: int) -> str:
    return hashlib.sha1(f"{ENGINE_ID}|{seed}|{text.strip()}".encode("utf-8")).hexdigest()[:12]


def synthesize(text: str, out_dir: Path, seed: int | None = None, progress=None, cancelled=None,
               timeout: float = 900) -> dict:
    """Tạo 1 câu. Trả {"path", "meta"}. Cùng lời + seed đã có trong out_dir -> dùng lại (không gọi máy phụ)."""
    text = (text or "").strip()
    if not text:
        raise VoiceV2Error("Chưa nhập lời thoại")
    if len(text) > 1000:
        raise VoiceV2Error("Lời thoại quá dài (tối đa 1000 ký tự / lần) — tách thành nhiều câu")
    seed = int(seed) if seed is not None else new_seed()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = cache_key(text, seed)
    wav, side = out_dir / f"zv2_{key}.wav", out_dir / f"zv2_{key}.json"
    if wav.is_file() and side.is_file():
        meta = json.loads(side.read_text(encoding="utf-8"))
        if hashlib.sha256(wav.read_bytes()).hexdigest() == meta.get("sha256"):
            return {"path": wav, "meta": meta, "cached": True}
    text_tts, lexv = to_tts(text)
    c = client()
    rid = "zv2-" + uuid.uuid4().hex
    if progress:
        progress(f"Đang gửi lên {where()}…")
    job = c.submit_job({"request_id": rid, "operation": OPERATION, "params": {"text": text_tts, "seed": seed}})
    t0 = time.monotonic()
    while job["status"] in ("queued", "processing"):
        if cancelled and cancelled():
            raise VoiceV2Error(f"Đã hủy (job trên {where()} vẫn có thể chạy xong; không ảnh hưởng dự án)")
        if time.monotonic() - t0 > timeout:
            raise VoiceV2Error(f"Hết thời gian chờ {where()} (job {job['id']})")
        time.sleep(0.5)
        job = c.status(job["id"])
        if progress:
            w = where()
            progress(f"{w.capitalize()} đang tạo giọng…" if job["status"] == "processing" else f"Đang chờ hàng đợi {w}…")
    if job["status"] != "completed":
        raise VoiceV2Error(f"{where().capitalize()} báo lỗi: {job.get('error')}")
    tmp = out_dir / f"zv2_{key}.{uuid.uuid4().hex[:6]}.part"
    try:
        dl = c.download(job["id"], tmp)
        tmp.replace(wav)
    finally:
        tmp.unlink(missing_ok=True)
    em = job.get("meta") or {}
    meta = {"engine": ENGINE_ID, "name": NAME, "text": text, "text_tts": text_tts, "lexicon_version": lexv,
            "seed": seed, "job_id": job["id"], "sha256": dl["sha256"], "seconds": em.get("seconds"),
            "sample_rate": em.get("sample_rate"), "trim": em.get("trim"), "gen_s": em.get("gen_s"),
            "server_engine": em.get("engine"), "render_mode": settings()["mode"], "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmpj = side.with_suffix(".json.part")
    tmpj.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    tmpj.replace(side)
    return {"path": wav, "meta": meta, "cached": False}
