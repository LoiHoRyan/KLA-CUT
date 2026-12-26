"""TRAIN GIỌNG NÂNG CAO — fine-tune LoRA VoxCPM2 trên MÁY KHÁCH từ hồ sơ Voice Studio (bản thu đã duyệt).

Luồng: kiểm máy (NVIDIA ≥ 12 GB, RAM ≥ 32 GB, ổ trống ≥ 25 GB, có bộ VoxCPM2) -> chuẩn bị dữ liệu (cắt + cân âm lượng
các câu đã duyệt, chia train/val cố định) -> chạy tts_hub/voxcpm_train.py ở tiến trình riêng (Dừng = file STOP, chạy lại
= tiếp tục từ checkpoint latest; early stopping) -> xong: ghi profile["trained"] (LoRA best) + XÓA file WAV không mã hóa.
Giọng đã train hiện trong TTS > 'Giọng của tôi' (đuôi "đã train")."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import myvoice as MV

NEED_VRAM_MB = 11500          # card 12 GB báo ~12 282 MB; đo train bf16: đỉnh 7,4 GB (+ dư cho câu dài)
NEED_RAM_GB = 30.0            # máy 32 GB báo ~31,8 GB; đo đỉnh RAM 14,6 GB
NEED_DISK_GB = 25.0
MIN_MINUTES, GOOD_MINUTES = 10.0, 30.0
TARGET_STEPS = 120            # như Ken LoRA 120 (436 câu); ít dữ liệu thì giảm để không học vẹt (≤ 4 vòng dữ liệu)
MIN_STEPS = 30
MIN_SEC, MAX_SEC = 1.5, 15.0
TRAINER = Path(__file__).with_name("tts_hub") / "voxcpm_train.py"
PROCS: dict[str, subprocess.Popen] = {}

BASE_CONFIG = {"lora": {"enable_lm": True, "enable_dit": True, "enable_proj": False, "r": 32, "alpha": 32,
                        "dropout": 0.0},
               "batch_size": 1, "grad_accum_steps": 8, "epochs": 3, "learning_rate": 1e-4, "weight_decay": 0.01,
               "warmup_ratio": 0.1, "max_grad_norm": 1.0, "lambdas": {"loss/diff": 1.0, "loss/stop": 1.0},
               "sample_rate": 16000, "max_sample_tokens": 1024, "seed": 20261110, "val_every_epochs": 0.25,
               "early_stop_patience": 999, "early_stop_min_delta": 0.002, "frozen_dtype": "bfloat16"}


class TrainError(RuntimeError):
    pass


# ------------------------------------------------------------------ kiểm máy
def total_ram_gb() -> float:
    if os.name == "nt":
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys / 1024 ** 3
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3


def machine_check() -> dict:
    """Từng điều kiện: {name, ok, have, need, fix}. ok tổng = tất cả đạt."""
    from . import gpu_guard as G
    from .remake.sysinfo import disk_free_gb
    from .util import home_dir
    gpu = G.query()
    vram = (gpu or {}).get("total", 0)
    ram = total_ram_gb()
    disk = disk_free_gb(home_dir())
    rt = MV.runtime()
    items = [
        {"name": "Card NVIDIA", "ok": vram >= NEED_VRAM_MB, "have": f"{vram / 1024:.0f} GB VRAM" if gpu else "không có",
         "need": "≥ 12 GB VRAM", "fix": "Cần card NVIDIA 12 GB trở lên (RTX 3060 12GB, 4070, 4080, 5070 Ti…)"},
        {"name": "RAM", "ok": ram >= NEED_RAM_GB, "have": f"{ram:.0f} GB", "need": "≥ 32 GB",
         "fix": "Nâng RAM lên 32 GB"},
        {"name": "Ổ trống", "ok": disk >= NEED_DISK_GB, "have": f"{disk:.0f} GB", "need": f"≥ {NEED_DISK_GB:.0f} GB",
         "fix": "Dọn ổ chứa thư mục KLACUT (~/.klacut)"},
        {"name": "Bộ VoxCPM2", "ok": bool(rt.get("dir")), "have": rt.get("dir") or "chưa cài", "need": "đã cài (~9 GB)",
         "fix": "☰ > Thiết lập thành phần > 'Bộ tạo & train giọng VoxCPM2'"},
    ]
    return {"ok": all(i["ok"] for i in items), "items": items, "runtime": rt}


# ------------------------------------------------------------------ hồ sơ / dữ liệu
def workdir(pid: str) -> Path:
    from .voicestudio.store import VoiceProfile
    return VoiceProfile.open(pid).dir / "training" / "voxcpm2"


def approved_rows(vp) -> list[dict]:
    """Các câu đã DUYỆT (chọn bản tốt nhất) + đoạn cắt; bỏ câu ngoài 1,5–15 giây."""
    sc = {s["id"]: s for s in vp.script()}
    d = vp.data()
    rows = []
    for sid, e in d["sentences"].items():
        tid = e.get("chosen")
        if not tid or sid not in sc:
            continue
        t = next((x for x in e["takes"] if x["id"] == tid), None)
        if not t:
            continue
        a, b = t["metrics"]["trim"]
        if not MIN_SEC <= b - a <= MAX_SEC:
            continue
        rows.append({"sid": sid, "tid": tid, "text": sc[sid]["text"], "trim": [a, b], "sec": round(b - a, 3),
                     "score": (t.get("score") or {}).get("total", 50)})
    return sorted(rows, key=lambda r: r["sid"])


def candidates() -> list[dict]:
    from .voicestudio.store import VoiceProfile, list_profiles, voices_root
    if not voices_root().is_dir():
        return []
    out = []
    for p in list_profiles():
        if not p["consent_valid"]:
            continue
        try:
            vp = VoiceProfile.open(p["id"])
            rows = approved_rows(vp)
            prof = vp.profile()
        except Exception as e:                                         # hồ sơ hỏng -> bỏ qua
            print(f"[train] bỏ hồ sơ {p['id']}: {e}", file=sys.stderr)
            continue
        out.append({"id": p["id"], "name": p["name"], "owner": p["owner"], "sentences": len(rows),
                    "minutes": round(sum(r["sec"] for r in rows) / 60, 1), "trained": prof.get("trained")})
    return out


def prepare(pid: str) -> dict:
    """Ghi WAV 48 kHz (cắt + cân âm lượng) + train/val.jsonl + config.json vào <hồ sơ>/training/voxcpm2."""
    from .voicestudio import audio_qc as Q
    from .voicestudio import crypto
    from .voicestudio import quality as QL
    from .voicestudio.store import VoiceProfile
    vp = VoiceProfile.open(pid)
    vp.require_consent()
    rows = approved_rows(vp)
    minutes = sum(r["sec"] for r in rows) / 60
    if minutes < MIN_MINUTES:
        raise TrainError(f"Mới có {minutes:.1f} phút câu đã duyệt — cần ít nhất {MIN_MINUTES:.0f} phút "
                         f"(nên {GOOD_MINUTES:.0f}–45 phút). Thu thêm trong Voice Studio.")
    rt = MV.runtime()
    if not rt.get("dir"):
        raise TrainError("Chưa cài bộ VoxCPM2")
    wd = workdir(pid)
    data = wd / "data"
    if data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True)
    crypto.restrict_dir(wd)
    n_val = max(3, min(25, round(len(rows) * 0.05)))
    by_hash = sorted(rows, key=lambda r: hashlib.sha256(r["sid"].encode()).hexdigest())
    val_ids = {r["sid"] for r in by_hash[:n_val]}
    man = {"train": [], "val": []}
    for r in rows:
        pcm = vp.read_take(r["sid"], r["tid"])
        a, b = r["trim"]
        seg = pcm[int(a * Q.SR): int(b * Q.SR)]
        seg, g = QL.normalize_gain(seg, Q.analyze(seg, "")["speech_level_db"])
        f = data / f"{r['sid']}.wav"
        f.write_bytes(Q.pcm_to_wav(seg))
        man["val" if r["sid"] in val_ids else "train"].append(
            {"id": r["sid"], "audio": str(f), "text": r["text"], "duration": r["sec"], "gain_db": g["gain_db"]})
    for k, v in man.items():
        (wd / f"{k}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in v), encoding="utf-8")
    per_step = BASE_CONFIG["batch_size"] * BASE_CONFIG["grad_accum_steps"]
    steps = max(MIN_STEPS, min(TARGET_STEPS, round(len(man["train"]) * 4 / per_step)))
    cfg = dict(BASE_CONFIG, max_steps=steps, package_dir=rt["dir"], out_dir=str(wd / "run"), train_manifest=str(wd / "train.jsonl"),
               val_manifest=str(wd / "val.jsonl"))
    (wd / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    info = {"train": len(man["train"]), "val": len(man["val"]), "minutes": round(minutes, 1), "steps": steps,
            "prepared": time.strftime("%Y-%m-%d %H:%M:%S")}
    (wd / "prepared.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return info


# ------------------------------------------------------------------ chạy / dừng / trạng thái
def _log(pid: str) -> Path:
    return workdir(pid) / "run" / "train_log.jsonl"


def is_running(pid: str) -> bool:
    p = PROCS.get(pid)
    if p is not None:
        return p.poll() is None
    f = _log(pid)                       # app mở lại khi đang train: log còn được ghi trong 3 phút gần đây
    if not f.exists() or time.time() - f.stat().st_mtime > 180:
        return False
    ev = _events(pid)
    return bool(ev) and ev[-1].get("event") != "end"


def start(pid: str, python: str | None = None) -> dict:
    """Bắt đầu hoặc TIẾP TỤC (có checkpoint latest thì train tiếp từ đó)."""
    from . import gpu_guard as G
    from .voicestudio.store import VoiceProfile
    VoiceProfile.open(pid).require_consent()
    if is_running(pid):
        raise TrainError("Đang train giọng này rồi")
    wd = workdir(pid)
    if not (wd / "config.json").exists() or not (wd / "data").is_dir():
        raise TrainError("Chưa chuẩn bị dữ liệu")
    chk = machine_check()
    if python is None:
        if not chk["ok"]:
            raise TrainError("Máy chưa đủ điều kiện: " + "; ".join(f"{i['name']} {i['have']} (cần {i['need']})"
                                                                   for i in chk["items"] if not i["ok"]))
        python = chk["runtime"]["python"]
        MV.shutdown()                                   # trả VRAM của bộ tạo giọng nhanh trước khi train
        g = G.query()
        if g and g["free"] < NEED_VRAM_MB - 2500:
            raise TrainError(f"GPU đang bận (còn trống {g['free'] // 1024} GB) — đóng app dùng GPU khác rồi thử lại")
    (wd / "run").mkdir(parents=True, exist_ok=True)
    out = open(wd / "run" / "train_out.txt", "a", encoding="utf-8")
    out.write(f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    out.flush()
    env = dict(os.environ, PYTHONUTF8="1", PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    env.pop("PYTHONPATH", None)
    PROCS[pid] = subprocess.Popen([python, "-X", "utf8", str(TRAINER), str(wd / "config.json")], stdout=out,
                                  stderr=subprocess.STDOUT, env=env, cwd=str(wd),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out.close()
    return {"pid": PROCS[pid].pid}


def stop(pid: str) -> None:
    """Dừng sau bước hiện tại (lưu checkpoint latest để tiếp tục)."""
    d = workdir(pid) / "run"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STOP").write_text("stop", encoding="utf-8")


def _events(pid: str) -> list[dict]:
    f = _log(pid)
    if not f.exists():
        return []
    out = []
    for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def status(pid: str) -> dict:
    """{state: idle|prepared|running|stopped|done|error, step, max_steps, pct, best_val, eta_s, message, history}."""
    from .voicestudio.store import VoiceProfile
    vp = VoiceProfile.open(pid)
    prof = vp.profile()
    wd = workdir(pid)
    ev = _events(pid)
    st = {"state": "idle", "step": 0, "max_steps": 0, "pct": 0.0, "best_val": None, "eta_s": None, "message": "",
          "history": [e for e in ev if e.get("event") == "val"], "trained": prof.get("trained")}
    if (wd / "prepared.json").exists():
        st["state"] = "prepared"
        st["prepared"] = json.loads((wd / "prepared.json").read_text(encoding="utf-8"))
    starts = [e for e in ev if e.get("event") == "start"]
    if starts:
        st["max_steps"] = starts[-1]["max_steps"]
    trains = [e for e in ev if e.get("event") == "train"]
    if trains:
        st["step"] = trains[-1]["step"]
        recent = [t["step_s"] for t in trains[-10:]]
        st["eta_s"] = round(sum(recent) / len(recent) * max(0, st["max_steps"] - st["step"]))
    vals = [e["val"] for e in st["history"] if e.get("step", 0) > 0]
    st["best_val"] = min(vals) if vals else None
    st["pct"] = round(100 * st["step"] / st["max_steps"], 1) if st["max_steps"] else 0.0
    end = ev[-1] if ev and ev[-1].get("event") == "end" else None
    running = is_running(pid)
    tail = ""
    of = wd / "run" / "train_out.txt"
    if of.exists():
        tail = of.read_text(encoding="utf-8", errors="replace")[-3000:]
    if running:
        st["state"] = "running"
        st["message"] = "Đang nạp model…" if not trains else f"Bước {st['step']}/{st['max_steps']}"
    elif "TRAIN: LOI" in tail.split("=====")[-1]:
        st["state"] = "error"
        msg = tail.split("TRAIN: LOI")[-1].strip()[:400]
        st["message"] = "Lỗi train: " + msg + (" — card không đủ VRAM, đóng app dùng GPU khác rồi Tiếp tục"
                                                 if "OOM" in msg else "")
    elif end and end.get("user_stop"):
        st["state"] = "stopped"
        st["message"] = f"Đã dừng ở bước {st['step']}/{st['max_steps']} — bấm Tiếp tục để train tiếp"
    elif end:
        st["state"] = "done"
        st["trained"] = finalize(pid, end)
        st["message"] = "Đã train xong" + (f" (dừng sớm: {end['stopped']})" if end.get("stopped") else "")
    elif trains and pid not in PROCS:
        st["state"] = "stopped"
        st["message"] = f"Train bị ngắt ở bước {st['step']} (tắt máy / tắt app?) — bấm Tiếp tục"
    elif pid in PROCS and PROCS[pid].poll() not in (None, 0):
        st["state"] = "error"
        st["message"] = "Bộ train thoát lỗi: " + tail[-400:]
    return st


def finalize(pid: str, end: dict) -> dict:
    """Ghi giọng đã train vào hồ sơ (1 lần) + xóa WAV không mã hóa. LoRA giữ trong hồ sơ."""
    from .voicestudio.store import VoiceProfile, _atomic
    vp = VoiceProfile.open(pid)
    prof = vp.profile()
    wd = workdir(pid)
    final = wd / "run" / f"step_{int(end.get('step') or 0):05d}"     # lấy bản ở BƯỚC CUỐI (120) như Ken LoRA 120
    best = final if (final / "lora_weights.safetensors").exists() else wd / "run" / "best"
    if not (best / "lora_weights.safetensors").exists():
        raise TrainError("Train xong nhưng không có checkpoint")
    if not prof.get("trained") or prof["trained"].get("lora_dir") != str(best) \
            or prof["trained"].get("end_time") != end.get("time"):
        prep = json.loads((wd / "prepared.json").read_text(encoding="utf-8")) if (wd / "prepared.json").exists() else {}
        prof["trained"] = {"lora_dir": str(best), "best_step": end.get("best_step"), "used_step": end.get("step"), "best_val": end.get("best_val"),
                           "steps": end.get("step"), "end_time": end.get("time"), "minutes": prep.get("minutes"),
                           "engine": "voxcpm2-lora"}
        _atomic(vp.f_profile, prof)
    for d in (wd / "run").glob("step_*"):                     # bỏ checkpoint trung gian (mỗi cái vài trăm MB)
        if d != best:
            shutil.rmtree(d, ignore_errors=True)
    shutil.rmtree(wd / "data", ignore_errors=True)
    for k in ("train.jsonl", "val.jsonl"):
        (wd / k).unlink(missing_ok=True)
    return prof["trained"]


def forget_training(pid: str) -> None:
    """Bỏ giọng đã train (xóa LoRA + checkpoint + dữ liệu tạm). Bản thu gốc giữ nguyên."""
    from .voicestudio.store import VoiceProfile, _atomic
    if is_running(pid):
        raise TrainError("Đang train — bấm Dừng trước")
    vp = VoiceProfile.open(pid)
    prof = vp.profile()
    prof.pop("trained", None)
    _atomic(vp.f_profile, prof)
    shutil.rmtree(workdir(pid), ignore_errors=True)
