"""Đọc LUT ngoài kiểu Premiere / DaVinci: .cube 3D, .cube 1D, .cube 1D+3D (shaper của DaVinci Resolve), .3dl
(Autodesk / Lustre / Flame). Mọi loại được quy về MỘT LUT 3D chuẩn (.cube, R chạy nhanh nhất) để bộ dựng FFmpeg
(lut3d) dùng chung cho xem trước và xuất. LUT 3D thuần giữ nguyên lưới gốc; 1D / shaper / .3dl được nướng (bake)
sang lưới 3D (1D: 33³; shaper: theo cỡ 3D gốc)."""
from __future__ import annotations

import math

import numpy as np

EXTS = (".cube", ".3dl")
BAKE_1D = 33
MAX_3D = 256


class LutError(ValueError):
    pass


def _floats(parts, n, what):
    try:
        v = [float(x) for x in parts]
    except ValueError as e:
        raise LutError(f"{what} không phải số") from e
    if len(v) != n or not all(map(math.isfinite, v)):
        raise LutError(f"{what} không hợp lệ")
    return v


def parse_cube(text: str) -> dict:
    """{'n1','n3','lo1','hi1','lo3','hi3','t1' (n1,3) | None,'t3' (n3^3,3) | None}"""
    n1 = n3 = 0
    lo1, hi1 = [0.0] * 3, [1.0] * 3
    lo3, hi3 = [0.0] * 3, [1.0] * 3
    dmin = dmax = None
    rows = []
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split()
        if not parts:
            continue
        tag = parts[0]
        if tag[0].isalpha() and not rows:
            up = tag.upper()
            if up == "TITLE":
                continue
            if up == "LUT_1D_SIZE":
                n1 = int(_floats(parts[1:], 1, "LUT_1D_SIZE")[0])
            elif up == "LUT_3D_SIZE":
                n3 = int(_floats(parts[1:], 1, "LUT_3D_SIZE")[0])
            elif up == "LUT_1D_INPUT_RANGE":
                a, b = _floats(parts[1:], 2, "LUT_1D_INPUT_RANGE")
                lo1, hi1 = [a] * 3, [b] * 3
            elif up == "LUT_3D_INPUT_RANGE":
                a, b = _floats(parts[1:], 2, "LUT_3D_INPUT_RANGE")
                lo3, hi3 = [a] * 3, [b] * 3
            elif up == "DOMAIN_MIN":
                dmin = _floats(parts[1:], 3, "DOMAIN_MIN")
            elif up == "DOMAIN_MAX":
                dmax = _floats(parts[1:], 3, "DOMAIN_MAX")
            else:
                raise LutError(f"Dòng '{tag}' chưa hỗ trợ trong file .cube")
            continue
        rows.append(_floats(parts, 3, "Dòng màu RGB"))
    if not n1 and not n3:
        raise LutError("File .cube thiếu LUT_1D_SIZE / LUT_3D_SIZE")
    if n1 and not 2 <= n1 <= 65536:
        raise LutError("LUT_1D_SIZE phải từ 2 đến 65536")
    if n3 and not 2 <= n3 <= MAX_3D:
        raise LutError(f"LUT_3D_SIZE phải từ 2 đến {MAX_3D}")
    # DOMAIN_MIN/MAX (chuẩn Adobe) áp cho LUT duy nhất trong file
    if dmin is not None or dmax is not None:
        if n1 and not n3:
            lo1, hi1 = dmin or lo1, dmax or hi1
        else:
            lo3, hi3 = dmin or lo3, dmax or hi3
    for lo, hi in ((lo1, hi1), (lo3, hi3)):
        if any(a >= b for a, b in zip(lo, hi)):
            raise LutError("Miền đầu vào LUT không hợp lệ")
    need = n1 + n3 ** 3
    if len(rows) != need:
        raise LutError(f"Số dòng RGB ({len(rows)}) không khớp kích thước LUT (cần {need})")
    arr = np.asarray(rows, dtype=np.float64)
    return {"n1": n1, "n3": n3, "lo1": lo1, "hi1": hi1, "lo3": lo3, "hi3": hi3,
            "t1": arr[:n1] if n1 else None, "t3": arr[n1:] if n3 else None}


def parse_3dl(text: str) -> dict:
    """.3dl: dòng đầu = các mốc lưới đầu vào (vd 0 64 … 1023), sau đó N³ dòng số nguyên, B chạy nhanh nhất."""
    mesh = None
    out_bits = None
    rows = []
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split()
        if not parts:
            continue
        if parts[0].lower() in ("3dmesh", "mesh"):
            if len(parts) >= 3 and parts[0].lower() == "mesh":
                try:
                    out_bits = int(parts[2])
                except ValueError:
                    pass
            continue
        if parts[0].lower().startswith("lut"):
            continue
        try:
            nums = [float(x) for x in parts]
        except ValueError as e:
            raise LutError("File .3dl có dòng không phải số") from e
        if mesh is None and len(nums) != 3:
            mesh = nums
            continue
        if len(nums) != 3:
            raise LutError("Dòng màu trong .3dl phải có 3 số")
        rows.append(nums)
    if not mesh or len(mesh) < 2:
        raise LutError("File .3dl thiếu dòng lưới đầu vào")
    n = len(mesh)
    if n > MAX_3D or len(rows) != n ** 3:
        raise LutError(f"Số dòng màu ({len(rows)}) không khớp lưới {n}³")
    arr = np.asarray(rows, dtype=np.float64)
    top = float(arr.max()) if arr.size else 1.0
    if out_bits:
        scale = float(2 ** out_bits - 1)
    else:
        scale = next((s for s in (1023.0, 4095.0, 65535.0) if top <= s), max(top, 1.0))
    arr = arr / scale
    # thứ tự file: R chậm nhất, B nhanh nhất -> [r][g][b]; .cube cần R nhanh nhất -> [b][g][r]
    cube = arr.reshape(n, n, n, 3).transpose(2, 1, 0, 3).reshape(-1, 3)
    return {"n1": 0, "n3": n, "lo1": [0.0] * 3, "hi1": [1.0] * 3, "lo3": [0.0] * 3, "hi3": [1.0] * 3,
            "t1": None, "t3": cube}


def _apply_1d(t1: np.ndarray, lo, hi, x: np.ndarray) -> np.ndarray:
    n = len(t1)
    out = np.empty_like(x)
    for c in range(3):
        grid = np.linspace(lo[c], hi[c], n)
        out[:, c] = np.interp(x[:, c], grid, t1[:, c])
    return out


def _apply_3d(t3: np.ndarray, n: int, lo, hi, x: np.ndarray) -> np.ndarray:
    lut = t3.reshape(n, n, n, 3)                         # [b][g][r]
    lo, hi = np.asarray(lo), np.asarray(hi)
    p = np.clip((x - lo) / (hi - lo), 0.0, 1.0) * (n - 1)
    i0 = np.clip(np.floor(p).astype(int), 0, n - 2)
    f = p - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
    out = 0.0
    for db, wb in ((0, 1 - fb), (1, fb)):
        for dg, wg in ((0, 1 - fg), (1, fg)):
            for dr, wr in ((0, 1 - fr), (1, fr)):
                out = out + lut[b0 + db, g0 + dg, r0 + dr] * (wb * wg * wr)
    return out


def _grid(n: int, lo, hi) -> np.ndarray:
    """Điểm lưới 3D theo thứ tự .cube (R nhanh nhất)."""
    axes = [np.linspace(lo[c], hi[c], n) for c in range(3)]
    b, g, r = np.meshgrid(axes[2], axes[1], axes[0], indexing="ij")
    return np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)


def to_cube_text(d: dict, title: str = "") -> tuple[str, str]:
    """Trả (nội dung .cube 3D chuẩn, mô tả loại LUT)."""
    if d["n3"] and not d["n1"]:
        n, lo, hi, table = d["n3"], d["lo3"], d["hi3"], d["t3"]
        kind = "LUT 3D"
    elif d["n1"] and not d["n3"]:
        n, lo, hi = BAKE_1D, d["lo1"], d["hi1"]
        table = _apply_1d(d["t1"], d["lo1"], d["hi1"], _grid(n, lo, hi))
        kind = "LUT 1D (đã đổi sang 3D)"
    else:
        n, lo, hi = d["n3"], d["lo1"], d["hi1"]
        shaped = _apply_1d(d["t1"], d["lo1"], d["hi1"], _grid(n, lo, hi))
        table = _apply_3d(d["t3"], d["n3"], d["lo3"], d["hi3"], shaped)
        kind = "LUT 1D + 3D (shaper, đã gộp)"
    if not np.all(np.isfinite(table)):
        raise LutError("LUT có giá trị không hợp lệ")
    head = [f'TITLE "{title}"'] if title else []
    head += [f"LUT_3D_SIZE {n}", "DOMAIN_MIN " + " ".join(f"{v:.10g}" for v in lo),
             "DOMAIN_MAX " + " ".join(f"{v:.10g}" for v in hi)]
    body = "\n".join(f"{a:.8g} {b:.8g} {c:.8g}" for a, b, c in table)
    return "\n".join(head) + "\n" + body + "\n", kind


def convert(text: str, suffix: str, title: str = "") -> tuple[str, str]:
    suffix = suffix.lower()
    if suffix == ".cube":
        return to_cube_text(parse_cube(text), title)
    if suffix == ".3dl":
        return to_cube_text(parse_3dl(text), title)
    raise LutError("Chỉ nhận LUT .cube hoặc .3dl (file .look chỉ dùng được trong Premiere).")
