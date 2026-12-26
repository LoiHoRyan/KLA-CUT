"""Mốc 6 – QUẢN LÝ DỮ LIỆU DỰ ÁN: thống kê theo loại, dọn cache CÓ XEM TRƯỚC.

Mặc định chỉ LIÊN KẾT file gốc (video / ảnh / âm thanh). Dữ liệu KLACUT tạo ra lưu riêng trong thư mục dự án:
assets/ (giọng TTS, file AI), quickedit/voice, quickedit/drafts (bản nháp), quickedit/preview (dự án xem trước),
.preview_cache (đoạn xem trước), qc/ (báo cáo), versions/ (phiên bản + EDL), history/ (Undo), exports/.
Dọn cache CHỈ xóa trong các thư mục bộ đệm tái tạo được; KHÔNG BAO GIỜ xóa file gốc, log nghiệm thu, _acceptance,
model AI / checkpoint, phiên bản, history, bản xuất.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .quickedit.sequence import draft_path, edl_hash

CATEGORIES = {
    "versions": "Phiên bản bản dựng (versions/)", "history": "Lịch sử Undo (history/)", "qc": "Báo cáo QC (qc/)",
    "exports": "Bản xuất (exports/)", "assets": "File AI tạo / giọng TTS (assets/)",
    "qe_voice": "Giọng Quick Edit (quickedit/voice/)", "qe_drafts": "Bản nháp Quick Edit (quickedit/drafts/)",
    "qe_preview": "Dự án xem trước Quick Edit (quickedit/preview/)", "preview_cache": "Bộ đệm xem trước timeline",
}
CACHE_KINDS = ("qe_drafts_old", "preview_cache")


def _size(p: Path) -> tuple[int, int]:
    if p.is_file():
        return p.stat().st_size, 1
    tot, n = 0, 0
    for f in p.rglob("*"):
        if f.is_file():
            try:
                tot += f.stat().st_size
                n += 1
            except OSError:
                continue
    return tot, n


def preview_cache_dir(sess_dir) -> Path:
    """Đúng công thức của gui/preview_ctl.cache_dir_for (không import Qt)."""
    import hashlib
    from .util import home_dir
    h = hashlib.sha256(str(Path(sess_dir).resolve()).lower().encode()).hexdigest()[:16]
    return home_dir() / "cache" / "preview" / h


def _preview_cache_dirs(sess_dir: Path) -> list[Path]:
    d = preview_cache_dir(sess_dir)
    return [d] if d.is_dir() else []


def inventory(sess_dir, proj: dict | None = None) -> dict:
    d = Path(sess_dir)
    rows = []
    for key, rel in (("versions", "versions"), ("history", "history"), ("qc", "qc"), ("exports", "exports"),
                     ("assets", "assets"), ("qe_voice", "quickedit/voice"), ("qe_drafts", "quickedit/drafts"),
                     ("qe_preview", "quickedit/preview")):
        p = d / rel
        if p.exists():
            s, n = _size(p)
            rows.append({"kind": key, "label": CATEGORIES[key], "path": str(p), "bytes": s, "files": n})
    for c in _preview_cache_dirs(d):
        s, n = _size(c)
        rows.append({"kind": "preview_cache", "label": CATEGORIES["preview_cache"], "path": str(c), "bytes": s, "files": n})
    linked = []
    if proj:
        for mid, m in proj.get("media", {}).items():
            f = Path(m.get("path") or "")
            inside = False
            try:
                inside = f.resolve().is_relative_to(d.resolve())
            except (OSError, ValueError):
                inside = False
            linked.append({"media": mid, "path": str(f), "exists": f.exists(), "inside_project": inside,
                           "bytes": f.stat().st_size if f.exists() else None})
    return {"project": str(d), "categories": rows, "linked_sources": linked,
            "missing_sources": [x for x in linked if not x["exists"]],
            "total_project_bytes": sum(r["bytes"] for r in rows)}


def cache_candidates(sess_dir, qe_state: dict | None = None) -> list[dict]:
    """Danh sách file CÓ THỂ dọn (xem trước): bản nháp Quick Edit cũ (không phải bản nháp hiện tại) + bộ đệm xem trước."""
    d = Path(sess_dir)
    out = []
    cur = None
    if qe_state:
        try:
            cur = draft_path(d, edl_hash(qe_state)).resolve()
        except (KeyError, TypeError):
            cur = None
    dr = d / "quickedit" / "drafts"
    if dr.is_dir():
        for f in dr.glob("nhap_*.mp4"):
            if cur is not None and f.resolve() == cur:
                continue
            out.append({"kind": "qe_drafts_old", "path": str(f), "bytes": f.stat().st_size,
                        "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))})
    for c in _preview_cache_dirs(d):
        for f in c.rglob("*"):
            if f.is_file():
                out.append({"kind": "preview_cache", "path": str(f), "bytes": f.stat().st_size,
                            "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))})
    return out


def _allowed(sess_dir: Path, f: Path) -> bool:
    """Chỉ cho xóa trong quickedit/drafts của dự án hoặc thư mục bộ đệm xem trước của dự án."""
    r = f.resolve()
    parts = {x.lower() for x in r.parts}
    if parts & {"_acceptance", "models", "checkpoints"}:
        return False
    zones = [(Path(sess_dir) / "quickedit" / "drafts").resolve()] + [c.resolve() for c in _preview_cache_dirs(sess_dir)]
    return any(r.is_relative_to(z) for z in zones)


def clean_cache(sess_dir, paths: list[str]) -> dict:
    """Xóa ĐÚNG các file người dùng đã xem trong danh sách cache_candidates. File ngoài vùng cache -> từ chối."""
    d = Path(sess_dir)
    allowed = {os.path.normcase(str(Path(c["path"]).resolve())) for c in cache_candidates(d)}
    removed, refused, freed = [], [], 0
    for p in paths:
        f = Path(p)
        k = os.path.normcase(str(f.resolve()))
        if k not in allowed or not _allowed(d, f):
            refused.append(str(f))
            continue
        try:
            sz = f.stat().st_size
            f.unlink()
            removed.append(str(f))
            freed += sz
        except OSError as e:
            refused.append(f"{f} ({e})")
    return {"removed": len(removed), "freed_bytes": freed, "refused": refused}
