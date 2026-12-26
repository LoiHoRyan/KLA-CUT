"""KLACUT Voice V3 – Diễn cảm: client trên máy chính gọi AI Render Server (máy phụ) — thao tác tts_klacut_v3.

Engine trên máy phụ: VoxCPM2 + LoRA bước 126 (ĐÚNG checkpoint của V2) + câu tham chiếu do chủ giọng thu diễn cảm
(nghe mù 12/11/2026: R08 thắng ở tự nhiên / cảm xúc / giống giọng / miền Nam). Chọn câu tham chiếu theo từng câu
(preset). Dùng chung máy render, token, từ điển phát âm với V2 (gọi lại voice_v2, không sửa module V2).
Không đổi giọng mặc định: V2 vẫn là engine mặc định cho tới khi người dùng chọn khác."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from . import voice_v2 as V2

NAME = "KLACUT Voice V3 – Diễn cảm"
ENGINE_ID = "klacut_voice_v3_dc126"
OPERATION = "tts_klacut_v3"
DEFAULT_REF = "R08"
# Câu tham chiếu đã nghe mù (máy phụ chỉ nhận đúng danh sách trắng này, kiểm SHA-256 khi nạp)
PRESETS = [("R08", "Diễn cảm (mặc định V3)"), ("R02", "Kể chuyện"), ("R07", "Tâm sự"), ("s0522", "Tự nhiên (như V2)")]


class VoiceV3Error(RuntimeError):
    pass


def status() -> dict:
    """Tình trạng engine V3 trên máy phụ (không nạp model)."""
    try:
        h = V2.client(timeout=5).health()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    ok = OPERATION in h.get("operations", [])
    return {"ok": ok, "health": h, "engine": (h.get("tts_engines") or {}).get(OPERATION),
            "error": None if ok else "AI Render Server chưa bật engine KLACUT Voice V3 (chạy SETUP_KLACUT_VOICE_V3.bat "
                                     "trên máy chạy AI Render Server rồi khởi động lại server)"}


def cache_key(text: str, seed: int, ref: str) -> str:
    return hashlib.sha1(f"{ENGINE_ID}|{ref}|{seed}|{text.strip()}".encode("utf-8")).hexdigest()[:12]


def synthesize(text: str, out_dir: Path, seed: int | None = None, ref: str | None = None, progress=None,
               cancelled=None, timeout: float = 900) -> dict:
    """Tạo 1 câu bằng V3 với câu tham chiếu `ref` (mặc định R08). Trả {"path", "meta"}.
    Cùng lời + seed + tham chiếu đã có trong out_dir -> dùng lại (không gọi máy phụ)."""
    text = (text or "").strip()
    if not text:
        raise VoiceV3Error("Chưa nhập lời thoại")
    if len(text) > 1000:
        raise VoiceV3Error("Lời thoại quá dài (tối đa 1000 ký tự / lần) — tách thành nhiều câu")
    ref = ref or DEFAULT_REF
    if ref not in dict(PRESETS):
        raise VoiceV3Error(f"Không có câu tham chiếu '{ref}' (chọn: {', '.join(k for k, _ in PRESETS)})")
    seed = int(seed) if seed is not None else V2.new_seed()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = cache_key(text, seed, ref)
    wav, side = out_dir / f"zv3_{key}.wav", out_dir / f"zv3_{key}.json"
    if wav.is_file() and side.is_file():
        meta = json.loads(side.read_text(encoding="utf-8"))
        if hashlib.sha256(wav.read_bytes()).hexdigest() == meta.get("sha256"):
            return {"path": wav, "meta": meta, "cached": True}
    text_tts, lexv = V2.to_tts(text)
    c = V2.client()
    rid = "zv3-" + uuid.uuid4().hex
    if progress:
        progress(f"Đang gửi lên {V2.where()}…")
    job = c.submit_job({"request_id": rid, "operation": OPERATION,
                        "params": {"text": text_tts, "seed": seed, "ref": ref}})
    t0 = time.monotonic()
    while job["status"] in ("queued", "processing"):
        if cancelled and cancelled():
            raise VoiceV3Error(f"Đã hủy (job trên {V2.where()} vẫn có thể chạy xong; không ảnh hưởng dự án)")
        if time.monotonic() - t0 > timeout:
            raise VoiceV3Error(f"Hết thời gian chờ {V2.where()} (job {job['id']})")
        time.sleep(0.5)
        job = c.status(job["id"])
        if progress:
            w = V2.where()
            progress(f"{w.capitalize()} đang tạo giọng V3…" if job["status"] == "processing" else f"Đang chờ hàng đợi {w}…")
    if job["status"] != "completed":
        raise VoiceV3Error(f"{V2.where().capitalize()} báo lỗi: {job.get('error')}")
    tmp = out_dir / f"zv3_{key}.{uuid.uuid4().hex[:6]}.part"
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
