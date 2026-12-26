"""Mốc 6 – Relink: tìm lại file nguồn đã bị di chuyển / đổi thư mục (KHÔNG sao chép, KHÔNG xóa file gốc).

Chỉ coi là "tìm đúng file" khi: cùng tên file, cùng loại (video / ảnh / âm thanh) và thời lượng khớp (±0,1 s với
video / âm thanh; ảnh: cùng kích thước điểm ảnh khi biết). Nhiều ứng viên khớp -> không tự chọn (người dùng chọn).
"""
from __future__ import annotations

import os
from pathlib import Path

DUR_TOL = 0.1
MAX_SCAN = 40000


def media_missing(m: dict) -> bool:
    p = m.get("path")
    return not p or not Path(p).exists()


def search_dirs(proj: dict, sess_dir: str | Path | None, extra: list | None = None) -> list[tuple[Path, bool]]:
    """[(thư mục, tìm cả thư mục con?)]: thư mục người dùng chỉ ra + thư mục dự án (tìm sâu); thư mục chứa các media
    còn tồn tại (chỉ tầng đó — không quét cả ổ mạng)."""
    out: list[tuple[Path, bool]] = [(Path(d), True) for d in extra or []]
    if sess_dir:
        out.append((Path(sess_dir), True))
    for m in proj.get("media", {}).values():
        p = m.get("path")
        if p and Path(p).exists():
            out.append((Path(p).parent, False))
    seen, res = set(), []
    for d, rec in out:
        try:
            k = os.path.normcase(str(d.resolve()))
        except OSError:
            continue
        if k not in seen and d.is_dir():
            seen.add(k)
            res.append((d, rec))
    return res


def _matches(m: dict, cand: Path) -> tuple[bool, str]:
    from .qc.probe import ProbeError, probe
    try:
        info = probe(cand)
    except (ProbeError, OSError) as e:
        return False, f"không đọc được: {e}"
    kind = m.get("kind")
    if kind == "image":
        if m.get("width") and info.get("width") and (int(m["width"]), int(m.get("height") or 0)) != (
                info["width"], info.get("height")):
            return False, "khác kích thước ảnh"
        return True, "cùng tên, cùng kích thước ảnh"
    d0, d1 = float(m.get("duration") or 0), float(info.get("duration") or 0)
    if d0 > 0 and abs(d0 - d1) > DUR_TOL:
        return False, f"thời lượng khác ({d1:.2f}s ≠ {d0:.2f}s)"
    if kind == "video" and not info.get("video"):
        return False, "không có hình"
    if m.get("has_audio") and not info.get("audio"):
        return False, "không có tiếng"
    return True, f"cùng tên, thời lượng {d1:.2f}s khớp"


def find_candidates(m: dict, dirs: list) -> list[dict]:
    name = Path(m.get("path") or m.get("name") or "").name
    if not name:
        return []
    found, scanned = [], 0
    for item in dirs:
        d, rec = (item if isinstance(item, tuple) else (Path(item), True))
        it = d.rglob(name) if rec else d.glob(name)
        try:
            for f in it:
                scanned += 1
                if scanned > MAX_SCAN:
                    break
                if f.is_file():
                    ok, why = _matches(m, f)
                    found.append({"path": str(f), "ok": ok, "why": why})
        except OSError:
            continue
    uniq, seen = [], set()
    for c in found:
        k = os.path.normcase(c["path"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


def unique_match(m: dict, dirs: list) -> str | None:
    good = [c for c in find_candidates(m, dirs) if c["ok"]]
    return good[0]["path"] if len(good) == 1 else None
