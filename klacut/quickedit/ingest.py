"""Nhập nguồn tư liệu cho Quick Edit: file lẻ, cả thư mục, thư viện KLACUT, timeline hiện tại.

- Đọc thời lượng / độ phân giải / FPS bằng ffprobe (media.probe) — dữ liệu thật.
- Kiểm tra file lỗi bằng giải mã thật 1 khung (video / ảnh) hoặc 1 giây (âm thanh).
- Phát hiện file trùng: cùng đường dẫn, hoặc cùng dấu vân tay nội dung (kích thước + băm 1 MB đầu + 1 MB cuối).
- Ảnh thu nhỏ lưu đệm ở ~/.klacut/cache/qe_thumbs (không ghi gì vào thư mục nguồn).
- Loại khỏi danh sách KHÔNG xóa file gốc.
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from ..util import find_binary, home_dir, run

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts", ".ts", ".wmv", ".flv", ".3gp", ".mpg",
             ".mpeg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".gif"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
SUPPORTED = VIDEO_EXT | IMAGE_EXT | AUDIO_EXT
MAX_SCAN = 5000
CHUNK = 1 << 20


def ext_kind(p: str | Path) -> str | None:
    e = Path(p).suffix.lower()
    return "video" if e in VIDEO_EXT else "image" if e in IMAGE_EXT else "audio" if e in AUDIO_EXT else None


def scan(paths, recursive: bool = True) -> tuple[list, list]:
    """Mở rộng thư mục -> (danh sách file hỗ trợ theo thứ tự, danh sách bỏ qua vì không hỗ trợ / không tồn tại)."""
    files, skipped, seen = [], [], set()
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if p.is_dir():
            it = sorted(p.rglob("*") if recursive else p.iterdir(),       # file ở thư mục ngoài trước, rồi thư mục con
                        key=lambda x: (len(x.relative_to(p).parts), str(x).lower()))
            for f in it:
                if len(files) >= MAX_SCAN:
                    break
                rel = f.relative_to(p).parts                    # bỏ file ẩn và thư mục làm việc của app khác (_xxx)
                if f.is_file() and not any(part.startswith(".") for part in rel) and not any(
                        part.startswith("_") for part in rel[:-1]):
                    if ext_kind(f):
                        k = str(f.resolve()).lower()
                        if k not in seen:
                            seen.add(k)
                            files.append(f.resolve())
        elif p.is_file():
            if ext_kind(p):
                k = str(p.resolve()).lower()
                if k not in seen:
                    seen.add(k)
                    files.append(p.resolve())
            else:
                skipped.append({"path": str(p), "why": "định dạng không hỗ trợ"})
        else:
            skipped.append({"path": str(p), "why": "không tồn tại"})
    return files, skipped


def fingerprint(path: str | Path) -> str:
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with p.open("rb") as f:
        h.update(f.read(CHUNK))
        if size > 2 * CHUNK:
            f.seek(size - CHUNK)
            h.update(f.read(CHUNK))
    return h.hexdigest()[:20]


def decode_check(path: str, kind: str, duration: float) -> str | None:
    """Giải mã thật một phần file. Trả về None nếu đọc được, ngược lại là thông báo lỗi."""
    ff = find_binary("ffmpeg")
    if kind == "audio":
        cmd = [ff, "-v", "error", "-xerror", "-t", "1", "-i", path, "-vn", "-f", "null", "-"]
    else:
        ss = [] if kind == "image" else ["-ss", f"{min(max(duration * 0.5, 0.0), max(duration - 0.2, 0.0)):.3f}"]
        cmd = [ff, "-v", "error", "-xerror", *ss, "-i", path, "-an", "-frames:v", "1", "-f", "null", "-"]
    try:
        p = run(cmd, check=False)
    except Exception as e:
        return f"không chạy được ffmpeg: {e}"
    if p.returncode != 0:
        msg = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return (msg[-1] if msg else f"ffmpeg lỗi {p.returncode}")[:300]
    return None


def probe_source(path: str | Path) -> dict:
    """Thông tin một nguồn. Không ném lỗi: file hỏng trả về status='broken' kèm lý do."""
    from ..media import probe
    p = Path(path)
    st = p.stat()
    ent = {"path": str(p), "name": p.name, "kind": ext_kind(p) or "video", "size": st.st_size,
           "mtime": int(st.st_mtime), "duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "has_audio": False,
           "vcodec": None, "status": "ok", "error": "", "fp": ""}
    try:
        ent["fp"] = fingerprint(p)
    except OSError as e:
        ent.update(status="broken", error=f"không đọc được file: {e}")
        return ent
    try:
        info = probe(p)
    except Exception as e:
        msg = str(e).replace(str(p.resolve()), p.name).replace(str(p), p.name).strip().splitlines()
        ent.update(status="broken", error=("ffprobe không đọc được: " + (msg[-1] if msg else ""))[:300])
        return ent
    kind = info.get("kind") or ent["kind"]
    if ext_kind(p) == "image" and kind == "video" and float(info.get("duration") or 0) < 0.5:
        kind = "image"
    ent.update(kind=kind, duration=round(float(info.get("duration") or 0), 3), width=int(info.get("width") or 0),
               height=int(info.get("height") or 0), fps=round(float(info.get("fps") or 0), 3),
               has_audio=bool(info.get("has_audio")), vcodec=info.get("vcodec"))
    if kind == "image":
        ent.update(duration=0.0, fps=0.0)
    if kind in ("video", "image") and (ent["width"] <= 0 or ent["height"] <= 0):
        ent.update(status="broken", error="không có luồng hình hợp lệ")
    elif kind in ("video", "audio") and ent["duration"] <= 0:
        ent.update(status="broken", error="thời lượng = 0 (file hỏng hoặc chưa ghi xong)")
    else:
        err = decode_check(str(p), kind, ent["duration"])
        if err:
            ent.update(status="broken", error="giải mã lỗi: " + err)
    return ent


def thumbnail(src: dict, height: int = 160) -> Path | None:
    """Ảnh thu nhỏ (JPEG) lưu đệm; None với âm thanh / file lỗi."""
    if src.get("kind") not in ("video", "image") or src.get("status") != "ok":
        return None
    p = Path(src["path"])
    try:
        st = p.stat()
    except OSError:
        return None
    key = hashlib.md5(f"{p}|{st.st_size}|{int(st.st_mtime)}|h{height}".encode()).hexdigest()[:16]
    out = home_dir() / "cache" / "qe_thumbs" / f"{key}.jpg"
    if out.is_file() and out.stat().st_size > 0:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + f".{os.getpid()}.tmp.jpg")
    ss = [] if src["kind"] == "image" else ["-ss", f"{min(1.0, float(src.get('duration') or 0) * 0.1):.3f}"]
    p2 = run([find_binary("ffmpeg"), "-v", "error", "-y", *ss, "-i", str(p), "-frames:v", "1", "-vf",
              f"scale=-2:{height}", "-q:v", "4", str(tmp)], check=False)
    if p2.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        return None
    os.replace(tmp, out)
    return out


# ---------------------------------------------------------------------------- thao tác trên trạng thái Quick Edit
def _next_id(state: dict) -> str:
    state["source_counter"] = int(state.get("source_counter", 0)) + 1
    return f"s{state['source_counter']:04d}"


def add_sources(state: dict, paths, *, origin: str = "file", recursive: bool = True, progress=None,
                cancelled=None) -> dict:
    """Thêm nguồn vào state (sửa tại chỗ). Trả về báo cáo: added / duplicates / broken / skipped / canceled."""
    files, skipped = scan(paths, recursive)
    by_path = {os.path.normcase(str(Path(s["path"]))): s for s in state["sources"]}
    by_fp = {s["fp"]: s for s in state["sources"] if s.get("fp")}
    rep = {"added": [], "duplicates": [], "broken": [], "skipped": skipped, "canceled": False, "total": len(files)}
    for i, f in enumerate(files):
        if cancelled and cancelled():
            rep["canceled"] = True
            break
        if progress:
            progress(i, len(files), f.name)
        k = os.path.normcase(str(f))
        if k in by_path:
            rep["duplicates"].append({"path": str(f), "of": by_path[k]["name"], "why": "đã có trong danh sách"})
            continue
        try:
            ent = probe_source(f)
        except OSError as e:
            rep["skipped"].append({"path": str(f), "why": f"không đọc được: {e}"})
            continue
        if ent["fp"] and ent["fp"] in by_fp:
            rep["duplicates"].append({"path": str(f), "of": by_fp[ent["fp"]]["name"], "why": "trùng nội dung"})
            continue
        ent.update(id=_next_id(state), origin=origin, added=time.strftime("%Y-%m-%dT%H:%M:%S"))
        state["sources"].append(ent)
        by_path[k] = ent
        if ent["fp"]:
            by_fp[ent["fp"]] = ent
        rep["added"].append(ent["id"])
        if ent["status"] != "ok":
            rep["broken"].append({"id": ent["id"], "name": ent["name"], "error": ent["error"]})
    if progress:
        progress(len(files), len(files), "")
    return rep


def remove_sources(state: dict, ids) -> dict:
    """Loại nguồn khỏi danh sách Quick Edit (và các cảnh dùng nguồn đó). KHÔNG xóa file trên đĩa."""
    from .edl import EDL
    ids = set(ids)
    unknown = ids - {s["id"] for s in state["sources"]}
    if unknown:
        raise KeyError(f"Không có nguồn: {', '.join(sorted(unknown))}")
    edl = EDL.from_dict(state.get("edl"))
    scenes = sum(edl.remove_asset(i) for i in ids)
    state["edl"] = edl.to_dict()
    state["sources"] = [s for s in state["sources"] if s["id"] not in ids]
    return {"removed": sorted(ids), "scenes_removed": scenes}


def refresh_missing(state: dict) -> list:
    """Đánh dấu nguồn không còn trên máy (status='missing'); nguồn có lại thì trả về 'ok'. Trả về id thay đổi."""
    changed = []
    for s in state["sources"]:
        exists = Path(s["path"]).is_file()
        if s.get("status") == "ok" and not exists:
            s.update(status="missing", error="không còn file tại đường dẫn này")
            changed.append(s["id"])
        elif s.get("status") == "missing" and exists:
            s.update(status="ok", error="")
            changed.append(s["id"])
    return changed


def project_media_paths(proj: dict, used_only: bool = False) -> list:
    """Đường dẫn media của dự án KLACUT (thư viện) hoặc chỉ những media đang nằm trên timeline."""
    media = proj.get("media", {})
    if used_only:
        ids = []
        for t in proj.get("tracks", []):
            for c in t.get("clips", []):
                if c.get("media") in media and c["media"] not in ids:
                    ids.append(c["media"])
    else:
        ids = list(media)
    return [media[i]["path"] for i in ids if media[i].get("path")]
