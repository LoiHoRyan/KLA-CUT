"""ffprobe nhẹ (không đếm khung) có bộ nhớ đệm theo (đường dẫn, kích thước, thời điểm sửa)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ..util import find_binary

try:
    from ..util import CREATE_NO_WINDOW
except Exception:                          # pragma: no cover
    CREATE_NO_WINDOW = 0

_CACHE: dict = {}


class ProbeError(RuntimeError):
    pass


def probe(path: str | Path, timeout: float = 60) -> dict:
    p = Path(path)
    st = p.stat()
    key = (str(p), st.st_size, int(st.st_mtime))
    if key in _CACHE:
        return _CACHE[key]
    r = subprocess.run([find_binary("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
                       capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    if r.returncode:
        raise ProbeError(r.stderr.decode("utf-8", "replace").strip()[-400:] or f"ffprobe mã lỗi {r.returncode}")
    d = json.loads(r.stdout or b"{}")
    out = {"streams": d.get("streams", []), "format": d.get("format", {})}
    v = next((s for s in out["streams"] if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in out["streams"] if s.get("codec_type") == "audio"), None)
    out["video"], out["audio"] = v, a
    try:
        out["duration"] = float(out["format"].get("duration") or (v or a or {}).get("duration") or 0)
    except (TypeError, ValueError):
        out["duration"] = 0.0
    if v:
        fr = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
        n, _, dd = fr.partition("/")
        try:
            out["fps"] = float(n) / float(dd or 1) if float(dd or 1) else 0.0
        except ValueError:
            out["fps"] = 0.0
        out["width"], out["height"] = int(v.get("width") or 0), int(v.get("height") or 0)
        sar = v.get("sample_aspect_ratio") or "1:1"
        out["sar"] = sar
    _CACHE[key] = out
    return out


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (TypeError, ValueError):
        return False
