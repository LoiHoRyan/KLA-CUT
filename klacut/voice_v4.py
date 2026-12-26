"""KLACUT Voice V4 – 5 kiểu giọng: client trên máy chính gọi AI Render Server (máy phụ) — thao tác tts_klacut_v4.

Engine trên máy phụ: VoxCPM2 + LoRA bước 126 (ĐÚNG checkpoint của V2/V3) + 5 câu tham chiếu do chủ giọng thu, mỗi
câu là bản thắng nghe mù của một kiểu giọng. Chọn kiểu giọng theo từng câu. Dùng chung máy render, token, từ điển
phát âm với V2 (gọi lại voice_v2; không sửa module V2/V3). Không đổi giọng mặc định (V2)."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from . import voice_v2 as V2

NAME = "KLACUT Voice V4 – 5 kiểu giọng"
ENGINE_ID = "klacut_voice_v4_5kg126"
OPERATION = "tts_klacut_v4"
DEFAULT_REF = "ke_chuyen"
# Kiểu giọng (máy phụ chỉ nhận đúng danh sách trắng này, mỗi kiểu là 1 câu tham chiếu đã thắng nghe mù)
PRESETS = [("ke_chuyen", "Kể chuyện tự nhiên"), ("tam_su", "Tâm sự truyền cảm"), ("quang_cao", "Quảng cáo năng động"),
           ("thuyet_minh", "Thuyết minh chuyên nghiệp"), ("hai_huoc", "Vui vẻ hài hước")]


class VoiceV4Error(RuntimeError):
    pass


def status() -> dict:
    """Tình trạng engine V4 trên máy phụ (không nạp model)."""
    try:
        h = V2.client(timeout=5).health()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    ok = OPERATION in h.get("operations", [])
    return {"ok": ok, "health": h, "engine": (h.get("tts_engines") or {}).get(OPERATION),
            "error": None if ok else "AI Render Server chưa bật engine KLACUT Voice V4 (chạy SETUP_KLACUT_VOICE_V4.bat "
                                     "trên máy chạy AI Render Server rồi khởi động lại server)"}


def cache_key(text: str, seed: int, ref: str) -> str:
    return hashlib.sha1(f"{ENGINE_ID}|{ref}|{seed}|{text.strip()}".encode("utf-8")).hexdigest()[:12]


def synthesize(text: str, out_dir: Path, seed: int | None = None, ref: str | None = None, progress=None,
               cancelled=None, timeout: float = 900) -> dict:
    """Tạo 1 câu bằng V4 với kiểu giọng `ref` (mặc định kể chuyện tự nhiên). Trả {"path", "meta"}.
    Cùng lời + seed + kiểu giọng đã có trong out_dir -> dùng lại (không gọi máy phụ)."""
    text = (text or "").strip()
    if not text:
        raise VoiceV4Error("Chưa nhập lời thoại")
    if len(text) > 1000:
        raise VoiceV4Error("Lời thoại quá dài (tối đa 1000 ký tự / lần) — tách thành nhiều câu")
    ref = ref or DEFAULT_REF
    if ref not in dict(PRESETS):
        raise VoiceV4Error(f"Không có kiểu giọng '{ref}' (chọn: {', '.join(k for k, _ in PRESETS)})")
    seed = int(seed) if seed is not None else V2.new_seed()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = cache_key(text, seed, ref)
    wav, side = out_dir / f"zv4_{key}.wav", out_dir / f"zv4_{key}.json"
    if wav.is_file() and side.is_file():
        meta = json.loads(side.read_text(encoding="utf-8"))
        if hashlib.sha256(wav.read_bytes()).hexdigest() == meta.get("sha256"):
            return {"path": wav, "meta": meta, "cached": True}
    text_tts, lexv = V2.to_tts(text)
    c = V2.client()
    rid = "zv4-" + uuid.uuid4().hex
    if progress:
        progress(f"Đang gửi lên {V2.where()}…")
    job = c.submit_job({"request_id": rid, "operation": OPERATION,
                        "params": {"text": text_tts, "seed": seed, "ref": ref}})
    t0 = time.monotonic()
    while job["status"] in ("queued", "processing"):
        if cancelled and cancelled():
            raise VoiceV4Error(f"Đã hủy (job trên {V2.where()} vẫn có thể chạy xong; không ảnh hưởng dự án)")
        if time.monotonic() - t0 > timeout:
            raise VoiceV4Error(f"Hết thời gian chờ {V2.where()} (job {job['id']})")
        time.sleep(0.5)
        job = c.status(job["id"])
        if progress:
            w = V2.where()
            progress(f"{w.capitalize()} đang tạo giọng V4…" if job["status"] == "processing" else f"Đang chờ hàng đợi {w}…")
    if job["status"] != "completed":
        raise VoiceV4Error(f"{V2.where().capitalize()} báo lỗi: {job.get('error')}")
    tmp = out_dir / f"zv4_{key}.{uuid.uuid4().hex[:6]}.part"
    try:
        dl = c.download(job["id"], tmp)
        tmp.replace(wav)
    finally:
        tmp.unlink(missing_ok=True)
    em = job.get("meta") or {}
    meta = {"engine": ENGINE_ID, "name": NAME, "ref": ref, "text": text, "text_tts": text_tts,
            "lexicon_version": lexv, "seed": seed, "job_id": job["id"], "sha256": dl["sha256"],
            "seconds": em.get("seconds"), "sample_rate": em.get("sample_rate"), "trim": em.get("trim"),
            "gen_s": em.get("gen_s"), "server_engine": em.get("engine"), "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmpj = side.with_suffix(".json.part")
    tmpj.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    tmpj.replace(side)
    return {"path": wav, "meta": meta, "cached": False}
