"""Biến đổi CHUNG cho mẫu đồ họa động (clip TEXT kind='mg'): dời / phóng to đều / xoay CẢ KHỐI mẫu, giữ nguyên
hiệu ứng và kiểu dáng của từng mẫu (đợt 2 — chỉnh trực tiếp trên khung Chương trình).

Dữ liệu: clip['mg']['tf'] = {'x': dx/W, 'y': dy/H, 'k': tỷ lệ, 'rot': độ (chiều kim đồng hồ)} — không có = như cũ.
Phép biến đổi (pixel khung): p' = C + R(rot) * k * (p - C) + d, C = tâm khung. Áp lên TỪNG sự kiện ASS mẫu sinh ra:
  - điểm neo \\pos, \\move, \\org, \\clip (chữ nhật) -> biến đổi điểm;
  - cỡ: \\fscx/\\fscy (cả trong \\t) x k, thêm \\fscx/\\fscy = 100k đầu dòng (chữ và hình vẽ \\p cùng co giãn);
    \\bord, \\shad, \\blur x k (libass KHÔNG co viền theo \\fscx — đã đo);
  - xoay: mỗi phần tử xoay quanh CHÍNH điểm neo đã biến đổi (\\org) thêm -rot vào \\frz -> cả khối xoay cứng.
Overlay (gui/text_overlay.py) dùng ĐÚNG công thức này để vẽ lớp mẫu khi kéo -> khớp video xuất."""
from __future__ import annotations

import math
import re

IDENT = {"x": 0.0, "y": 0.0, "k": 1.0, "rot": 0.0}
NOT_EDITABLE = {"flash"}                 # chớp sáng toàn khung: không có gì để kéo
EDGE_TEMPLATES = {"highlight_box", "scribble", "frame"}   # có vùng (x, y tâm; w, h) -> kéo cạnh đổi vùng


def tf_of(spec: dict | None) -> dict:
    t = dict(IDENT)
    for k, v in ((spec or {}).get("tf") or {}).items():
        if k in t and v is not None:
            t[k] = float(v)
    t["k"] = max(0.02, t["k"])
    return t


def is_identity(tf: dict) -> bool:
    return abs(tf["x"]) < 1e-9 and abs(tf["y"]) < 1e-9 and abs(tf["k"] - 1) < 1e-9 and abs(tf["rot"]) < 1e-9


def point(tf: dict, W: int, H: int, x: float, y: float) -> tuple[float, float]:
    cx, cy = W / 2.0, H / 2.0
    a = math.radians(tf["rot"])
    dx, dy = (x - cx) * tf["k"], (y - cy) * tf["k"]
    return (cx + dx * math.cos(a) - dy * math.sin(a) + tf["x"] * W,
            cy + dx * math.sin(a) + dy * math.cos(a) + tf["y"] * H)


def solve_offset(W: int, H: int, base_c: tuple[float, float], new_c: tuple[float, float], k: float, rot: float) -> dict:
    """Tìm d để tâm khối gốc base_c (chưa biến đổi) nằm đúng new_c với tỷ lệ k, góc rot."""
    t0 = {"x": 0.0, "y": 0.0, "k": k, "rot": rot}
    px, py = point(t0, W, H, *base_c)
    return {"x": round((new_c[0] - px) / W, 6), "y": round((new_c[1] - py) / H, 6), "k": round(k, 5),
            "rot": round(((rot + 180.0) % 360.0) - 180.0, 3)}


_TAG = re.compile(r"\\(pos|move|org|clip|fscx|fscy|frz|bord|shad|blur)(\([^()]*\)|-?\d+(?:\.\d+)?)")


def _nums(s: str) -> list[str]:
    return [x.strip() for x in s.strip("()").split(",")]


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v - round(v)) > 1e-6 else str(int(round(v)))


def _unrot(o: tuple[float, float] | None, rot: float, x: float, y: float) -> tuple[float, float]:
    """Điểm q -> R_O^-1(q): libass xoay \\move quanh \\org CỐ ĐỊNH; đặt điểm \\move đã 'xoay ngược' thì sau khi libass
    xoay, điểm neo đi ĐÚNG đường đã biến đổi (chính xác cả lúc đang trượt / nảy)."""
    if o is None or abs(rot) < 1e-9:
        return x, y
    a = math.radians(-rot)
    dx, dy = x - o[0], y - o[1]
    return o[0] + dx * math.cos(a) - dy * math.sin(a), o[1] + dx * math.sin(a) + dy * math.cos(a)


def _block(body: str, tf: dict, W: int, H: int, org: tuple[float, float] | None = None) -> str:
    k, rot = tf["k"], tf["rot"]

    def sub(m):
        name, arg = m.group(1), m.group(2)
        if arg.startswith("("):
            a = _nums(arg)
            try:
                if name == "pos" or name == "org":
                    x, y = point(tf, W, H, float(a[0]), float(a[1]))
                    return f"\\{name}({_fmt(x)},{_fmt(y)})"
                if name == "move" and len(a) >= 4:
                    x1, y1 = _unrot(org, rot, *point(tf, W, H, float(a[0]), float(a[1])))
                    x2, y2 = _unrot(org, rot, *point(tf, W, H, float(a[2]), float(a[3])))
                    rest = "," + ",".join(a[4:]) if len(a) > 4 else ""
                    return f"\\move({_fmt(x1)},{_fmt(y1)},{_fmt(x2)},{_fmt(y2)}{rest})"
                if name == "clip" and len(a) == 4:
                    pts = [point(tf, W, H, float(a[i]), float(a[j])) for i, j in ((0, 1), (2, 1), (2, 3), (0, 3))]
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    return f"\\clip({_fmt(min(xs))},{_fmt(min(ys))},{_fmt(max(xs))},{_fmt(max(ys))})"
            except ValueError:
                return m.group(0)
            return m.group(0)
        v = float(arg)
        if name in ("fscx", "fscy", "bord", "shad", "blur"):
            return f"\\{name}{_fmt(v * k)}"
        if name == "frz":
            return f"\\frz{_fmt(v - rot)}"
        return m.group(0)
    return _TAG.sub(sub, body)


def _anchor(text: str) -> tuple[float, float] | None:
    """Điểm neo để xoay: \\pos, hoặc ĐIỂM CUỐI của \\move (trạng thái đứng yên — lúc người xem nhìn rõ nhất)."""
    m = re.search(r"\\pos\(([^,()]+),([^,()]+)\)", text) or re.search(r"\\move\([^,()]+,[^,()]+,([^,()]+),([^,()]+)", text)
    if not m:
        return None
    try:
        return float(m.group(1)), float(m.group(2))
    except ValueError:
        return None


def apply(lines: list[str], tf: dict, W: int, H: int) -> list[str]:
    """Áp phép biến đổi lên các dòng 'Dialogue' của 1 mẫu. tf đơn vị = trả nguyên văn (dự án cũ không đổi)."""
    if is_identity(tf):
        return lines
    out = []
    for line in lines:
        parts = line.split(",", 9)
        if len(parts) < 10 or not line.startswith("Dialogue"):
            out.append(line)
            continue
        text = parts[9]
        anc = _anchor(text)
        org_in = "\\org(" in text
        pre = f"\\fscx{_fmt(100 * tf['k'])}\\fscy{_fmt(100 * tf['k'])}"
        org = None
        if abs(tf["rot"]) > 1e-9:
            pre += f"\\frz{_fmt(-tf['rot'])}"
            if org_in:
                m0 = re.search(r"\\org\(([^,()]+),([^,()]+)\)", text)
                org = point(tf, W, H, float(m0.group(1)), float(m0.group(2))) if m0 else None
            elif anc is not None:
                org = point(tf, W, H, *anc)
                pre += f"\\org({_fmt(org[0])},{_fmt(org[1])})"
        new = re.sub(r"\{([^{}]*)\}", lambda m: "{" + _block(m.group(1), tf, W, H, org) + "}", text)
        new = ("{" + pre + new[1:]) if new.startswith("{") else ("{" + pre + "}" + new)
        out.append(",".join(parts[:9]) + "," + new)
    return out


def layer_shift(lines: list[str], z: int) -> list[str]:
    """Thứ tự lớp (đưa lên / xuống) cho mẫu: cộng 10*z vào Layer của mọi sự kiện mẫu."""
    if not z:
        return lines
    out = []
    for line in lines:
        m = re.match(r"Dialogue: (\d+),", line)
        out.append(f"Dialogue: {int(m.group(1)) + 10 * int(z)}," + line[m.end():] if m else line)
    return out
