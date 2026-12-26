"""50 bộ lọc màu dạng LUT 3D (.cube) cho Điện ảnh / Vlog / Cưới.

Mỗi LUT có sẵn là một CÔNG THỨC màu (nhiệt độ, tông sáng/tối, đường cong, bão hòa, chia tông
bóng–sáng, phai đen…) do KLACUT tự tính ra file .cube 25×25×25 khi cần, lưu đệm ở ~/.klacut/cache/luts.
Bộ dựng (FFmpeg lut3d) đọc file .cube; độ mạnh 0–100 % được trộn sẵn vào LUT."""
from __future__ import annotations

import hashlib
import json
import math
import re
import tempfile
import time
from pathlib import Path

SIZE = 25
VERSION = 1


def _r(**kw):
    return kw


# khóa: (nhãn, nhóm, công thức)
LUTS: dict[str, tuple[str, str, dict]] = {
    # ---------------------------------------------------------------- ĐIỆN ẢNH
    "cine_teal_orange": ("Xanh – cam điện ảnh", "Điện ảnh",
                         _r(contrast=0.18, sat=1.08, shadow=(0.0, 0.32, 0.38), shadow_amt=0.16,
                            high=(1.0, 0.62, 0.30), high_amt=0.12, skin=0.25)),
    "cine_blockbuster": ("Bom tấn đậm", "Điện ảnh",
                         _r(contrast=0.28, sat=1.15, shadow=(0.0, 0.30, 0.42), shadow_amt=0.24,
                            high=(1.0, 0.58, 0.25), high_amt=0.16, exposure=-0.03, skin=0.3)),
    "cine_cool": ("Điện ảnh lạnh", "Điện ảnh",
                  _r(temp=-0.08, tint=-0.01, contrast=0.16, sat=0.88, shadow=(0.05, 0.22, 0.35), shadow_amt=0.14)),
    "cine_vintage_warm": ("Phim cũ ấm", "Điện ảnh",
                          _r(temp=0.07, contrast=0.08, sat=0.85, fade=0.08, high=(1.0, 0.85, 0.6), high_amt=0.10,
                             gamma=(1.0, 1.02, 1.08))),
    "cine_cross": ("Phim tráng chéo", "Điện ảnh",
                   _r(contrast=0.14, sat=1.05, gamma=(0.92, 1.0, 1.18), shadow=(0.0, 0.25, 0.3), shadow_amt=0.12,
                      high=(1.0, 0.95, 0.55), high_amt=0.12)),
    "cine_golden_hour": ("Hoàng hôn điện ảnh", "Điện ảnh",
                         _r(temp=0.11, contrast=0.14, sat=1.12, high=(1.0, 0.70, 0.35), high_amt=0.15, skin=0.15)),
    "cine_night_teal": ("Đêm xanh neon", "Điện ảnh",
                        _r(temp=-0.06, contrast=0.22, sat=1.12, exposure=-0.04, shadow=(0.0, 0.35, 0.45),
                           shadow_amt=0.26, high=(1.0, 0.45, 0.75), high_amt=0.08)),
    "cine_noir": ("Noir đen trắng", "Điện ảnh", _r(bw=True, contrast=0.38, exposure=-0.03)),
    "cine_bw_soft": ("Đen trắng mềm", "Điện ảnh", _r(bw=True, contrast=0.06, fade=0.06)),
    "cine_bleach": ("Tẩy bạc (bleach)", "Điện ảnh", _r(contrast=0.32, sat=0.55, exposure=-0.02)),
    "cine_desert": ("Sa mạc ấm", "Điện ảnh",
                    _r(temp=0.12, tint=0.02, contrast=0.12, sat=0.92, high=(1.0, 0.78, 0.48), high_amt=0.14)),
    "cine_moody_green": ("Rừng rêu u tối", "Điện ảnh",
                         _r(temp=-0.02, tint=-0.04, contrast=0.2, sat=0.82, exposure=-0.05, green=(-8, 0.75),
                            shadow=(0.05, 0.22, 0.18), shadow_amt=0.16)),
    "cine_moody_dark": ("Moody tối", "Điện ảnh",
                        _r(contrast=0.22, sat=0.78, exposure=-0.07, fade=0.04, shadow=(0.08, 0.12, 0.2),
                           shadow_amt=0.18)),
    "cine_retro80": ("Retro 80s hồng tím", "Điện ảnh",
                     _r(contrast=0.12, sat=1.1, shadow=(0.35, 0.1, 0.5), shadow_amt=0.18, high=(1.0, 0.6, 0.8),
                        high_amt=0.12, fade=0.04)),
    "cine_sepia": ("Sepia cổ điển", "Điện ảnh", _r(bw=True, contrast=0.08, fade=0.05, sepia=0.55)),
    "cine_rich_film": ("Phim màu đậm cổ điển", "Điện ảnh",
                       _r(contrast=0.2, sat=1.22, gamma=(0.98, 1.0, 1.06), high=(1.0, 0.9, 0.7), high_amt=0.06)),
    "cine_faded": ("Điện ảnh phai", "Điện ảnh", _r(contrast=-0.04, sat=0.8, fade=0.12, temp=0.02)),
    "cine_epic": ("Sử thi xanh thép", "Điện ảnh",
                  _r(temp=-0.05, contrast=0.3, sat=0.7, shadow=(0.1, 0.2, 0.3), shadow_amt=0.2, exposure=-0.03)),
    # ---------------------------------------------------------------- VLOG
    "vlog_clean": ("Trong trẻo", "Vlog", _r(exposure=0.05, contrast=0.06, sat=1.06, vib=0.12)),
    "vlog_food": ("Ẩm thực ấm", "Vlog", _r(temp=0.06, contrast=0.12, sat=1.18, vib=0.15, exposure=0.02)),
    "vlog_beach": ("Biển xanh du lịch", "Vlog",
                   _r(temp=-0.02, contrast=0.1, sat=1.15, vib=0.2, exposure=0.04, blue=(-6, 1.15))),
    "vlog_summer": ("Nắng hè rực", "Vlog", _r(temp=0.06, contrast=0.16, sat=1.25, vib=0.15, exposure=0.03)),
    "vlog_pastel": ("Pastel nhẹ", "Vlog", _r(contrast=-0.06, sat=0.8, fade=0.08, exposure=0.05, high=(1.0, 0.9, 0.95),
                                             high_amt=0.08)),
    "vlog_korean": ("Hàn Quốc sáng da", "Vlog",
                    _r(exposure=0.07, contrast=-0.02, sat=0.92, temp=-0.01, tint=0.015, skin=-0.15, fade=0.03)),
    "vlog_airy": ("Nhật Bản xanh nhạt", "Vlog",
                  _r(exposure=0.08, contrast=-0.05, sat=0.82, temp=-0.04, fade=0.07, shadow=(0.4, 0.55, 0.6),
                     shadow_amt=0.08)),
    "vlog_street_night": ("Phố đêm", "Vlog",
                          _r(contrast=0.18, sat=1.12, temp=-0.03, shadow=(0.0, 0.25, 0.4), shadow_amt=0.18,
                             high=(1.0, 0.65, 0.4), high_amt=0.1)),
    "vlog_coffee": ("Cà phê nâu", "Vlog", _r(temp=0.08, contrast=0.1, sat=0.8, fade=0.05,
                                            shadow=(0.3, 0.2, 0.12), shadow_amt=0.14)),
    "vlog_minimal": ("Tối giản xám", "Vlog", _r(contrast=0.04, sat=0.55, fade=0.05, exposure=0.02)),
    "vlog_autumn": ("Mùa thu cam", "Vlog", _r(temp=0.1, contrast=0.12, sat=1.05, green=(-25, 0.9), high=(1.0, 0.7, 0.4),
                                             high_amt=0.08)),
    "vlog_nature": ("Thiên nhiên xanh tươi", "Vlog", _r(contrast=0.1, sat=1.12, vib=0.22, green=(4, 1.2))),
    "vlog_insta_warm": ("Mạng xã hội ấm nhạt", "Vlog", _r(temp=0.06, contrast=0.04, sat=0.95, fade=0.07,
                                                         exposure=0.03)),
    "vlog_film_fade": ("Phim phai nhẹ", "Vlog", _r(contrast=0.02, sat=0.88, fade=0.1, gamma=(1.0, 1.0, 1.05))),
    "vlog_product": ("Sản phẩm sắc nét", "Vlog", _r(contrast=0.14, sat=1.1, vib=0.1, exposure=0.02)),
    "vlog_sport": ("Thể thao năng động", "Vlog", _r(contrast=0.26, sat=1.2, vib=0.1, temp=-0.02,
                                                   shadow=(0.0, 0.2, 0.35), shadow_amt=0.1)),
    # ---------------------------------------------------------------- CƯỚI
    "wed_bright_airy": ("Cưới trắng sáng", "Cưới", _r(exposure=0.09, contrast=-0.04, sat=0.9, temp=0.01, fade=0.05,
                                                    skin=-0.1)),
    "wed_pastel_pink": ("Cưới pastel hồng", "Cưới", _r(exposure=0.06, contrast=-0.05, sat=0.85, tint=0.025, fade=0.07,
                                                     high=(1.0, 0.85, 0.9), high_amt=0.1)),
    "wed_warm_film": ("Cưới phim ấm", "Cưới", _r(temp=0.07, contrast=0.08, sat=0.92, fade=0.06,
                                                high=(1.0, 0.85, 0.65), high_amt=0.1)),
    "wed_golden": ("Cưới vàng nắng", "Cưới", _r(temp=0.1, exposure=0.04, contrast=0.06, sat=1.04,
                                               high=(1.0, 0.8, 0.45), high_amt=0.14)),
    "wed_mint": ("Cưới xanh ngọc nhẹ", "Cưới", _r(exposure=0.05, contrast=-0.02, sat=0.88, tint=-0.02, fade=0.05,
                                                shadow=(0.3, 0.6, 0.55), shadow_amt=0.1)),
    "wed_vintage_cream": ("Cưới kem cổ điển", "Cưới", _r(temp=0.05, contrast=0.02, sat=0.75, fade=0.1,
                                                        high=(1.0, 0.93, 0.8), high_amt=0.12)),
    "wed_dreamy": ("Cưới mộng mơ", "Cưới", _r(exposure=0.07, contrast=-0.08, sat=0.82, tint=0.02, fade=0.1,
                                             glow=0.15)),
    "wed_cream_brown": ("Cưới nâu kem", "Cưới", _r(temp=0.06, contrast=0.08, sat=0.78, fade=0.06,
                                                  shadow=(0.35, 0.25, 0.18), shadow_amt=0.14)),
    "wed_garden": ("Cưới vườn xanh", "Cưới", _r(exposure=0.04, contrast=0.06, sat=0.95, green=(10, 0.9), temp=0.02,
                                               fade=0.04)),
    "wed_beach": ("Cưới biển", "Cưới", _r(exposure=0.06, contrast=0.04, sat=1.0, temp=-0.02, blue=(-4, 1.1),
                                         fade=0.04)),
    "wed_luxury": ("Cưới sang trọng tương phản", "Cưới", _r(contrast=0.22, sat=0.85, exposure=-0.03, temp=0.03,
                                                           shadow=(0.12, 0.1, 0.1), shadow_amt=0.1)),
    "wed_bw": ("Cưới đen trắng sang", "Cưới", _r(bw=True, contrast=0.16, exposure=0.02, fade=0.03)),
    "wed_sunset": ("Cưới hoàng hôn", "Cưới", _r(temp=0.12, tint=0.02, contrast=0.1, sat=1.08, high=(1.0, 0.65, 0.45),
                                               high_amt=0.16, shadow=(0.25, 0.15, 0.3), shadow_amt=0.1)),
    "wed_korean": ("Cưới Hàn Quốc trong", "Cưới", _r(exposure=0.08, contrast=-0.03, sat=0.86, temp=-0.02, fade=0.04,
                                                    skin=-0.12)),
    "wed_fairytale": ("Cưới cổ tích tím nhạt", "Cưới", _r(exposure=0.05, contrast=-0.04, sat=0.86, fade=0.08,
                                                         shadow=(0.45, 0.35, 0.6), shadow_amt=0.12, glow=0.1)),
    "wed_night_warm": ("Cưới tiệc đêm ấm", "Cưới", _r(temp=0.09, contrast=0.14, sat=1.02, exposure=-0.02,
                                                     high=(1.0, 0.75, 0.5), high_amt=0.12)),
}

GROUPS = ["Điện ảnh", "Vlog", "Cưới"]


def label(key: str) -> str:
    if key in LUTS:
        return LUTS[key][0]
    path = _imported_path(key)
    return path.stem if path else key


def _imported_dir() -> Path:
    from .util import home_dir
    return home_dir() / "luts"


_SEARCH_DIRS: list[Path] = []                    # <dự án>/luts của các dự án đang mở (Session thêm vào)


def add_search_dir(folder: str | Path) -> None:
    """Thư mục luts/ trong dự án: chứa bản sao LUT đã nhập -> mang dự án sang máy khác vẫn dựng được."""
    folder = Path(folder)
    if folder not in _SEARCH_DIRS:
        _SEARCH_DIRS.insert(0, folder)


def _imported_path(key: str | None) -> Path | None:
    if not key or not re.fullmatch(r"imported_[0-9a-f]{32}", key):
        return None
    found = next((p for p in sorted((_imported_dir() / key).glob("*.cube")) if p.is_file()), None)
    if found:
        return found
    return next((d / f"{key}.cube" for d in _SEARCH_DIRS if (d / f"{key}.cube").is_file()), None)


def copy_to_project(key: str, project_dir: str | Path) -> Path | None:
    """Chép bản chuẩn hóa của LUT đã nhập vào <dự án>/luts/<key>.cube (1 lần). LUT có sẵn của KLACUT: không cần."""
    src = _imported_path(key)
    if src is None:
        return None
    dst = Path(project_dir) / "luts" / f"{key}.cube"
    if src.resolve() != dst.resolve() and (not dst.is_file() or dst.stat().st_size != src.stat().st_size):
        _write_cube(dst, src.read_text(encoding="ascii").splitlines(keepends=True))
    add_search_dir(dst.parent)
    return dst


def imported_luts() -> list[tuple[str, str]]:
    entries = []
    for folder in _imported_dir().glob("imported_*"):
        path = _imported_path(folder.name)
        if path:
            entries.append((folder.name, path.stem))
    return sorted(entries, key=lambda entry: entry[1].casefold())


def is_available(key: str | None) -> bool:
    return key in LUTS or _imported_path(key) is not None


def _cube_lines(source, strength: float):
    """Validate and normalize a 3D cube for the shared FFmpeg renderer."""
    size = count = 0
    minimum, maximum = (0.0,) * 3, (1.0,) * 3
    for line in source:
        parts = line.split("#", 1)[0].split()
        if not parts:
            continue
        tag, *args = parts
        if count == 0:
            if tag == "TITLE":
                continue
            if tag == "LUT_3D_SIZE":
                if size or len(args) != 1 or not 2 <= int(args[0]) <= 256:
                    raise ValueError("Kích thước LUT 3D phải từ 2 đến 256.")
                size = int(args[0])
                continue
            if tag in ("DOMAIN_MIN", "DOMAIN_MAX", "LUT_3D_INPUT_RANGE"):
                values = tuple(map(float, args))
                if not all(map(math.isfinite, values)):
                    raise ValueError("Miền đầu vào LUT không hợp lệ.")
                if tag == "LUT_3D_INPUT_RANGE" and len(values) == 2:
                    minimum, maximum = (values[0],) * 3, (values[1],) * 3
                elif tag == "DOMAIN_MIN" and len(values) == 3:
                    minimum = values
                elif tag == "DOMAIN_MAX" and len(values) == 3:
                    maximum = values
                else:
                    raise ValueError("Miền đầu vào LUT không hợp lệ.")
                continue
            if not size or tag.startswith("LUT_"):
                raise ValueError("Cần file .cube chứa một LUT 3D. LUT 1D hoặc LUT ghép chưa được hỗ trợ.")
            if any(lo >= hi for lo, hi in zip(minimum, maximum)):
                raise ValueError("Miền đầu vào LUT không hợp lệ.")
            yield f"LUT_3D_SIZE {size}\n"
            yield "DOMAIN_MIN " + " ".join(map(str, minimum)) + "\n"
            yield "DOMAIN_MAX " + " ".join(map(str, maximum)) + "\n"
        rgb = tuple(map(float, parts))
        if len(rgb) != 3 or not all(map(math.isfinite, rgb)) or count >= size ** 3:
            raise ValueError("Dữ liệu RGB trong file LUT không hợp lệ.")
        if strength != 1.0:
            indices = (count % size, (count // size) % size, count // size ** 2)
            identity = (lo + (hi - lo) * i / (size - 1) for lo, hi, i in zip(minimum, maximum, indices))
            rgb = tuple(a * (1 - strength) + b * strength for a, b in zip(identity, rgb))
        yield " ".join(f"{value:.10g}" for value in rgb) + "\n"
        count += 1
    if not size or count != size ** 3:
        raise ValueError("Số dòng RGB không khớp kích thước LUT 3D.")


def _write_cube(path: Path, lines) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="ascii")
    tmp = Path(target.name)
    try:
        with target:
            target.writelines(lines)
        size = tmp.stat().st_size
        for attempt in range(20):                   # Windows: phần mềm diệt virus / Explorer đang đọc file vừa ghi
            try:                                    # -> đổi tên bị "Access is denied" vài trăm ms; thử lại
                tmp.replace(path)
                break
            except PermissionError:
                if path.is_file() and path.stat().st_size == size:
                    break                           # cùng LUT (trùng nội dung) đã được ghi xong ở lần nhập trước
                if attempt == 19:
                    raise
                time.sleep(0.25)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except PermissionError:
            pass                                    # file tạm .tmp bị khóa tạm thời: để lại, không ảnh hưởng LUT


def import_cube(source: Path) -> str:
    """Nhập 1 file LUT giống Premiere / DaVinci: .cube 3D, .cube 1D, .cube 1D+3D (shaper), .3dl.
    Không sửa file gốc; bản chuẩn hóa (3D .cube) lưu ở ~/.klacut/luts/<key>/<tên>.cube."""
    from .lut_import import EXTS, LutError, convert
    source = Path(source)
    if source.suffix.lower() not in EXTS:
        raise ValueError("Chọn file LUT .cube hoặc .3dl (file .look chỉ dùng được trong Premiere).")
    if source.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("File LUT quá lớn (trên 64 MB).")
    data = source.read_bytes()
    key = f"imported_{hashlib.sha256(data).hexdigest()[:32]}"
    if (_imported_dir() / key).is_dir() and _imported_path(key) is not None:
        return key
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    try:
        cube, _kind = convert(text, source.suffix, source.stem.replace('"', "'"))
    except LutError as e:
        raise ValueError(str(e)) from e
    _write_cube(_imported_dir() / key / f"{source.stem}.cube", _cube_lines(cube.splitlines(keepends=True), 1.0))
    return key


import_lut = import_cube


def import_folder(folder: str | Path, limit: int = 500) -> dict:
    """Nhập mọi LUT .cube / .3dl trong thư mục (kể cả thư mục con). Trả {'imported': [(key, tên)], 'errors': [(file, lỗi)]}."""
    from .lut_import import EXTS
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in EXTS)[:limit]
    out = {"imported": [], "errors": []}
    for p in files:
        try:
            key = import_cube(p)
            out["imported"].append((key, label(key)))
        except (OSError, ValueError) as e:
            out["errors"].append((str(p.relative_to(folder)), str(e)))
    return out


def premiere_lut_dirs() -> list[Path]:
    """Thư mục LUT của Premiere Pro / Adobe trên máy (nếu có) — để lấy LUT bạn đã dùng trong Premiere."""
    import glob
    import os
    cands = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        cands.append(Path(appdata) / "Adobe" / "Common" / "LUTs")
    for base in (os.environ.get("ProgramFiles"), "C:/Program Files"):
        if base:
            cands += [Path(p) for p in glob.glob(str(Path(base) / "Adobe" / "Adobe Premiere Pro*" / "Lumetri" / "LUTs"))]
    cands.append(Path.home() / "Library" / "Application Support" / "Adobe" / "Common" / "LUTs")
    seen, out = set(), []
    for c in cands:
        if c.is_dir() and str(c).lower() not in seen:
            seen.add(str(c).lower())
            out.append(c)
    return out


def _clamp(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _hue(r, g, b):
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d < 1e-6:
        return 0.0, 0.0
    if mx == r:
        h = ((g - b) / d) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60.0, d / (mx + 1e-6)


def _band(h, center, width=40.0):
    d = abs((h - center + 180) % 360 - 180)
    return max(0.0, 1.0 - d / width)


def apply(rc: dict, r: float, g: float, b: float) -> tuple[float, float, float]:
    """Công thức màu cho 1 điểm (giá trị 0–1, không gian sRGB)."""
    ex = rc.get("exposure", 0.0)
    r, g, b = r * (1 + ex) + ex * 0.15, g * (1 + ex) + ex * 0.15, b * (1 + ex) + ex * 0.15
    t, ti = rc.get("temp", 0.0), rc.get("tint", 0.0)
    r, g, b = r * (1 + t), g * (1 - ti * 0.5), b * (1 - t)
    r, b = r * (1 + ti * 0.5), b * (1 + ti * 0.5)
    gm = rc.get("gamma")
    if gm:
        r, g, b = [max(0.0, x) ** (1.0 / gg) for x, gg in zip((r, g, b), gm)]
    # đổi màu theo dải (cây xanh / trời xanh / da)
    h, s = _hue(_clamp(r), _clamp(g), _clamp(b))
    for key, center in (("green", 110.0), ("blue", 210.0)):
        if rc.get(key) and s > 0.05:
            shift, satk = rc[key]
            w = _band(h, center, 50.0)
            if w > 0:
                l = 0.2126 * r + 0.7152 * g + 0.0722 * b
                k = 1 + (satk - 1) * w
                r, g, b = l + (r - l) * k, l + (g - l) * k, l + (b - l) * k
                if shift:
                    a = math.radians(shift * w)
                    r, g, b = _rot(r, g, b, a)
    if rc.get("skin") and s > 0.05:
        w = _band(h, 25.0, 30.0)
        if w > 0:                                    # >0: da cam ấm hơn, <0: da sáng trong hơn
            k = rc["skin"] * w
            r, g, b = r + 0.06 * k, g + 0.02 * k, b - 0.05 * k
            if k < 0:
                r, g, b = r - 0.05 * k, g - 0.06 * k, b - 0.07 * k
    l = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if rc.get("bw"):
        r = g = b = l
        sp = rc.get("sepia", 0.0)
        if sp:
            r, g, b = l + 0.10 * sp, l + 0.02 * sp, l - 0.10 * sp
    else:
        sat = rc.get("sat", 1.0)
        vib = rc.get("vib", 0.0)
        cur = max(r, g, b) - min(r, g, b)
        k = sat * (1 + vib * (1 - min(1.0, cur * 2)))
        r, g, b = l + (r - l) * k, l + (g - l) * k, l + (b - l) * k
    # chia tông: bóng tối / vùng sáng
    l = _clamp(0.2126 * r + 0.7152 * g + 0.0722 * b)
    if rc.get("shadow_amt"):
        w = (1 - l) ** 2 * rc["shadow_amt"]
        sc = rc["shadow"]
        r, g, b = r + (sc[0] - 0.5) * w, g + (sc[1] - 0.5) * w, b + (sc[2] - 0.5) * w
    if rc.get("high_amt"):
        w = l ** 2 * rc["high_amt"]
        hc = rc["high"]
        r, g, b = r + (hc[0] - 0.5) * w, g + (hc[1] - 0.5) * w, b + (hc[2] - 0.5) * w
    # đường cong tương phản (chữ S quanh 0,5)
    c = rc.get("contrast", 0.0)
    if c:
        r, g, b = (_s(x, c) for x in (r, g, b))
    gl = rc.get("glow", 0.0)
    if gl:
        r, g, b = (x + gl * x * (1 - x) for x in (r, g, b))
    f = rc.get("fade", 0.0)
    if f:
        r, g, b = (f + x * (1 - f * 1.4) for x in (r, g, b))
    return _clamp(r), _clamp(g), _clamp(b)


def _s(x, c):
    x = _clamp(x)
    s = x * x * (3 - 2 * x)                          # smoothstep
    return x + (s - x) * c * 2 if c > 0 else x + (0.5 - x) * (-c)


def _rot(r, g, b, a):
    """Xoay sắc độ quanh trục xám (giữ độ sáng)."""
    cosA, sinA = math.cos(a), math.sin(a)
    k = 1 / 3.0
    sq = math.sqrt(k)
    m = [[cosA + (1 - cosA) * k, k * (1 - cosA) - sq * sinA, k * (1 - cosA) + sq * sinA],
         [k * (1 - cosA) + sq * sinA, cosA + k * (1 - cosA), k * (1 - cosA) - sq * sinA],
         [k * (1 - cosA) - sq * sinA, k * (1 - cosA) + sq * sinA, cosA + k * (1 - cosA)]]
    return (m[0][0] * r + m[0][1] * g + m[0][2] * b, m[1][0] * r + m[1][1] * g + m[1][2] * b,
            m[2][0] * r + m[2][1] * g + m[2][2] * b)


def cube_text(key: str, strength: float = 1.0, size: int = SIZE) -> str:
    rc = LUTS[key][2]
    k = max(0.0, min(1.0, float(strength)))
    lines = [f'TITLE "KLACUT {key}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    n = size - 1
    for bi in range(size):                           # .cube: R chạy nhanh nhất
        for gi in range(size):
            for ri in range(size):
                r0, g0, b0 = ri / n, gi / n, bi / n
                r1, g1, b1 = apply(rc, r0, g0, b0)
                lines.append(f"{r0 + (r1 - r0) * k:.5f} {g0 + (g1 - g0) * k:.5f} {b0 + (b1 - b0) * k:.5f}")
    return "\n".join(lines) + "\n"


def file_name(key: str, strength: float = 1.0) -> str:
    sig = hashlib.sha1(json.dumps([VERSION, SIZE, LUTS[key][2], round(float(strength), 2)],
                                  sort_keys=True).encode()).hexdigest()[:10]
    return f"{key}_{int(round(float(strength) * 100))}_{sig}.cube"


def cube_path(key: str, strength: float = 1.0) -> Path:
    """File .cube trong bộ đệm (tạo nếu chưa có)."""
    from .util import home_dir
    if key not in LUTS:
        source = _imported_path(key)
        if source is None:
            raise KeyError(f"Không tìm thấy LUT '{key}'. Hãy nhập lại file .cube gốc.")
        percent = round(strength * 100)
        target = home_dir() / "cache" / "luts" / f"{key}_{percent}.cube"
        if not target.is_file():
            with source.open(encoding="ascii") as lines:
                _write_cube(target, _cube_lines(lines, percent / 100))
        return target
    d = home_dir() / "cache" / "luts"
    d.mkdir(parents=True, exist_ok=True)
    p = d / file_name(key, strength)
    if not p.is_file():
        tmp = p.with_suffix(".part")
        tmp.write_text(cube_text(key, strength), encoding="ascii")
        tmp.replace(p)
    return p
