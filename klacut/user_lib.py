"""Thư viện RIÊNG của người dùng (chung mọi dự án, ~/.klacut/thu_vien): nhập gói chuyển cảnh / hiệu ứng / sticker
tải trên mạng và lưu mẫu tự chỉnh.

Loại (cat):
- "trans"  : video chuyển cảnh (MOV trong suốt / MP4 nền đen / nền xanh lá) — phủ lên chỗ nối 2 clip
- "luma"   : ảnh luma wipe (trắng đen) — clip sau hiện dần theo vùng sáng -> tối
- "overlay": video phủ hiệu ứng (light leak, bụi, hạt, lửa, khói…)
- "anim"   : PNG / GIF / WebM / MOV động trong suốt — đặt như sticker
- "color"  : mẫu màu đã chỉnh (color_adjust + LUT) lưu từ một clip
- "transp" : mẫu chuyển cảnh đã chỉnh (kiểu + thời lượng + hướng) lưu từ một clip
LUT .cube/.3dl dùng kho LUT sẵn có (luts.import_cube) — không lưu ở đây.

Mỗi mục: {"id","name","file","blend","key","duration","thumb","w","h","created", ...}. Nền đen -> blend "screen"
(độ sáng thành độ trong), nền xanh -> "green" (khử màu key), có kênh alpha -> "alpha"."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path

from .util import find_binary, home_dir, run

CATS = ("trans", "luma", "overlay", "anim", "color", "transp")
CAT_LABEL = {"trans": "Video chuyển cảnh", "luma": "Luma wipe", "overlay": "Hiệu ứng phủ", "anim": "Sticker động",
             "color": "Màu đã lưu", "transp": "Chuyển cảnh đã lưu"}
VIDEO_EXT = (".mov", ".mp4", ".m4v", ".webm", ".mkv", ".avi")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")
ANIM_EXT = (".gif", ".png", ".webp", ".webm", ".mov", ".apng")
EXTS = {"trans": VIDEO_EXT, "luma": IMAGE_EXT, "overlay": VIDEO_EXT, "anim": ANIM_EXT}
MAX_BYTES = 2 * 1024 ** 3                     # 2 GB / file
ANIM_MIN_S = 3.0                              # sticker động ngắn hơn -> lặp cho đủ


def root() -> Path:
    return home_dir() / "thu_vien"


def cat_dir(cat: str) -> Path:
    if cat not in CATS:
        raise ValueError(f"Loại thư viện không hợp lệ: {cat}")
    d = root() / cat
    d.mkdir(parents=True, exist_ok=True)
    return d


def _index_file(cat: str) -> Path:
    return cat_dir(cat) / "index.json"


_CACHE: dict[str, tuple[int, list]] = {}


def items(cat: str) -> list[dict]:
    f = _index_file(cat)
    try:
        mt = f.stat().st_mtime_ns if f.exists() else -1
        hit = _CACHE.get(str(f))
        if hit and hit[0] == mt:
            data = json.loads(json.dumps(hit[1]))
        else:
            data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
            _CACHE[str(f)] = (mt, json.loads(json.dumps(data)))
    except (OSError, ValueError):
        data = []
    out = []
    for it in data if isinstance(data, list) else []:
        if cat in ("color", "transp") or (cat_dir(cat) / it.get("file", "")).is_file():
            out.append(it)
    return out


def _save(cat: str, data: list[dict]) -> None:
    f = _index_file(cat)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def get(cat: str, iid: str) -> dict:
    it = next((x for x in items(cat) if x["id"] == iid), None)
    if it is None:
        raise KeyError(f"Không có mục '{iid}' trong {CAT_LABEL.get(cat, cat)}")
    return it


def path_of(cat: str, it: dict) -> Path:
    return cat_dir(cat) / it["file"]


def thumb_of(cat: str, it: dict) -> Path | None:
    t = it.get("thumb")
    p = cat_dir(cat) / t if t else None
    return p if p and p.is_file() else None


# ------------------------------------------------------------------ đo file
def _probe(path: Path) -> dict:
    p = run([find_binary("ffprobe"), "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
            check=False)
    try:
        js = json.loads((p.stdout or b"{}").decode("utf-8", "replace"))
    except ValueError:
        js = {}
    v = next((s for s in js.get("streams", []) if s.get("codec_type") == "video"), None)
    if v is None:
        raise ValueError(f"{path.name}: không đọc được hình")
    try:
        dur = float(js.get("format", {}).get("duration") or v.get("duration") or 0)
    except ValueError:
        dur = 0.0
    nb = int(v.get("nb_frames") or 0) if str(v.get("nb_frames") or "").isdigit() else 0
    tags = v.get("tags") or {}
    alpha = (any(x in (v.get("pix_fmt") or "") for x in ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya8", "pal8"))
             or str(tags.get("alpha_mode") or tags.get("ALPHA_MODE") or "") == "1")
    return {"w": int(v.get("width") or 0), "h": int(v.get("height") or 0), "duration": dur, "codec": v.get("codec_name"),
            "alpha": alpha, "frames": nb, "audio": any(s.get("codec_type") == "audio" for s in js.get("streams", []))}


def _dec_args(info: dict) -> list[str]:
    """WebM VP9/VP8 có alpha: phải giải mã bằng libvpx mới giữ được kênh trong suốt."""
    if info.get("codec") == "vp9" and info.get("alpha"):
        return ["-c:v", "libvpx-vp9"]
    if info.get("codec") == "vp8" and info.get("alpha"):
        return ["-c:v", "libvpx"]
    return []


def _frame_rgb(path: Path, t: float, info: dict, w: int = 32, h: int = 18) -> bytes:
    cmd = [find_binary("ffmpeg"), "-v", "error"] + (["-ss", f"{t:.3f}"] if t > 0 else []) + _dec_args(info) + \
          ["-i", str(path), "-frames:v", "1", "-vf", f"scale={w}:{h}:flags=area,format=rgb24", "-f", "rawvideo", "-"]
    return run(cmd, check=False).stdout or b""


def detect_blend(path: Path, info: dict | None = None) -> dict:
    """{'blend': alpha|screen|green|none, 'key': '#rrggbb' (green)} — đoán từ kênh alpha và 4 góc khung hình."""
    info = info or _probe(path)
    if info.get("alpha"):
        return {"blend": "alpha"}
    t = info["duration"] * 0.35 if info.get("duration") else 0.0
    raw = _frame_rgb(path, t, info)
    if len(raw) < 32 * 18 * 3:
        return {"blend": "none"}
    W, H = 32, 18
    px = lambda x, y: raw[(y * W + x) * 3:(y * W + x) * 3 + 3]
    corners = [px(x, y) for x in (0, 1, W - 2, W - 1) for y in (0, 1, H - 2, H - 1)]
    r = sum(c[0] for c in corners) / len(corners)
    g = sum(c[1] for c in corners) / len(corners)
    b = sum(c[2] for c in corners) / len(corners)
    if g > 90 and g > r * 1.4 and g > b * 1.4:
        return {"blend": "green", "key": f"#{int(r):02x}{int(g):02x}{int(b):02x}"}
    if max(r, g, b) < 40:
        return {"blend": "screen"}
    return {"blend": "none"}


def _thumb(src: Path, dst: Path, info: dict, t: float) -> None:
    vf = "scale=176:99:force_original_aspect_ratio=decrease,pad=176:99:(ow-iw)/2:(oh-ih)/2:color=0x1b2230"
    cmd = [find_binary("ffmpeg"), "-v", "error", "-y"] + (["-ss", f"{t:.3f}"] if t > 0 else []) + _dec_args(info) + \
          ["-i", str(src), "-frames:v", "1", "-vf", vf, str(dst)]
    run(cmd, check=False)


def _to_mov(src: Path, dst: Path, info: dict, loops: int = 0) -> None:
    """Chuyển GIF / WebM / APNG… sang MOV (PNG có alpha) để bộ dựng đọc được kênh trong suốt, lặp nếu quá ngắn."""
    cmd = [find_binary("ffmpeg"), "-v", "error", "-y"] + (["-stream_loop", str(loops)] if loops > 0 else []) + \
          _dec_args(info) + ["-i", str(src), "-an", "-c:v", "png", "-pix_fmt", "rgba", str(dst)]
    run(cmd)


# ------------------------------------------------------------------ nhập
def _new_id(src: Path) -> str:
    h = hashlib.sha1(f"{src.resolve()}|{src.stat().st_size}|{src.stat().st_mtime_ns}".encode()).hexdigest()[:10]
    return h


def import_file(cat: str, src: str | Path, name: str | None = None) -> dict:
    """Nhập 1 file vào thư viện (chép, không sửa file gốc). Trả mục đã thêm (trùng -> mục có sẵn)."""
    if cat not in EXTS:
        raise ValueError(f"Loại '{cat}' không nhập file được")
    src = Path(src)
    if not src.is_file():
        raise ValueError(f"Không thấy file {src}")
    ext = src.suffix.lower()
    if ext not in EXTS[cat]:
        raise ValueError(f"{src.name}: {CAT_LABEL[cat]} nhận {', '.join(EXTS[cat])}")
    if src.stat().st_size > MAX_BYTES:
        raise ValueError(f"{src.name}: file quá lớn (trên 2 GB)")
    iid = _new_id(src)
    data = items(cat)
    old = next((x for x in data if x["id"] == iid), None)
    if old:
        return old
    d = cat_dir(cat)
    info = _probe(src)
    it = {"id": iid, "name": (name or src.stem)[:80], "src": src.name, "w": info["w"], "h": info["h"],
          "created": time.strftime("%Y-%m-%d %H:%M")}
    if cat == "luma":
        dst = d / f"{iid}.png"
        run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-vf", "format=gray",
             str(dst)])
        it.update(file=dst.name, softness=0.15)
        _thumb(dst, d / f"{iid}_t.png", {}, 0.0)
    else:
        animated = cat == "anim" and (info["duration"] > 0.05 or info["frames"] > 1 or ext in (".gif", ".webm"))
        needs_mov = (ext in (".gif", ".webp", ".apng") or (ext == ".png" and animated)
                     or (info["alpha"] and info.get("codec") in ("vp8", "vp9")))
        if ext == ".webp" and not animated:                   # WebP tĩnh -> PNG
            dst = d / f"{iid}.png"
            run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", str(src), "-frames:v", "1", str(dst)])
            info = _probe(dst)
            needs_mov = False
            src = dst
        if needs_mov:
            dur = max(info["duration"], 0.04)
            loops = max(0, int(ANIM_MIN_S / dur + 0.999) - 1) if cat == "anim" else 0
            dst = d / f"{iid}.mov"
            _to_mov(src, dst, info, loops)
            info = _probe(dst)
        elif src.parent != d:
            dst = d / f"{iid}{ext}"
            shutil.copy2(src, dst)
        else:
            dst = src
        it.update(file=dst.name, duration=round(info["duration"], 3), audio=bool(info["audio"]),
                  still=not (info["duration"] > 0.05 or info["frames"] > 1))
        it.update(detect_blend(dst, info))
        if cat == "trans":
            it["cut"] = 0.5                                   # điểm cắt nằm giữa video chuyển cảnh
        _thumb(dst, d / f"{iid}_t.png", info, info["duration"] * (0.5 if cat == "trans" else 0.3))
    if (d / f"{iid}_t.png").is_file():
        it["thumb"] = f"{iid}_t.png"
    data.append(it)
    _save(cat, data)
    return it


def import_paths(cat: str, paths, limit: int = 300) -> dict:
    """Nhập nhiều file / cả thư mục (quét thư mục con). {'items': [...], 'errors': [(tên, lỗi)]}"""
    files: list[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(x for x in p.rglob("*") if x.is_file() and x.suffix.lower() in EXTS[cat])
        else:
            files.append(p)
    out = {"items": [], "errors": []}
    for f in files[:limit]:
        try:
            out["items"].append(import_file(cat, f))
        except (OSError, ValueError, RuntimeError) as e:
            out["errors"].append((f.name, str(e)[:300]))
    return out


def remove(cat: str, iid: str) -> None:
    data = items(cat)
    it = next((x for x in data if x["id"] == iid), None)
    if it is None:
        return
    _save(cat, [x for x in data if x["id"] != iid])
    for k in ("file", "thumb"):
        if it.get(k):
            try:
                (cat_dir(cat) / it[k]).unlink(missing_ok=True)
            except OSError:
                pass


def rename(cat: str, iid: str, name: str) -> dict:
    data = items(cat)
    for x in data:
        if x["id"] == iid:
            x["name"] = str(name).strip()[:80] or x["name"]
            _save(cat, data)
            return x
    raise KeyError(iid)


def set_blend(cat: str, iid: str, blend: str) -> dict:
    if blend not in ("alpha", "screen", "green", "none"):
        raise ValueError("blend: alpha | screen | green | none")
    data = items(cat)
    for x in data:
        if x["id"] == iid:
            x["blend"] = blend
            _save(cat, data)
            return x
    raise KeyError(iid)


# ------------------------------------------------------------------ mẫu tự lưu
COLOR_KEYS = ("color_adjust", "lut", "input_lut")


def save_preset(cat: str, name: str, data: dict) -> dict:
    if cat not in ("color", "transp"):
        raise ValueError("Chỉ lưu mẫu màu (color) hoặc chuyển cảnh (transp)")
    if not data:
        raise ValueError("Clip chưa có gì để lưu")
    lst = items(cat)
    iid = hashlib.sha1(f"{name}|{time.time()}".encode()).hexdigest()[:10]
    it = {"id": iid, "name": str(name).strip()[:80] or "Mẫu", "data": json.loads(json.dumps(data)),
          "created": time.strftime("%Y-%m-%d %H:%M")}
    lst.append(it)
    _save(cat, lst)
    return it


def luma_key(iid: str) -> str:
    return f"x_luma_{iid}"


def luma_id(kind: str | None) -> str | None:
    k = kind or ""
    return k[len("x_luma_"):] if k.startswith("x_luma_") else None
