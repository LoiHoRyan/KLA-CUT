"""Tiến trình TTS chạy trong MÔI TRƯỜNG PYTHON RIÊNG (~/.klacut/envs/vieneu) — không import klacut.

Tách riêng để gói `vieneu` (kéo theo onnxruntime bản CPU) không đè onnxruntime-gpu của KLACUT.

    python tts_worker.py info                         -> JSON: phiên bản, giọng có sẵn
    python tts_worker.py plan  [--precision fp32]     -> JSON: danh sách file mô hình + dung lượng (cần mạng)
    python tts_worker.py fetch [--precision fp32] [--max-mb 1500]   -> tải mô hình (cần mạng), kiểm dung lượng trước
    python tts_worker.py synth request.json           -> tạo giọng, CHẠY OFFLINE (HF_HUB_OFFLINE=1)

synth in ra từng dòng JSON trên stdout: {"event": "ready"|"done"|"error"|"progress", ...}
"""
from __future__ import annotations

import json
import os
import sys
import time

V3_REPO = "pnnbao-ump/VieNeu-TTS-v3-Turbo"
CODEC_REPO = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"
GRAPH_FILES = ["vieneu_prefill.onnx", "vieneu_decode_step.onnx", "vieneu_acoustic_cached.onnx",
               "vieneu_backbone_shared.data", "vieneu_v3_heads.npz", "config.json", "tokenizer.json"]
CODEC_FILES = ["moss_audio_tokenizer_decode_full.onnx", "moss_audio_tokenizer_decode_shared.data",
               "moss_audio_tokenizer_decode_step.onnx", "codec_browser_onnx_meta.json",
               "moss_audio_tokenizer_encode.onnx", "moss_audio_tokenizer_encode.data"]
ROOT_FILES = ["config.json", "voices_v3_turbo.json", "speaker_encoder.onnx", "denoiser.onnx"]


def emit(**kw):
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def peak_rss_mb() -> float | None:
    """RAM đỉnh của chính tiến trình worker (Windows: PeakWorkingSetSize; Linux: ru_maxrss)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            c = PMC()
            c.cb = ctypes.sizeof(PMC)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE          # x64: handle 64-bit, không để ctypes cắt 32-bit
            fn = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.WinDLL("psapi").GetProcessMemoryInfo
            fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            fn.restype = wintypes.BOOL
            if fn(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return round(c.PeakWorkingSetSize / 1e6, 1)
            return None
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e3, 1)
    except Exception:
        return None


def sha256_file(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def subfolder(precision: str) -> str:
    return {"int8": "onnx_int8", "fp32": "onnx_update"}.get(precision, "onnx_update")


def needed(precision: str):
    sf = subfolder(precision)
    return ([(V3_REPO, f"{sf}/{f}") for f in GRAPH_FILES] + [(CODEC_REPO, f) for f in CODEC_FILES]
            + [(V3_REPO, f) for f in ROOT_FILES])


def plan(precision: str) -> dict:
    from huggingface_hub import HfApi
    api = HfApi()
    sizes, missing, total = {}, [], 0
    by_repo: dict = {}
    for repo, path in needed(precision):
        by_repo.setdefault(repo, []).append(path)
    for repo, paths in by_repo.items():
        info = api.model_info(repo, files_metadata=True)
        meta = {s.rfilename: s for s in (info.siblings or [])}
        for p in paths:
            s = meta.get(p)
            if s is None:
                missing.append(f"{repo}/{p}")
                continue
            size = int(s.size or 0)
            sizes[f"{repo}/{p}"] = {"size": size, "sha256": getattr(getattr(s, "lfs", None), "sha256", None)}
            total += size
        sizes[f"{repo}#license"] = {"license": getattr(info.card_data, "license", None), "revision": info.sha}
    return {"precision": precision, "total_mb": round(total / 1e6, 1), "files": sizes, "missing": missing}


def fetch(precision: str, max_mb: float) -> dict:
    from huggingface_hub import hf_hub_download
    p = plan(precision)
    if p["total_mb"] > max_mb:
        raise SystemExit(f"Tổng dung lượng mô hình {p['total_mb']} MB > giới hạn {max_mb} MB — dừng, không tải.")
    done = []
    for repo, path in needed(precision):
        if f"{repo}/{path}" not in p["files"]:
            continue
        sub, name = (path.rsplit("/", 1) if "/" in path else (None, path))
        local = hf_hub_download(repo, name, subfolder=sub)
        exp = p["files"][f"{repo}/{path}"].get("sha256")
        got = sha256_file(local)
        if exp and got != exp:                         # file tải về khác SHA-256 Hugging Face công bố -> dừng
            raise SystemExit(f"SHA-256 sai: {repo}/{path} (tải về {got[:12]}…, công bố {exp[:12]}…)")
        done.append({"file": f"{repo}/{path}", "local": local, "size": os.path.getsize(local), "sha256": got,
                     "sha256_verified": bool(exp)})
        emit(event="progress", file=f"{repo}/{path}", n=len(done))
    p["downloaded"] = done
    # nạp thử + đọc 1 câu khi CÒN mạng: để thư viện tự lấy nốt file phụ (nếu có) trước khi chạy offline
    tts, load_s = load_engine(precision, 0)
    tts.infer("Xin chào.", voice=None)
    try:
        tts.close()
    except Exception:
        pass
    p["warm_load_seconds"] = round(load_s, 2)
    return p


def load_engine(precision: str, threads: int):
    from vieneu import Vieneu
    t = time.time()
    tts = Vieneu(mode="v3turbo", backend="onnx", precision=precision, threads=threads)
    return tts, time.time() - t


def info() -> dict:
    import importlib.metadata as md
    out = {"python": sys.version.split()[0], "packages": {}}
    for pkg in ("vieneu", "onnxruntime", "sea-g2p", "numpy", "huggingface_hub", "soundfile"):
        try:
            out["packages"][pkg] = md.version(pkg)
        except Exception:
            out["packages"][pkg] = None
    try:                                         # danh sách giọng có sẵn nằm trong gói (không cần mạng)
        import vieneu
        from pathlib import Path
        f = Path(vieneu.__file__).parent / "assets" / "voices_v3_turbo.json"
        d = json.loads(f.read_text(encoding="utf-8"))
        out["voices"] = [{"id": n, "gender": v.get("gender", ""), "description": v.get("description", ""),
                          "featured": v.get("featured")} for n, v in d.get("presets", {}).items()]
        out["default_voice"] = d.get("default_voice")
    except Exception as e:
        out["voices_error"] = str(e)
    return out


def synth(req_path: str) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"          # tuyệt đối không gọi mạng khi tạo giọng
    req = json.loads(open(req_path, encoding="utf-8").read())
    try:
        tts, load_s = load_engine(req.get("precision", "fp32"), int(req.get("threads", 0)))
    except Exception as e:
        emit(event="error", fatal=True, msg=f"Không mở được VieNeu-TTS (chưa tải mô hình?): {type(e).__name__}: {e}")
        return 3
    emit(event="ready", load_seconds=round(load_s, 2), backend=getattr(tts, "backend", "?"))
    items = req["items"]
    ok = 0
    for i, it in enumerate(items):
        t = time.time()
        try:
            kw = {"temperature": float(req.get("temperature", 0.8))}
            if it.get("ref_audio"):
                audio = tts.infer(it["text"], ref_audio=it["ref_audio"], denoise=True, **kw)
            else:
                audio = tts.infer(it["text"], voice=it.get("voice") or None, **kw)
            os.makedirs(os.path.dirname(it["out"]), exist_ok=True)
            tmp = it["out"] + ".part.wav"
            tts.save(audio, tmp)
            os.replace(tmp, it["out"])
            sr = int(getattr(tts, "sample_rate", 48000))
            dur = len(audio) / sr
            el = time.time() - t
            ok += 1
            emit(event="done", id=it["id"], path=it["out"], duration=round(dur, 3), sr=sr, seconds=round(el, 2),
                 rtf=round(el / dur, 3) if dur else None, i=i + 1, n=len(items))
        except Exception as e:
            emit(event="error", id=it["id"], msg=f"{type(e).__name__}: {e}", i=i + 1, n=len(items))
    try:
        tts.close()
    except Exception:
        pass
    emit(event="summary", ok=ok, n=len(items), peak_rss_mb=peak_rss_mb())
    return 0 if ok == len(items) else 4


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    prec = argv[argv.index("--precision") + 1] if "--precision" in argv else "fp32"
    if cmd == "info":
        emit(event="info", **info())
        return 0
    if cmd == "plan":
        emit(event="plan", **plan(prec))
        return 0
    if cmd == "fetch":
        mx = float(argv[argv.index("--max-mb") + 1]) if "--max-mb" in argv else 1500.0
        emit(event="fetched", **fetch(prec, mx))
        return 0
    if cmd == "synth":
        return synth(argv[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
