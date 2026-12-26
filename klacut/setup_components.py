"""THIẾT LẬP THÀNH PHẦN — bản cài KLACUT (Setup.exe) KHÔNG kèm model / thành phần nặng. Trên mỗi máy, trình thiết lập
dò máy (GPU NVIDIA, VRAM, ổ trống, Python, Ollama…) rồi cho người dùng CHỌN cài từng thành phần, tải từ nguồn chính
thức (PyPI, Hugging Face, GitHub, python.org, ollama.com), kiểm SHA-256 khi nguồn có công bố, tải dở thì tải tiếp.

Không bao giờ tải / đóng gói: giọng cá nhân (LoRA, Voice V2/V3/V4), API key, dữ liệu dự án.
Mọi thứ nằm trong ~/.klacut (models, envs, cuda) hoặc bộ đệm Hugging Face mặc định — không đụng thư mục cài đặt."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import __version__
from .util import home_dir, load_config, save_config

UA = {"User-Agent": f"KLACUT-Setup/{__version__}"}
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATE_LABEL = {"ok": "Đã có", "missing": "Chưa cài", "partial": "Cài dở", "unsupported": "Máy không đủ",
               "needs": "Cần thành phần khác trước", "builtin": "Có sẵn trong bản cài"}

# Thư viện CUDA 12 + cuDNN 9 (đúng các bản đang chạy ổn trên máy phát triển: Whisper GPU + onnxruntime-gpu 1.23)
CUDA_WHEELS = [("nvidia-cublas-cu12", "12.9.2.10"), ("nvidia-cuda-runtime-cu12", "12.9.79"),
               ("nvidia-cudnn-cu12", "9.27.0.42"), ("nvidia-cufft-cu12", "11.4.1.4"),
               ("nvidia-curand-cu12", "10.3.10.19"), ("nvidia-nvjitlink-cu12", "12.9.86"),
               ("nvidia-cuda-nvrtc-cu12", "12.9.86")]
PYTHON_URL = "https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe"
OLLAMA_URL = "https://ollama.com/download/OllamaSetup.exe"


class Cancelled(Exception):
    pass


# ============================================================================ dò máy
def machine() -> dict:
    from .remake.sysinfo import disk_free_gb, gpu_info
    g = None
    try:
        g = gpu_info()
    except Exception as e:                                   # nvidia-smi lỗi -> coi như không có GPU NVIDIA
        print(f"[setup] không đọc được GPU: {e}", file=sys.stderr)
    home = home_dir()
    home.mkdir(parents=True, exist_ok=True)
    return {"gpu": g, "nvidia": bool(g), "vram_gb": round((g or {}).get("total_mb", 0) / 1024, 1),
            "disk_free_gb": round(disk_free_gb(home), 1), "home": str(home), "python": find_python(),
            "ollama": find_ollama(), "windows": os.name == "nt", "frozen": bool(getattr(sys, "frozen", False))}


def find_python() -> str | None:
    """Python 3.10 64-bit của máy (cần cho môi trường riêng VieNeu / AI MC)."""
    cands = []
    if os.name == "nt":
        py = shutil.which("py")
        if py:
            cands.append([py, "-3.10"])
        la = os.environ.get("LOCALAPPDATA")
        if la:
            cands.append([str(Path(la) / "Programs" / "Python" / "Python310" / "python.exe")])
    for n in ("python3.10", "python"):
        p = shutil.which(n)
        if p:
            cands.append([p])
    for c in cands:
        if len(c) == 1 and not Path(c[0]).exists():
            continue
        try:
            r = subprocess.run(c + ["-c", "import sys,struct;print(sys.version_info[:2]==(3,10) and "
                                          "struct.calcsize('P')==8, sys.executable)"],
                               capture_output=True, text=True, timeout=20, creationflags=NOWIN)
        except (OSError, subprocess.TimeoutExpired):
            continue
        out = (r.stdout or "").strip().split(" ", 1)
        if r.returncode == 0 and out and out[0] == "True":
            return out[1].strip()
    return None


def find_ollama() -> str | None:
    p = shutil.which("ollama")
    if p:
        return p
    la = os.environ.get("LOCALAPPDATA")
    if la and (Path(la) / "Programs" / "Ollama" / "ollama.exe").exists():
        return str(Path(la) / "Programs" / "Ollama" / "ollama.exe")
    return None


# ============================================================================ tải file (tải tiếp, SHA-256)
def download(url: str, dest: Path, sha256: str | None = None, progress: Callable | None = None,
             cancel: Callable | None = None, log: Callable = print) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = dict(UA)
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        if have and r.status == 206:
            total += have
            mode = "ab"
            log(f"Tải tiếp {dest.name} từ {have / 1e6:.1f} MB")
        else:
            have, mode = 0, "wb"
        done = have
        t0 = time.time()
        with open(part, mode) as f:
            while True:
                if cancel and cancel():
                    raise Cancelled()
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if sha256:
        h = hashlib.sha256()
        with open(part, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest().lower() != sha256.lower():
            part.unlink(missing_ok=True)
            raise RuntimeError(f"{dest.name}: SHA-256 không khớp nguồn — đã xóa file tải, thử lại")
    part.replace(dest)
    log(f"Đã tải {dest.name} ({dest.stat().st_size / 1e6:.1f} MB, {time.time() - t0:.0f} s)")
    return dest


def _run_stream(cmd: list, log: Callable, cancel: Callable | None = None, env: dict | None = None) -> int:
    log("$ " + " ".join(str(c) for c in cmd[:6]) + (" …" if len(cmd) > 6 else ""))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", env=env, creationflags=NOWIN)
    for line in p.stdout:
        line = line.rstrip()
        if line:
            log(line[-300:])
        if cancel and cancel():
            p.terminate()
            raise Cancelled()
    return p.wait()


# ============================================================================ thành phần
@dataclass
class Component:
    id: str
    name: str
    purpose: str
    size_mb: float
    needs: list = field(default_factory=list)          # 'nvidia', 'python', 'ollama', 'internet'
    min_vram_gb: float = 0.0
    note: str = ""
    detect: Callable = None
    install: Callable = None
    heavy: bool = False

    def check(self, m: dict) -> dict:
        try:
            st = self.detect(m)
        except Exception as e:                                       # dò lỗi -> báo rõ, không làm vỡ trình thiết lập
            st = {"state": "missing", "detail": f"không dò được: {e}"}
        if st["state"] != "ok":
            if "nvidia" in self.needs and not m.get("nvidia"):
                st = {"state": "unsupported", "detail": "Cần card NVIDIA (máy này không có / chưa cài driver)"}
            elif self.min_vram_gb and m.get("vram_gb", 0) < self.min_vram_gb:
                st = {"state": "unsupported", "detail": f"Cần GPU từ {self.min_vram_gb:g} GB VRAM "
                                                        f"(máy này {m.get('vram_gb', 0):g} GB)"}
            elif "python" in self.needs and not m.get("python"):
                st = {"state": "needs", "detail": "Cần cài 'Python 3.10' trước (có trong danh sách)"}
        return {"id": self.id, "name": self.name, "purpose": self.purpose, "size_mb": self.size_mb,
                "heavy": self.heavy, "note": self.note, **st, "label": STATE_LABEL.get(st["state"], st["state"])}


# ---------------------------------------------------------------- FFmpeg (có sẵn trong bản cài)
def _ffmpeg_detect(m):
    from .util import find_binary
    try:
        return {"state": "builtin" if m.get("frozen") else "ok", "detail": find_binary("ffmpeg")}
    except RuntimeError as e:
        return {"state": "missing", "detail": str(e)}


# ---------------------------------------------------------------- CUDA 12 + cuDNN 9
def cuda_dir() -> Path:
    return home_dir() / "cuda" / "bin"


def activate_cuda() -> bool:
    """Thêm thư viện CUDA do trình thiết lập tải (~/.klacut/cuda/bin) vào đường dẫn DLL (gọi khi khởi động)."""
    d = cuda_dir()
    if os.name != "nt" or not d.is_dir():
        return False
    try:
        os.add_dll_directory(str(d))
    except (OSError, AttributeError) as e:
        print(f"[setup] không thêm được {d}: {e}", file=sys.stderr)
    if str(d) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    return True


def _cuda_detect(m):
    from .transcribe import _add_nvidia_dll_dirs, _cuda_dlls_ok
    activate_cuda()
    _add_nvidia_dll_dirs()
    if _cuda_dlls_ok():
        return {"state": "ok", "detail": "cuBLAS + cuDNN nạp được"}
    have = sorted(p.name for p in cuda_dir().glob("*.dll")) if cuda_dir().is_dir() else []
    return {"state": "partial" if have else "missing",
            "detail": f"{len(have)} DLL trong {cuda_dir()}" if have else "Chưa có thư viện CUDA (Whisper / ONNX chạy CPU)"}


def _pypi_wheel(name: str, version: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(f"https://pypi.org/pypi/{name}/{version}/json", headers=UA),
                                timeout=60) as r:
        info = json.loads(r.read())
    for u in info["urls"]:
        if u["filename"].endswith(".whl") and "win_amd64" in u["filename"]:
            return {"url": u["url"], "sha256": u["digests"]["sha256"], "file": u["filename"], "size": u["size"]}
    raise RuntimeError(f"PyPI không có bản Windows 64-bit của {name} {version}")


def _cuda_install(m, log, progress, cancel, opts):
    tmp = home_dir() / "downloads"
    out = cuda_dir()
    out.mkdir(parents=True, exist_ok=True)
    for i, (name, ver) in enumerate(CUDA_WHEELS, 1):
        w = _pypi_wheel(name, ver)
        log(f"[{i}/{len(CUDA_WHEELS)}] {name} {ver} ({w['size'] / 1e6:.0f} MB, SHA-256 theo PyPI)")
        f = download(w["url"], tmp / w["file"], w["sha256"], progress, cancel, log)
        n = 0
        with zipfile.ZipFile(f) as z:
            for zi in z.infolist():
                parts = zi.filename.split("/")
                if len(parts) == 4 and parts[0] == "nvidia" and parts[2] == "bin" and parts[3].lower().endswith(".dll"):
                    with z.open(zi) as src, open(out / parts[3], "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    n += 1
        log(f"    giải nén {n} DLL -> {out}")
        f.unlink(missing_ok=True)                               # bỏ file wheel đã giải nén (tiết kiệm ổ)
    activate_cuda()


# ---------------------------------------------------------------- Whisper
def whisper_choice(m) -> str:
    return "large-v3-turbo" if (m.get("nvidia") and m.get("vram_gb", 0) >= 5) else "small"


def _whisper_detect(m):
    from faster_whisper.utils import download_model
    name = load_config().get("whisper_model") or "large-v3-turbo"
    try:
        p = download_model(name, local_files_only=True)
        return {"state": "ok", "detail": f"{name} ({p})"}
    except Exception:
        return {"state": "missing", "detail": f"Chưa có model '{name}' — gợi ý cho máy này: {whisper_choice(m)}"}


def _whisper_install(m, log, progress, cancel, opts):
    from faster_whisper.utils import download_model
    name = opts.get("whisper") or whisper_choice(m)
    log(f"Tải Whisper '{name}' từ Hugging Face (Systran/faster-whisper)…")
    progress(0, 0)
    p = download_model(name)
    cfg = load_config()
    if cfg.get("whisper_model") != name:
        cfg["whisper_model"] = name
        save_config(cfg)
        log(f"Đặt Whisper mặc định = {name}")
    log(f"Xong: {p}")


# ---------------------------------------------------------------- model ONNX nhỏ
def _matte_detect(m):
    from . import matte
    f = home_dir() / "models" / matte.MODEL_NAME
    return {"state": "ok", "detail": str(f)} if f.exists() and f.stat().st_size > 1_000_000 else \
        {"state": "missing", "detail": "Tách người (chữ sau người) chưa có model RVM"}


def _matte_install(m, log, progress, cancel, opts):
    from . import matte
    download(matte.MODEL_URL, home_dir() / "models" / matte.MODEL_NAME, None, progress, cancel, log)


def _clip_detect(m):
    from .hunter import clip
    return {"state": "ok", "detail": str(clip.model_path())} if clip.installed() else \
        {"state": "missing", "detail": "Media Hunter tìm theo ảnh chưa có model CLIP"}


def _clip_install(m, log, progress, cancel, opts):
    from .hunter import clip
    class _Ev:                                             # clip.ensure_model nhận cờ kiểu threading.Event
        def is_set(self):
            return bool(cancel and cancel())
    clip.ensure_model(on_progress=lambda f, msg="": progress(f, 1.0), cancel=_Ev())
    log(f"Xong: {clip.model_path()} (SHA-256 đã kiểm)")


def _scene_detect(m):
    from .quickedit.deep import yunet_path
    from .remake.analysis import models
    y = models.verify()
    f = yunet_path()
    if y.get("ok") and f:
        return {"state": "ok", "detail": "YOLOX-S + YuNet"}
    if y.get("ok") or f:
        return {"state": "partial", "detail": "thiếu " + ("YuNet" if y.get("ok") else "YOLOX-S")}
    return {"state": "missing", "detail": "Phân tích cảnh / khuôn mặt chưa có model"}


def _scene_install(m, log, progress, cancel, opts):
    from .remake.analysis import models
    if not models.verify().get("ok"):
        log("Tải YOLOX-S (SHA-256 theo GitHub release)…")
        models.fetch(on_progress=lambda f: progress(f, 1.0))
    from .quickedit.deep import yunet_path
    if not yunet_path():
        log("Tải YuNet (Hugging Face opencv/face_detection_yunet)…")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")   # EXE không console: không vẽ thanh tqdm
        from huggingface_hub import hf_hub_download
        p = hf_hub_download("opencv/face_detection_yunet", "face_detection_yunet_2023mar.onnx")
        log(f"YuNet: {p}")
    log("Xong")


# ---------------------------------------------------------------- Python 3.10 (cho môi trường riêng)
def _python_detect(m):
    p = m.get("python")
    return {"state": "ok", "detail": p} if p else {"state": "missing", "detail": "Không thấy Python 3.10 64-bit"}


def _python_install(m, log, progress, cancel, opts):
    f = download(PYTHON_URL, home_dir() / "downloads" / Path(PYTHON_URL).name, None, progress, cancel, log)
    log("Mở bộ cài Python 3.10 (cài cho tài khoản này, không cần quyền quản trị)…")
    r = subprocess.run([str(f), "/passive", "InstallAllUsers=0", "Include_launcher=1", "PrependPath=0",
                        "Include_test=0", "Include_doc=0"])
    if r.returncode != 0:
        raise RuntimeError(f"Bộ cài Python báo lỗi (mã {r.returncode})")
    log("Đã cài Python 3.10")


# ---------------------------------------------------------------- Ollama + Qwen3-VL
def vl_choice(m) -> str:
    return "qwen3-vl:8b-instruct" if m.get("vram_gb", 0) >= 8 else "qwen3-vl:4b-instruct"


def _ollama_models(url: str) -> list:
    with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=5) as r:
        return [x["name"] for x in json.loads(r.read()).get("models", [])]


def _ollama_detect(m):
    from .quickedit.deep import settings
    st = settings()
    if not m.get("ollama"):
        return {"state": "missing", "detail": "Chưa cài Ollama"}
    try:
        names = _ollama_models(st["ollama_url"])
    except (urllib.error.URLError, OSError, ValueError):
        return {"state": "partial", "detail": "Đã cài Ollama nhưng chưa chạy (mở Ollama rồi kiểm tra lại)"}
    want = st["vl_model"]
    if any(n == want or n.split(":")[0] == want.split(":")[0] for n in names):
        return {"state": "ok", "detail": f"Ollama + {want}"}
    return {"state": "partial", "detail": f"Có Ollama, chưa có model {want}"}


def _ollama_install(m, log, progress, cancel, opts):
    from .quickedit.deep import settings
    if not m.get("ollama"):
        f = download(OLLAMA_URL, home_dir() / "downloads" / "OllamaSetup.exe", None, progress, cancel, log)
        log("Mở bộ cài Ollama (làm theo cửa sổ cài đặt)…")
        subprocess.run([str(f)])
        for _ in range(60):
            if find_ollama():
                break
            time.sleep(2)
    url = settings()["ollama_url"]
    for _ in range(30):                                          # chờ Ollama chạy nền
        try:
            _ollama_models(url)
            break
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(2)
    model = opts.get("vl_model") or vl_choice(m)
    log(f"Tải model {model} qua Ollama…")
    req = urllib.request.Request(url + "/api/pull", data=json.dumps({"model": model, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json", **UA})
    with urllib.request.urlopen(req, timeout=3600) as r:
        for line in r:
            if cancel and cancel():
                raise Cancelled()
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise RuntimeError(f"Ollama: {ev['error']}")
            if ev.get("total"):
                progress(ev.get("completed") or 0, ev["total"])
            elif ev.get("status"):
                log(ev["status"])
    cfg = load_config()
    qe = dict(cfg.get("quick_edit") or {})
    if qe.get("vl_model") != model:
        qe["vl_model"] = model
        cfg["quick_edit"] = qe
        save_config(cfg)
        log(f"Đặt model AI xem hình = {model}")


# ---------------------------------------------------------------- môi trường riêng (Python 3.10 của máy)
def _pkg_root() -> Path:
    return Path(__file__).resolve().parents[1]



_WIZ_HINT = "tích ô Cài rồi bấm 'Cài các mục đã chọn'"


def _wizard_reason(reason: str) -> str:
    """Thông báo cũ chỉ tới file .bat (chỉ có ở máy phát triển) -> trong trình thiết lập: chỉ cách cài ngay tại đây."""
    head = reason.split("—")[0].strip() if "—" in reason else reason
    return f"{head} — {_WIZ_HINT}" if ".bat" in reason else reason


def _vieneu_detect(m):
    from .remake.dubbing import tts_env
    st = tts_env.status()
    return {"state": "ok" if st.get("ready") else ("partial" if Path(st["python"]).exists() else "missing"),
            "detail": "VieNeu-TTS sẵn sàng" if st.get("ready") else _wizard_reason(st.get("reason", ""))}


def _vieneu_install(m, log, progress, cancel, opts):
    py = m.get("python") or find_python()
    if not py:
        raise RuntimeError("Cần Python 3.10 — cài mục 'Python 3.10' trước")
    progress(0, 0)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "from klacut.remake.dubbing.setup_vieneu import main; sys.exit(main(sys.argv[2:]))")
    env = dict(os.environ, PYTHONUTF8="1", KLACUT_HOME=str(home_dir()))
    env.pop("PYTHONPATH", None)
    rc = _run_stream([py, "-X", "utf8", "-c", code, str(_pkg_root())], log, cancel, env)
    if rc != 0:
        raise RuntimeError(f"Cài VieNeu lỗi (mã {rc}) — xem nhật ký")


def _aimc_detect(m):
    from .aimc import env as aenv
    st = aenv.status()
    return {"state": "ok" if st.get("ready") else ("partial" if Path(st["python"]).exists() else "missing"),
            "detail": "AI MC sẵn sàng" if st.get("ready") else _wizard_reason(st.get("reason", ""))}


def _aimc_install(m, log, progress, cancel, opts):
    py = m.get("python") or find_python()
    if not py:
        raise RuntimeError("Cần Python 3.10 — cài mục 'Python 3.10' trước")
    script = _pkg_root() / "tools" / "aimc" / "setup_aimc.py"
    if not script.exists():
        raise RuntimeError(f"Bản cài thiếu {script}")
    progress(0, 0)
    env = dict(os.environ, PYTHONUTF8="1", KLACUT_HOME=str(home_dir()))
    env.pop("PYTHONPATH", None)
    rc = _run_stream([py, "-X", "utf8", str(script), "install", "--approved"], log, cancel, env)
    if rc != 0:
        raise RuntimeError(f"Cài AI MC lỗi (mã {rc}) — xem nhật ký")


# ---------------------------------------------------------------- VoxCPM2 (Giọng của tôi: tạo nhanh + train)
VOXCPM_REPO = "openbmb/VoxCPM2"           # Apache-2.0 (dùng thương mại được)
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"


def voxcpm_dir() -> Path:
    return home_dir() / "components" / "voxcpm2"


def _voxcpm_detect(m):
    from . import myvoice as MV
    rt = MV.runtime()
    if rt.get("dir"):
        return {"state": "ok", "detail": f"VoxCPM2 ở {rt['dir']}"}
    d = voxcpm_dir()
    return {"state": "partial" if d.exists() else "missing", "detail": "Chưa có bộ VoxCPM2"}


def _voxcpm_install(m, log, progress, cancel, opts):
    """venv riêng (Python 3.10) -> PyTorch CUDA 12.8 + thư viện (khóa phiên bản + SHA-256) -> voxcpm 2.0.3 ->
    model openbmb/VoxCPM2 từ Hugging Face (~5 GB, tải dở thì tải tiếp)."""
    py = m.get("python") or find_python()
    if not py:
        raise RuntimeError("Cần Python 3.10 — cài mục 'Python 3.10' trước")
    from .remake.sysinfo import disk_free_gb
    if disk_free_gb(home_dir()) < 15:
        raise RuntimeError("Cần ổ trống ≥ 15 GB để cài VoxCPM2 (train cần ≥ 25 GB)")
    d = voxcpm_dir()
    d.mkdir(parents=True, exist_ok=True)
    vpy = d / ".venv" / "Scripts" / "python.exe"
    env = dict(os.environ, PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)
    progress(0, 0)
    if not vpy.exists():
        log("Tạo môi trường Python riêng…")
        if _run_stream([py, "-m", "venv", str(d / ".venv")], log, cancel, env):
            raise RuntimeError("Không tạo được môi trường Python")
    locks = _pkg_root() / "tools" / "voxcpm2"
    pip = [str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "--require-hashes"]
    log("Cài PyTorch CUDA + thư viện (~4 GB)…")
    if _run_stream(pip + ["--extra-index-url", TORCH_INDEX, "-r", str(locks / "requirements.lock")], log, cancel, env):
        raise RuntimeError("Cài thư viện lỗi — xem nhật ký")
    if _run_stream(pip + ["--no-deps", "-r", str(locks / "voxcpm.lock")], log, cancel, env):
        raise RuntimeError("Cài voxcpm lỗi — xem nhật ký")
    log("Tải model VoxCPM2 từ Hugging Face (~5 GB)…")
    code = ("import sys; from huggingface_hub import snapshot_download; "
            "snapshot_download(sys.argv[1], local_dir=sys.argv[2], allow_patterns=['*.json', '*.safetensors', "
            "'*.pth', '*.py', '*.md'])")
    if _run_stream([str(vpy), "-c", code, VOXCPM_REPO, str(d / "model" / "VoxCPM2")], log, cancel, env):
        raise RuntimeError("Tải model lỗi — bấm cài lại để tải tiếp")
    probe = "import torch, voxcpm; assert torch.cuda.is_available(), 'CUDA không chạy'; print('VoxCPM2 OK', torch.__version__)"
    if _run_stream([str(vpy), "-c", probe], log, cancel, env):
        raise RuntimeError("Kiểm tra sau cài thất bại (driver NVIDIA quá cũ? cần driver hỗ trợ CUDA 12.8)")


def components() -> list[Component]:
    return [
        Component("ffmpeg", "FFmpeg", "Đọc / dựng / xuất video (bắt buộc)", 0, detect=_ffmpeg_detect),
        Component("cuda", "Thư viện CUDA 12 + cuDNN 9", "Chạy Whisper, tách nền, phân tích cảnh bằng card NVIDIA "
                  "(không cài thì chạy CPU, chậm hơn)", 1300, needs=["nvidia", "internet"], detect=_cuda_detect,
                  install=_cuda_install, note="Nguồn: PyPI (nvidia-*-cu12), kiểm SHA-256"),
        Component("whisper", "Whisper (nhận giọng nói)", "Phụ đề từ giọng nói, Dựng nhanh, chia câu", 1600,
                  needs=["internet"], detect=_whisper_detect, install=_whisper_install,
                  note="Máy có NVIDIA ≥ 5 GB: large-v3-turbo (~1,6 GB); máy khác: small (~0,5 GB)"),
        Component("matte", "Tách người (RVM)", "Chữ / hiệu ứng nằm sau người", 15, needs=["internet"],
                  detect=_matte_detect, install=_matte_install, note="Nguồn: GitHub PeterL1n/RobustVideoMatting"),
        Component("scene", "Phân tích cảnh (YOLOX-S + YuNet)", "AI Remake, Dựng nhanh: vật thể, khuôn mặt", 40,
                  needs=["internet"], detect=_scene_detect, install=_scene_install,
                  note="YOLOX-S kiểm SHA-256 · YuNet từ Hugging Face"),
        Component("clip", "CLIP (tìm tư liệu theo ảnh)", "Media Hunter: xếp hạng ảnh / video khớp sản phẩm", 345,
                  needs=["internet"], detect=_clip_detect, install=_clip_install, note="Kiểm SHA-256 Hugging Face"),
        Component("python", "Python 3.10 (64-bit)", "Cần cho VieNeu và AI MC (chạy trong môi trường riêng)", 30,
                  needs=["internet"], detect=_python_detect, install=_python_install, note="Nguồn: python.org"),
        Component("ollama", "Ollama + Qwen3-VL", "AI xem hình cho Dựng nhanh chuyên sâu", 6500,
                  needs=["internet"], min_vram_gb=4, detect=_ollama_detect, install=_ollama_install, heavy=True,
                  note="Bộ cài ollama.com + model qwen3-vl (8b nếu VRAM ≥ 8 GB, 4b nếu nhỏ hơn)"),
        Component("vieneu", "Giọng đọc VieNeu (offline)", "Giọng đọc AI tiếng Việt chạy trên máy (giọng chung, "
                  "không phải giọng cá nhân)", 1500, needs=["python", "internet"], detect=_vieneu_detect,
                  install=_vieneu_install, heavy=True, note="Môi trường riêng ~/.klacut/envs/vieneu"),
        Component("aimc", "AI MC (Ditto – khẩu hình)", "Ảnh + giọng → video người nói", 6000,
                  needs=["nvidia", "python", "internet"], min_vram_gb=8, detect=_aimc_detect, install=_aimc_install,
                  heavy=True, note="PyTorch CUDA + model Ditto (~2,3 GB), cần ổ trống ≥ 12 GB"),
        Component("voxcpm2", "Bộ tạo & train giọng VoxCPM2", "Giọng của tôi: Tạo giọng nhanh (GPU ≥ 8 GB) và Train "
                  "giọng nâng cao (GPU ≥ 12 GB, RAM ≥ 32 GB)", 9000, needs=["nvidia", "python", "internet"],
                  min_vram_gb=8, detect=_voxcpm_detect, install=_voxcpm_install, heavy=True,
                  note="PyTorch CUDA 12.8 (PyPI/pytorch.org, khóa SHA-256) + model openbmb/VoxCPM2 (Apache-2.0, ~5 GB)"),
    ]


def by_id(cid: str) -> Component:
    return next(c for c in components() if c.id == cid)


def report(m: dict | None = None) -> dict:
    m = m or machine()
    return {"machine": m, "items": [c.check(m) for c in components()]}


# ============================================================================ trạng thái trình thiết lập
def state_file() -> Path:
    return home_dir() / "setup_state.json"


def load_state() -> dict:
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(**kw) -> None:
    d = load_state()
    d.update(kw)
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def should_prompt() -> bool:
    """Hiện trình thiết lập khi mở KLACUT: lần đầu, hoặc người dùng chưa bấm 'Không hỏi lại'."""
    return not load_state().get("dont_ask")


def run_install(cid: str, log: Callable = print, progress: Callable | None = None, cancel: Callable | None = None,
                opts: dict | None = None, dry_run: bool = False) -> dict:
    """Cài 1 thành phần; ghi nhật ký vào ~/.klacut/logs/setup_<id>.log. dry_run: chỉ dò, không tải gì."""
    c = by_id(cid)
    m = machine()
    lf = home_dir() / "logs" / f"setup_{cid}.log"
    lf.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lf, "a", encoding="utf-8")

    def L(msg):
        line = time.strftime("[%H:%M:%S] ") + str(msg)
        fh.write(line + "\n")
        fh.flush()
        log(line)
    try:
        before = c.check(m)
        L(f"== {c.name}: {before['label']} — {before.get('detail', '')}")
        if dry_run or c.install is None or before["state"] in ("ok", "builtin"):
            return {"id": cid, "ok": before["state"] in ("ok", "builtin"), "dry_run": dry_run, "before": before}
        if before["state"] in ("unsupported", "needs"):
            raise RuntimeError(before.get("detail") or before["label"])
        need = c.size_mb / 1024 * 1.5
        if m.get("disk_free_gb", 99) < need:
            raise RuntimeError(f"Ổ còn {m['disk_free_gb']} GB, cần khoảng {need:.1f} GB")
        c.install(m, L, progress or (lambda a, b: None), cancel, opts or {})
        after = c.check(machine())
        L(f"== Kết quả: {after['label']} — {after.get('detail', '')}")
        done = dict(load_state().get("installed") or {})
        if after["state"] == "ok":
            done[cid] = time.strftime("%Y-%m-%dT%H:%M:%S")
            save_state(installed=done)
        return {"id": cid, "ok": after["state"] == "ok", "before": before, "after": after, "log": str(lf)}
    except Cancelled:
        L("Đã hủy (file tải dở được giữ để lần sau tải tiếp)")
        return {"id": cid, "ok": False, "cancelled": True, "log": str(lf)}
    except Exception as e:
        L(f"LỖI: {e}")
        return {"id": cid, "ok": False, "error": str(e), "log": str(lf)}
    finally:
        fh.close()


if __name__ == "__main__":                          # python -m klacut.setup_components [--json]
    r = report()
    if "--json" in sys.argv:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        mm = r["machine"]
        print(f"GPU: {(mm['gpu'] or {}).get('name', 'không có NVIDIA')} · VRAM {mm['vram_gb']} GB · "
              f"ổ trống {mm['disk_free_gb']} GB · Python 3.10: {mm['python'] or 'không'} · Ollama: {mm['ollama'] or 'không'}")
        for it in r["items"]:
            print(f"- {it['name']:38s} {it['label']:22s} {it.get('detail', '')}")
