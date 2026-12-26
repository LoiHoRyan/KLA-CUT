"""Tien ich chung: duong dan, cau hinh, khoa file, chay ffmpeg."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
BELOW_NORMAL_PRIORITY = 0x00004000 if os.name == "nt" else 0
BG_THREAD_PREFIXES = ("klacut-pv", "klacut-bg")       # luồng nền: dựng xem trước, ảnh thu nhỏ, dạng sóng


def proc_flags() -> int:
    """Cờ tạo tiến trình FFmpeg. Gọi từ LUỒNG NỀN (xem trước, ảnh thu nhỏ, dạng sóng) -> ưu tiên thấp hơn bình
    thường để giao diện + phát video không bị giật. Xuất video / lệnh người dùng chạy giữ ưu tiên bình thường."""
    import threading
    name = threading.current_thread().name or ""
    return CREATE_NO_WINDOW | (BELOW_NORMAL_PRIORITY if name.startswith(BG_THREAD_PREFIXES) else 0)


def home_dir() -> Path:
    env = os.environ.get("KLACUT_HOME")
    d = Path(env) if env else Path.home() / ".klacut"
    if not env and not d.exists():
        old = Path.home() / ".clipagent"          # tên cũ: chuyển cấu hình (API key, model...) sang
        if old.is_dir():
            import shutil
            with contextlib.suppress(Exception):
                shutil.copytree(old, d, ignore=shutil.ignore_patterns("sfx_cache", "models"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_binary(name: str) -> str:
    """Tim ffmpeg/ffprobe: bien moi truong -> ~/.klacut/bin -> PATH."""
    env = os.environ.get(f"KLACUT_{name.upper()}")
    if env and Path(env).exists():
        return env
    exe = name + (".exe" if os.name == "nt" else "")
    local = home_dir() / "bin" / exe
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(
        f"Không tìm thấy {name}. Cài FFmpeg (Windows: winget install Gyan.FFmpeg) "
        f"hoac dat bien moi truong KLACUT_{name.upper()}=duong_dan_day_du."
    )


def run(cmd: list[str], *, check: bool = True, capture: bool = True, cwd: str | None = None,
        input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(
        cmd, cwd=cwd, input=input_bytes,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        creationflags=proc_flags(),
    )
    if check and p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", "replace")[-2000:]
        raise RuntimeError(f"Lenh that bai ({p.returncode}): {' '.join(cmd[:3])} ...\n{err}")
    return p


# ---------------------------------------------------------------- config
DEFAULT_CONFIG = {
    "ai_fallback": True,
    "provider": "anthropic",
    "models": {"anthropic": "claude-sonnet-5-5", "openai": "gpt-5", "gemini": "gemini-3.8-flash"},
    "api_keys": {},
    "whisper_model": "large-v3-turbo",
    "whisper_language": "vi",
    "tts_provider": "edge",
    "tts_voice": "vi-VN-HoaiMyNeural",
    "tts_command": "",
    "export_encoder": "auto",
    "gpu_decode": "auto",          # GIAI ĐOẠN 2: "auto" = giải mã GPU (NVDEC) khi máy hỗ trợ, "off" = luôn CPU
    "gpu_decode_export": False,    # dùng GPU giải mã cả khi XUẤT video — chỉ bật sau khi nghiệm thu thật
}


def config_path() -> Path:
    return home_dir() / "config.json"


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    p = config_path()
    if p.exists():
        try:
            user = json.loads(p.read_text(encoding="utf-8"))
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    p = config_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    with contextlib.suppress(Exception):
        os.chmod(p, 0o600)


def api_key(provider: str, cfg: dict | None = None) -> str | None:
    """Mốc 5: đọc key qua ai_hub.keys (biến môi trường -> file mã hóa DPAPI -> config.json cũ)."""
    from .ai_hub import keys
    return keys.get(provider, cfg)


# ---------------------------------------------------------------- lock
@contextlib.contextmanager
def file_lock(path: Path, timeout: float = 20.0):
    """Khoa don gian bang file (O_EXCL) de CLI, MCP va GUI khong ghi de nhau."""
    lock = Path(str(path) + ".lock")
    t0 = time.time()
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:  # khoa cu (> 60s) -> bo
                if time.time() - lock.stat().st_mtime > 60:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() - t0 > timeout:
                raise RuntimeError(f"Du an dang bi khoa boi tien trinh khac: {lock}")
            time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            lock.unlink()


def fmt_time(t: float) -> str:
    t = max(0.0, float(t))
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"


def eprint(*a):
    print(*a, file=sys.stderr, flush=True)
