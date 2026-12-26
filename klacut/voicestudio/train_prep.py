"""Phase 3a.1-C — chuẩn bị dữ liệu huấn luyện LoRA từ tập sạch ĐÃ ĐÓNG BĂNG (không sửa hồ sơ, không tải mô hình).

Luồng: training_set_v1.json (đóng băng) -> tính hệ số âm lượng từng câu (giải mã trong RAM) -> job.json (đường dẫn .zv, đoạn
cắt, hệ số, lời) -> tools/voicetrain/features_worker.py chạy trong ~/.klacut/envs/vieneu (ONNX, ngoại tuyến) ->
<hồ sơ>/training/dataset_v1/{train,val,test}.jsonl.zv (MÃ HÓA DPAPI) + dataset_meta.json (không chứa âm thanh).
Không có file WAV nào được ghi ra đĩa.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from . import audio_qc as Q
from . import quality as QL
from .freeze import load_trainset
from .store import VoiceError, VoiceProfile, _atomic, _now

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "tools" / "voicetrain" / "features_worker.py"


def training_dir(vp: VoiceProfile) -> Path:
    return vp.dir / "training"


def dataset_dir(vp: VoiceProfile, version: str = "dataset_v1") -> Path:
    return training_dir(vp) / version


def build_job(vp: VoiceProfile, out_dir: Path, target_db: float = QL.EXPORT_TARGET_LEVEL,
              peak_db: float = QL.EXPORT_PEAK_CEIL) -> dict:
    """Hệ số âm lượng đo trên ĐÚNG đoạn đã cắt (y hệt export(normalize=True)). Kiểm SHA-256 từng bản thu trước khi dùng."""
    vp.require_consent()
    if not vp.frozen():
        raise VoiceError("Chỉ chuẩn bị dữ liệu huấn luyện từ bộ dữ liệu ĐÃ ĐÓNG BĂNG")
    ts = load_trainset(vp)
    items, gains = [], []
    for r in ts["rows"]:
        pcm = vp.read_take(r["sid"], r["tid"])
        if Q.sha256(Q.pcm_to_wav(pcm)) != r["wav_sha256"]:
            raise VoiceError(f"Bản thu {r['sid']}/{r['tid']} không khớp SHA-256 lúc đóng băng — dừng")
        a, b = r["trim"]
        seg = pcm[int(a * Q.SR): int(b * Q.SR)]
        lvl = Q.analyze(seg, "")["speech_level_db"]
        _, g = QL.normalize_gain(seg, lvl, target_db, peak_db)
        gains.append(g)
        items.append({"sid": r["sid"], "split": r["split"], "text": r["text"], "trim": r["trim"], "gain_db": g["gain_db"],
                      "zv_path": str(vp._take_path(r["sid"], r["tid"]))})
    return {"profile_id": vp.id, "out_dir": str(out_dir), "min_sec": 3.0, "max_sec": 15.0, "items": items,
            "trainset_version": ts["version"],
            "normalization": {"mode": "linear_gain", "target_speech_level_dbfs": target_db, "peak_ceiling_dbfs": peak_db,
                              "limited_by_peak": sum(g["limited_by_peak"] for g in gains),
                              "gain_db_min": min(g["gain_db"] for g in gains), "gain_db_max": max(g["gain_db"] for g in gains)}}


def vieneu_python() -> Path:
    from ..remake.dubbing import tts_env
    return tts_env.env_python()


def run_features(vp: VoiceProfile, version: str = "dataset_v1", python: str | None = None, timeout: float = 3600) -> dict:
    out = dataset_dir(vp, version)
    if out.exists() and any(out.glob("*.jsonl.zv")):
        raise VoiceError(f"{out} đã có dữ liệu — không ghi đè (đặt version khác)")
    out.mkdir(parents=True, exist_ok=True)
    job = build_job(vp, out)
    jf = out / "job.json"                                   # không chứa âm thanh: đường dẫn, đoạn cắt, hệ số, lời
    _atomic(jf, job)
    py = python or str(vieneu_python())
    if not Path(py).exists():
        raise VoiceError("Chưa có môi trường VieNeu (tools\\cai_giong_vieneu.bat)")
    from ..remake.dubbing import tts_env
    env = dict(os.environ, HF_HUB_OFFLINE="1", HF_HOME=str(tts_env.hf_home()), PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               TRANSFORMERS_OFFLINE="1")
    t0 = time.time()
    p = subprocess.run([py, "-X", "utf8", str(WORKER), str(jf)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=timeout, cwd=str(WORKER.parent),
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    (out / "features_log.txt").write_text(p.stdout[-20000:] + "\n--- stderr ---\n" + p.stderr[-20000:], encoding="utf-8")
    res = None
    for line in reversed(p.stdout.strip().splitlines()):
        if line.strip().startswith("{"):
            res = json.loads(line)
            break
    if p.returncode != 0 or not res or not res.get("ok"):
        raise VoiceError(f"Trích đặc trưng lỗi (mã {p.returncode}): {(res or {}).get('error') or p.stderr[-800:]}")
    files = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.glob("*.jsonl.zv"))}
    meta = {"schema": "klacut.voice.lora_dataset/1", "profile": vp.id, "version": version, "created": _now(),
            "trainset_version": job["trainset_version"], "normalization": job["normalization"], "worker": res,
            "files_sha256": files, "seconds": round(time.time() - t0, 1), "encrypted": "DPAPI (ZVD1, entropy = mã hồ sơ)",
            "method": "giống finetune/prepare_dataset.py (VieNeu-TTS 04044e1), ONNX/CPU, ngoại tuyến"}
    _atomic(out / "dataset_meta.json", meta)
    vp.audit(f"Chuẩn bị dữ liệu LoRA {version}: {res['per_split']} (bỏ {len(res['skipped'])})")
    return meta
