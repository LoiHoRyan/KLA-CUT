"""Nhan dien giong noi bang faster-whisper (chay GPU NVIDIA neu co)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from .util import find_binary, load_config, run

_MODELS: dict = {}


_DLL_DONE = False


def _add_nvidia_dll_dirs() -> None:
    """Windows: thư viện CUDA cài bằng pip (nvidia-cublas-cu12, nvidia-cudnn-cu12) nằm trong
    site-packages/nvidia/*/bin nhưng Windows không tự tìm thấy -> thêm vào đường dẫn DLL."""
    global _DLL_DONE
    if _DLL_DONE or os.name != "nt":
        return
    _DLL_DONE = True
    from .setup_components import activate_cuda
    activate_cuda()                                     # thư viện CUDA do trình 'Thiết lập thành phần' tải
    roots = {p for p in sys.path if p and p.lower().endswith("site-packages")}
    roots.add(str(Path(sys.prefix) / "Lib" / "site-packages"))
    for r in roots:
        nv = Path(r) / "nvidia"
        if not nv.is_dir():
            continue
        for b in nv.glob("*/bin"):
            try:
                os.add_dll_directory(str(b))
            except Exception:
                pass
            os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


def _cuda_dlls_ok() -> bool:
    if os.name != "nt":
        return True
    import ctypes
    for dll in ("cublas64_12.dll", "cudnn_ops64_9.dll"):
        try:
            ctypes.WinDLL(dll)
        except OSError:
            return False
    return True


def cuda_available() -> bool:
    """Chỉ trả True khi có GPU NVIDIA VÀ nạp được thư viện cuBLAS/cuDNN (nếu thiếu thì chạy CPU)."""
    _add_nvidia_dll_dirs()
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False
    return _cuda_dlls_ok()


def _model(name: str, force_cpu: bool = False):
    from .license import require                # bản cài hết dùng thử: khóa AI (Whisper)
    require("ai")
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("Chưa cài faster-whisper. Chạy: pip install faster-whisper  "
                           "(GPU NVIDIA: them  pip install nvidia-cublas-cu12 nvidia-cudnn-cu12)") from e
    cuda = False if force_cpu else cuda_available()
    key = (name, cuda)
    if key not in _MODELS:
        # 8 GB VRAM (RTX 4060): large-v3-turbo float16 chiem ~3 GB, du dung.
        kw = {"device": "cuda" if cuda else "cpu", "compute_type": "float16" if cuda else "int8"}
        try:                                   # model đã có trong máy: không hỏi mạng (không gọi huggingface.co)
            _MODELS[key] = WhisperModel(name, local_files_only=True, **kw)
        except Exception as e:                 # chưa có bản trong máy -> cách cũ (giữ nguyên hành vi trước đây)
            print(f"[transcribe] chưa có Whisper '{name}' trong máy ({type(e).__name__}); dùng cách nạp cũ",
                  file=sys.stderr)
            _MODELS[key] = WhisperModel(name, **kw)
    return _MODELS[key]


def transcribe_range(path: str, start: float, end: float, language: str | None = None,
                     model: str | None = None) -> list[dict]:
    """Tra ve cac tu {w, s, e} theo thoi gian cua file nguon."""
    cfg = load_config()
    language = language or cfg.get("whisper_language") or None
    if language == "auto":
        language = None
    model = model or cfg.get("whisper_model", "large-v3-turbo")
    # cache: dựng lại nhiều lần (đổi bảng prompt) không phải nghe lại
    import hashlib
    import json as _json
    from .util import home_dir
    try:
        st = Path(path).stat()
        key = hashlib.sha1(f"{Path(path).resolve()}|{st.st_size}|{int(st.st_mtime)}|{start:.2f}|{end:.2f}|"
                           f"{model}|{language}".encode("utf-8")).hexdigest()[:20]
        cache = home_dir() / "cache" / "asr" / f"{key}.json"
        if cache.exists():
            return _json.loads(cache.read_text(encoding="utf-8"))
    except Exception:
        cache = None
    words = _transcribe_uncached(path, start, end, language, model)
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(_json.dumps(words, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return words


def _transcribe_uncached(path: str, start: float, end: float, language, model) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="ca_asr_") as tmp:
        wav = str(Path(tmp) / "seg.wav")
        run([find_binary("ffmpeg"), "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
             "-i", path, "-vn", "-ac", "1", "-ar", "16000", wav])
        def run_once(force_cpu: bool) -> list[dict]:
            segments, _info = _model(model, force_cpu).transcribe(wav, language=language, word_timestamps=True,
                                                                  vad_filter=True, beam_size=5)
            out = []
            for seg in segments:          # lỗi CUDA thường chỉ lộ ra ở đây (lúc giải mã thật)
                for w in (seg.words or []):
                    txt = w.word.strip()
                    if txt:
                        out.append({"w": txt, "s": start + float(w.start), "e": start + float(w.end)})
            return out

        try:
            words = run_once(False)
        except Exception as e:
            msg = str(e).lower()
            if not any(k in msg for k in ("cublas", "cudnn", "cuda", "dll")):
                raise
            words = run_once(True)        # thiếu/lỗi thư viện GPU -> tự chạy bằng CPU
    return words
