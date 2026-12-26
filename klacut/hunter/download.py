"""Tải tư liệu ĐỦ QUYỀN về thư viện sản phẩm (yt-dlp), ảnh xem trước, hash chống trùng, độ phân giải.
Không tải: chưa rõ quyền / không dùng / riêng tư / cần đăng nhập / đang phát trực tiếp. Không xóa watermark hay thông tin
tác giả. Có hủy (Event) và thử lại tối đa 2 lần cho lỗi mạng."""
from __future__ import annotations

import threading
import time
import urllib.request
from pathlib import Path

from .library import DOWNLOADABLE, RIGHTS, Product, sha256

MAX_HEIGHT = 1080


class Cancelled(Exception):
    pass


def fetch_thumbnail(p: Product, key: str, timeout: int = 20) -> str | None:
    it = p.load()["items"][key]
    url = it.get("thumbnail")
    if not url:
        return None
    dst = p.dir / "thumbnails" / f"{key.replace(':', '_')}.jpg"
    if dst.exists() and dst.stat().st_size > 0:
        return str(dst)
    req = urllib.request.Request(url, headers={"User-Agent": "KLACUT-MediaHunter/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(5 * 1024 * 1024)
    tmp = dst.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(dst)
    p.set_item(key, thumb_file=dst.name)
    return str(dst)


def can_download(it: dict) -> tuple[bool, str]:
    st = (it.get("rights") or {}).get("status", "chua_ro")
    if st not in DOWNLOADABLE:
        return False, f"{RIGHTS.get(st, st)} — đặt quyền trước khi tải"
    ck = it.get("check") or {}
    if ck.get("live"):
        return False, "Đang phát trực tiếp — không tải"
    if ck.get("availability") not in (None, "public", "unlisted"):
        return False, f"Video {ck.get('availability')} (cần đăng nhập/riêng tư) — không tải"
    return True, ""


def download(p: Product, key: str, cancel: threading.Event | None = None, on_progress=None, ydl_module=None,
             retries: int = 2) -> dict:
    from ..media import probe
    from ..util import find_binary
    it = p.load()["items"][key]
    ok, why = can_download(it)
    if not ok:
        raise PermissionError(why)
    if it.get("file") and (p.dir / "videos" / it["file"]).exists():
        return {**it, "skipped": "đã có file"}                          # không tải lại
    cancel = cancel or threading.Event()
    say = on_progress or (lambda frac, msg: None)
    yt = ydl_module
    if yt is None:
        import yt_dlp as yt
    base = f"{it['platform']}_{it['source_id']}"
    out_dir = p.dir / "videos"
    got: list[Path] = []

    def hook(d):
        if cancel.is_set():
            raise Cancelled("Người dùng đã hủy")
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            say((d.get("downloaded_bytes") or 0) / tot if tot else 0.0, f"Đang tải {it['title'][:40]}")
        elif d.get("status") == "finished" and d.get("filename"):
            got.append(Path(d["filename"]))

    def pp_hook(d):
        if d.get("status") == "finished":
            fp = (d.get("info_dict") or {}).get("filepath")
            if fp:
                got.append(Path(fp))

    opts = {"outtmpl": str(out_dir / f"{base}.%(ext)s"), "noplaylist": True, "quiet": True, "no_warnings": True,
            "format": f"bv*[height<={MAX_HEIGHT}][ext=mp4]+ba[ext=m4a]/b[height<={MAX_HEIGHT}][ext=mp4]/"
                      f"bv*[height<={MAX_HEIGHT}]+ba/b[height<={MAX_HEIGHT}]/b",
            "merge_output_format": "mp4", "progress_hooks": [hook], "postprocessor_hooks": [pp_hook],
            "ffmpeg_location": str(Path(find_binary("ffmpeg")).parent), "retries": 3}
    last = None
    for attempt in range(1 + retries):
        try:
            with yt.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(it["url"], download=True)
            last = None
            break
        except Cancelled:
            for f in out_dir.glob(f"{base}*.part"):
                f.unlink(missing_ok=True)
            raise
        except Exception as e:
            last = e
            msg = str(e).lower()
            if any(k in msg for k in ("sign in", "login", "private", "members", "drm", "age")):
                raise PermissionError(f"Nguồn yêu cầu đăng nhập / riêng tư / DRM — không tải: {str(e)[:200]}")
            time.sleep(2 * (attempt + 1))
    if last is not None:
        raise RuntimeError(f"Tải lỗi sau {retries + 1} lần: {str(last)[:300]}")
    cands = [f for f in got + list(out_dir.glob(f"{base}.*")) if f.exists() and f.suffix not in (".part", ".ytdl")]
    if not cands:
        raise RuntimeError("Tải xong nhưng không thấy file")
    f = max(cands, key=lambda x: x.stat().st_size)
    h = sha256(f)
    dup = next((x for x in p.load()["items"].values() if x.get("sha256") == h and x["key"] != key), None)
    if dup:                                                           # trùng nội dung với file đã có -> bỏ bản mới
        f.unlink()
        p.set_item(key, duplicate_of=dup["key"])
        return {**p.load()["items"][key], "skipped": f"trùng nội dung với {dup['key']}"}
    m = probe(f)
    rec = {"file": f.name, "sha256": h, "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "width": m.get("width"), "height": m.get("height"), "duration": m.get("duration"),
           "vertical": bool(m.get("height") and m.get("width") and m["height"] > m["width"]),
           "attribution": f"{it.get('title', '')} — {it.get('author', '')} ({it['url']})"}
    say(1.0, "Xong")
    return p.set_item(key, **rec)
