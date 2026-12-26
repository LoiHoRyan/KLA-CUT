"""Thông tin tài nguyên: tiến trình còn sống không, VRAM trống, dung lượng đĩa. Không phụ thuộc thư viện ngoài."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)                 # Linux/mac: tín hiệu 0 chỉ kiểm tra, không giết
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def gpu_info() -> dict | None:
    """{'name','total_mb','free_mb','used_mb','driver'} của GPU 0, hoặc None nếu không có nvidia-smi / GPU."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--query-gpu=name,memory.total,memory.free,memory.used,driver_version",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = (r.stdout or "").strip().splitlines()[0]
        name, total, free, used, drv = [x.strip() for x in line.split(",")]
        return {"name": name, "total_mb": int(float(total)), "free_mb": int(float(free)),
                "used_mb": int(float(used)), "driver": drv}
    except Exception:
        return None


def disk_free_gb(path: str | Path) -> float:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(str(p)).free / 1024 ** 3
