"""Font cho phụ đề / chữ: dùng font ĐÃ CÀI trên máy (C:\\Windows\\Fonts, font cài riêng cho người dùng) hoặc font
người dùng chép vào ~/.klacut/fonts. Không tải gì từ mạng, không kèm file font vào phần mềm.

- FONT_CHOICES: tên logic (vd. "gilroy_black") -> danh sách tên file ứng viên + font dự phòng có sẵn của Windows.
- resolve(name): trả {"name": tên dùng trong ASS (\\fn), "path": file font hoặc None, "label", "found"}.
  Tên ASS = tên đầy đủ của file (duy nhất cho từng độ đậm) nên libass chọn ĐÚNG file.
- stage(dir, ass_text): chép các font mà file ASS dùng vào <dir>/fonts để ffmpeg nạp bằng fontsdir=fonts
  (font cài riêng cho người dùng Windows không phải lúc nào libass cũng tự thấy)."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import struct
import sys
from pathlib import Path

# tên logic: (nhãn, [mẫu tên file theo thứ tự ưu tiên], font dự phòng của Windows)
FONT_CHOICES: dict[str, tuple[str, list[str], str]] = {
    "gilroy_black": ("SVN-Gilroy Black", ["SVN-Gilroy Black.otf", "SVN-Gilroy Heavy.otf", "SVN-Gilroy XBold.otf"],
                     "Arial Black"),
    "gilroy_xbold": ("SVN-Gilroy XBold", ["SVN-Gilroy XBold.otf", "SVN-Gilroy Bold.otf"], "Arial Black"),
    "gilroy_bold": ("SVN-Gilroy Bold", ["SVN-Gilroy Bold.otf", "SVN-Gilroy SemiBold.otf"], "Arial"),
    "gilroy_medium": ("SVN-Gilroy Medium", ["SVN-Gilroy Medium.otf", "SVN-Gilroy Regular.otf",
                                            "MTD Gilroy Medium.ttf"], "Arial"),
    "montserrat_black": ("Montserrat Black", ["Montserrat-Black.ttf", "*Montserrat Black.ttf"], "Arial Black"),
    "montserrat_xbold": ("Montserrat ExtraBold", ["Montserrat-ExtraBold.ttf", "*Montserrat ExtraBold.ttf"],
                         "Arial Black"),
    "montserrat_medium": ("Montserrat Medium", ["Montserrat-Medium.ttf", "*Montserrat Medium.ttf"], "Arial"),
    "inter_black": ("Inter Black", ["Inter_24pt-Black.ttf", "Inter_18pt-Black.ttf", "Inter-Black.ttf"], "Arial Black"),
    "inter_semibold": ("Inter SemiBold", ["Inter_24pt-SemiBold.ttf", "Inter_18pt-SemiBold.ttf", "Inter-SemiBold.ttf"],
                       "Arial"),
    "panton_black": ("iCiel Panton Black", ["iCielPanton-Black.otf", "*IcielPanton-Black.ttf"], "Arial Black"),
    "gotham_ultra": ("Gotham Ultra", ["Gotham-Ultra.otf"], "Arial Black"),
    "oswald_bold": ("Oswald Bold", ["Oswald-Bold.ttf", "*Oswald Bold.ttf"], "Impact"),
    "bebas": ("Bebas Neue", ["BebasNeue-Regular.ttf", "*BEBAS NEUE BOLD.ttf"], "Impact"),
    "bangers": ("Bangers", ["Bangers-Regular.ttf", "*Bangers.ttf"], "Impact"),
    "lobster": ("Lobster", ["SVN-Lobster.ttf", "*SVN-Lobster.ttf", "Lobster-Regular.ttf"], "Arial"),
    "dancing": ("Dancing Script", ["*Dancing Script.ttf", "SVN-Dancing script.ttf"], "Arial"),
    "quicksand_bold": ("Quicksand Bold", ["Quicksand-Bold.ttf", "*Quicksand Bold.ttf"], "Arial"),
    "arial_black": ("Arial Black", ["ariblk.ttf"], "Arial Black"),
    "arial_bold": ("Arial Bold", ["arialbd.ttf"], "Arial"),
    "impact": ("Impact", ["impact.ttf"], "Impact"),
}

EXTS = (".ttf", ".otf")
_LIST: dict[str, list[str]] = {}
_RES: dict[str, dict] = {}
_BY_ASS: dict[str, str] = {}          # tên ASS -> file
_MEASURE: dict[str, object] = {}


def font_dirs() -> list[Path]:
    from .util import home_dir
    out = [home_dir() / "fonts"]
    extra = os.environ.get("KLACUT_FONT_DIRS")
    if extra:
        out += [Path(x) for x in extra.split(os.pathsep) if x]
    la = os.environ.get("LOCALAPPDATA")
    if la:
        out.append(Path(la) / "Microsoft" / "Windows" / "Fonts")
    out.append(Path(os.environ.get("WINDIR") or "C:\\Windows") / "Fonts")
    return [d for d in out if d.is_dir()]


def _listing(d: Path) -> list[str]:
    k = str(d)
    if k not in _LIST:
        try:
            _LIST[k] = [n for n in os.listdir(d) if n.lower().endswith(EXTS)]
        except OSError as e:
            print(f"[fonts] không đọc được {d}: {e}", file=sys.stderr)
            _LIST[k] = []
    return _LIST[k]


def find_file(patterns: list[str]) -> Path | None:
    for pat in patterns:
        pl = pat.lower()
        for d in font_dirs():
            for n in _listing(d):
                if fnmatch.fnmatchcase(n.lower(), pl):
                    return d / n
    return None


def ps_name(path: Path) -> str | None:
    """Tên đầy đủ (nameID 4, không có thì PostScript nameID 6) — đọc thẳng bảng 'name' của file TTF/OTF."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
                return None
            n_tables = struct.unpack(">H", head[4:6])[0]
            off = None
            for _ in range(n_tables):
                tag, _cs, o, _ln = struct.unpack(">4sIII", f.read(16))
                if tag == b"name":
                    off = o
            if off is None:
                return None
            f.seek(off)
            _fmt, count, str_off = struct.unpack(">HHH", f.read(6))
            recs = [struct.unpack(">HHHHHH", f.read(12)) for _ in range(count)]
            best = None
            for pid, eid, lid, nid, ln, o in recs:
                if nid not in (4, 6):
                    continue
                # tên đầy đủ (nameID 4) trước: libass khớp tên đầy đủ với mọi loại font, còn tên PostScript chỉ
                # khớp được với font CFF (.otf)
                rank = (0 if nid == 4 else 10) + (0 if (pid, lid) == (3, 0x409) else 1 if pid == 3 else 2)
                if best is None or rank < best[0]:
                    best = (rank, pid, ln, o)
            if best is None:
                return None
            _r, pid, ln, o = best
            f.seek(off + str_off + o)
            raw = f.read(ln)
            name = raw.decode("utf-16-be" if pid in (0, 3) else "latin-1", errors="ignore").strip("\x00 ")
            return name or None
    except (OSError, struct.error) as e:
        print(f"[fonts] không đọc được tên font {path}: {e}", file=sys.stderr)
        return None


def resolve(name: str | None) -> dict:
    """Tên logic trong FONT_CHOICES -> font đã cài (hoặc dự phòng). Tên khác (vd. 'Arial') giữ nguyên."""
    name = name or "arial_bold"
    if name in _RES:
        return _RES[name]
    if name not in FONT_CHOICES:
        # font chọn từ máy: tên libass đúng cho họ typographic (họ cũ giữ nguyên tên như trước)
        r = {"name": ass_family(name, True, False) or name, "path": None, "label": name, "found": True}
        _RES[name] = r
        return r
    label, pats, fallback = FONT_CHOICES[name]
    p = find_file(pats)
    ps = ps_name(p) if p else None
    if p and ps:
        r = {"name": ps, "path": str(p), "label": label, "found": True}
        _BY_ASS[ps] = str(p)
    else:
        r = {"name": fallback, "path": None, "label": label, "found": False}
    _RES[name] = r
    return r


def ass_name(name: str | None) -> str:
    return resolve(name)["name"]


def available() -> list[tuple[str, str, bool]]:
    """[(khóa, nhãn, đã cài?)] cho ô chọn font."""
    return [(k, v[0], resolve(k)["found"]) for k, v in FONT_CHOICES.items()]


def measure(name: str | None, text: str, size: float) -> float:
    """Bề rộng (px) của text ở cỡ `size` với font thật nếu đọc được, không thì ước lượng."""
    r = resolve(name)
    key = r["path"] or ""
    if key and key not in _MEASURE:
        try:
            from PIL import ImageFont
            _MEASURE[key] = ImageFont.truetype(key, 100)
        except (OSError, ImportError) as e:
            print(f"[fonts] không đo được bằng {key}: {e}", file=sys.stderr)
            _MEASURE[key] = None
    if not key and (name or "") not in FONT_CHOICES and name:
        key = face_path(name, True) or ""            # font chọn từ máy: đo bằng file thật
        if key and key not in _MEASURE:
            try:
                from PIL import ImageFont
                _MEASURE[key] = ImageFont.truetype(key, 100)
            except (OSError, ImportError) as e:
                print(f"[fonts] không đo được bằng {key}: {e}", file=sys.stderr)
                _MEASURE[key] = None
    f = _MEASURE.get(key)
    if f is not None:
        return f.getlength(text) * size / 100.0
    from .motion import tw
    return tw(text, size)


_FN = re.compile(r"\\fn([^\\}]+)")


def stage(d: Path, *ass_texts: str) -> bool:
    """Chép font mà các file ASS dùng (đã resolve) vào <d>/fonts. Trả True nếu có chép."""
    used = set()
    for t in ass_texts:
        used.update(m.strip() for m in _FN.findall(t or ""))
        for line in (t or "").splitlines():
            if line.startswith("Style:"):
                parts = line.split(",")
                if len(parts) > 1:
                    used.add(parts[1].strip())
    files = {_BY_ASS[n] for n in used if n in _BY_ASS}
    for n in used:                                   # font chọn từ máy (ô chọn font của hộp chữ / phụ đề)
        if n and n not in _BY_ASS:
            files.update(files_for(n))
    if not files:
        return False
    fd = Path(d) / "fonts"
    fd.mkdir(exist_ok=True)
    for src in files:
        dst = fd / Path(src).name
        if not dst.exists():
            try:
                shutil.copyfile(src, dst)
            except OSError as e:
                print(f"[fonts] không chép được font {src}: {e}", file=sys.stderr)
    return True


def clear_cache() -> None:
    global _INDEX
    _INDEX = None
    _LIST.clear()
    _RES.clear()
    _BY_ASS.clear()
    _MEASURE.clear()


# ---------------------------------------------------------------- toàn bộ font trên máy (đồng bộ với ô chọn font)
# Ô chọn font (Qt) liệt kê font theo họ (family). libass trong ffmpeg chỉ thấy font Windows hệ thống + font trong
# <tmp>/fonts, nên font cài riêng cho người dùng / font trong ~/.klacut/fonts phải được CHÉP vào đó khi dựng, và
# họ font kiểu "typographic" (vd. 'Montserrat' + nét Black) phải đổi sang tên đầy đủ của đúng file cho libass.
SYS_EXTS = (".ttf", ".otf", ".ttc", ".otc")
STAGE_MAX_FILES = 24
_INDEX: list[dict] | None = None


def _u16(b: bytes, o: int) -> int:
    return struct.unpack(">H", b[o:o + 2])[0]


def _face_at(f, base: int, path: str, idx: int) -> dict | None:
    f.seek(base)
    head = f.read(12)
    if len(head) < 12 or head[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return None
    n_tables = _u16(head, 4)
    tabs = {}
    for _ in range(n_tables):
        tag, _cs, o, ln = struct.unpack(">4sIII", f.read(16))
        tabs[tag] = (o, ln)
    if b"name" not in tabs:
        return None
    o, ln = tabs[b"name"]
    f.seek(o)
    blob = f.read(ln)
    count, str_off = _u16(blob, 2), _u16(blob, 4)
    best: dict[int, tuple[int, str]] = {}
    for i in range(count):
        pid, eid, lid, nid, sl, so = struct.unpack(">HHHHHH", blob[6 + 12 * i:18 + 12 * i])
        if nid not in (1, 2, 4, 16, 17):
            continue
        rank = 0 if (pid, lid) == (3, 0x409) else 1 if pid == 3 else 2 if pid == 0 else 3
        raw = blob[str_off + so:str_off + so + sl]
        s = raw.decode("utf-16-be" if pid in (0, 3) else "latin-1", errors="ignore").strip("\x00 ")
        if s and (nid not in best or rank < best[nid][0]):
            best[nid] = (rank, s)
    nm = {k: v[1] for k, v in best.items()}
    if 1 not in nm:
        return None
    weight, italic = 400, False
    if b"OS/2" in tabs:
        o2, l2 = tabs[b"OS/2"]
        f.seek(o2)
        os2 = f.read(min(l2, 64))
        if len(os2) >= 64:
            weight = _u16(os2, 4) or 400
            italic = bool(_u16(os2, 62) & 1)
    sub = (nm.get(17) or nm.get(2) or "").lower()
    italic = italic or "italic" in sub or "oblique" in sub
    return {"path": path, "index": idx, "family": nm.get(16) or nm[1], "legacy": nm[1],
            "full": nm.get(4) or nm[1], "style": nm.get(17) or nm.get(2) or "", "weight": int(weight),
            "italic": italic}


def read_faces(path: Path | str) -> list[dict]:
    """Các mặt font trong 1 file (.ttc có nhiều mặt) — đọc thẳng bảng 'name' + 'OS/2'."""
    out = []
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if head[:4] in (b"ttcf",):
                n = struct.unpack(">I", head[8:12])[0]
                offs = struct.unpack(f">{n}I", f.read(4 * n))
                for i, o in enumerate(offs):
                    fc = _face_at(f, o, str(path), i)
                    if fc:
                        out.append(fc)
            else:
                fc = _face_at(f, 0, str(path), 0)
                if fc:
                    out.append(fc)
    except (OSError, struct.error, IndexError) as e:
        print(f"[fonts] không đọc được font {path}: {e}", file=sys.stderr)
    return out


def _cache_file() -> Path:
    from .util import home_dir
    return home_dir() / "font_index.json"


def system_index(refresh: bool = False) -> list[dict]:
    """Mọi mặt font đã cài trên máy (font Windows, font cài riêng cho người dùng, ~/.klacut/fonts, KLACUT_FONT_DIRS).
    Lưu đệm theo (đường dẫn, thời gian sửa, dung lượng) để lần sau mở nhanh."""
    global _INDEX
    if _INDEX is not None and not refresh:
        return _INDEX
    import json
    old: dict = {}
    cf = _cache_file()
    if cf.is_file():
        try:
            old = json.loads(cf.read_text(encoding="utf-8")).get("files", {})
        except (OSError, ValueError) as e:
            print(f"[fonts] bỏ qua bộ đệm font hỏng {cf}: {e}", file=sys.stderr)
    files: dict = {}
    faces: list[dict] = []
    for d in font_dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError as e:
            print(f"[fonts] không đọc được {d}: {e}", file=sys.stderr)
            continue
        for n in names:
            if not n.lower().endswith(SYS_EXTS):
                continue
            p = d / n
            try:
                stt = p.stat()
            except OSError:
                continue
            key = str(p)
            sig = [int(stt.st_mtime), int(stt.st_size)]
            ent = old.get(key)
            fl = ent["faces"] if ent and ent.get("sig") == sig else read_faces(p)
            files[key] = {"sig": sig, "faces": fl}
            faces.extend(fl)
    if files != old:
        try:
            cf.parent.mkdir(parents=True, exist_ok=True)
            cf.write_text(json.dumps({"files": files}, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            print(f"[fonts] không ghi được bộ đệm font {cf}: {e}", file=sys.stderr)
    _INDEX = faces
    return faces


def families() -> list[str]:
    """Tên họ font trên máy (để liệt kê trong ô chọn), sắp theo ABC."""
    seen: dict[str, str] = {}
    for fc in system_index():
        for n in (fc["family"], fc["legacy"]):
            if n and not n.startswith("@"):
                seen.setdefault(n.casefold(), n)
    return sorted(seen.values(), key=str.casefold)


def _faces_named(name: str) -> tuple[list[dict], str]:
    """Các mặt khớp tên: theo họ cũ (libass tự khớp được), họ typographic, hoặc tên đầy đủ."""
    k = (name or "").strip().casefold()
    idx = system_index()
    for field in ("legacy", "family", "full"):
        hit = [fc for fc in idx if fc[field].casefold() == k]
        if hit:
            return hit, field
    return [], ""


def pick_face(name: str, bold: bool = False, italic: bool = False) -> dict | None:
    """Mặt font gần nhất với (đậm, nghiêng) yêu cầu trong họ 'name'."""
    faces, _f = _faces_named(name)
    if not faces:
        return None
    want = 700 if bold else 400
    return min(faces, key=lambda fc: (fc["italic"] != bool(italic), abs(fc["weight"] - want),
                                      fc["weight"] < want, fc["full"]))


def ass_family(name: str | None, bold: bool = False, italic: bool = False) -> str | None:
    """Tên dùng cho \\fn của libass. Họ cũ (nameID 1) giữ nguyên (y như trước); họ chỉ có ở dạng typographic
    (vd. 'Montserrat' nét Black, 'SVN-Gilroy') -> tên đầy đủ của đúng file. Không thấy trên máy -> giữ nguyên."""
    if not name:
        return name
    faces, field = _faces_named(name)
    if not faces or field == "legacy":
        return name
    fc = pick_face(name, bold, italic)
    if fc is None:
        return name
    _BY_ASS.setdefault(fc["full"], fc["path"])
    return fc["full"]


def files_for(name: str) -> list[str]:
    """File font cần chép cho tên ASS 'name' (cả họ, để libass chọn đúng nét đậm / nghiêng)."""
    faces, field = _faces_named(name)
    if field == "full":                       # tên đầy đủ: thêm cả họ của nó
        fams = {fc["legacy"].casefold() for fc in faces}
        faces = [fc for fc in system_index() if fc["legacy"].casefold() in fams]
    out: list[str] = []
    for fc in faces:
        if fc["path"] not in out:
            out.append(fc["path"])
    return out[:STAGE_MAX_FILES]


def face_path(name: str | None, bold: bool = True) -> str | None:
    fc = pick_face(name or "", bold, False)
    return fc["path"] if fc else None


def register_qt() -> list[str]:
    """Nạp font trong ~/.klacut/fonts (và KLACUT_FONT_DIRS) cho Qt để ô chọn font + khung Chương trình thấy được
    (font cài vào Windows thì Qt đã tự thấy)."""
    from PySide6.QtGui import QFontDatabase
    from .util import home_dir
    dirs = [home_dir() / "fonts"]
    extra = os.environ.get("KLACUT_FONT_DIRS")
    if extra:
        dirs += [Path(x) for x in extra.split(os.pathsep) if x]
    fams: list[str] = []
    for d in dirs:
        if not d.is_dir():
            continue
        for n in sorted(os.listdir(d)):
            if n.lower().endswith(SYS_EXTS):
                fid = QFontDatabase.addApplicationFont(str(d / n))
                if fid < 0:
                    print(f"[fonts] Qt không nạp được {d / n}", file=sys.stderr)
                    continue
                fams += QFontDatabase.applicationFontFamilies(fid)
    return fams
