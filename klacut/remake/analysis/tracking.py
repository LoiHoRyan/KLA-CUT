"""Bám theo vị trí: (1) người/vật thể COCO giữa các khung bằng IoU; (2) vùng sản phẩm khoanh tay bằng NCC.

Toàn bộ numpy, chạy CPU, trên ảnh xám nhỏ — nhẹ, không cần GPU.
"""
from __future__ import annotations

import numpy as np


def iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def overlap_ratio(a, b) -> float:
    """Phần diện tích của a bị b che (0..1)."""
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area = (a[2] - a[0]) * (a[3] - a[1])
    return inter / area if area > 0 else 0.0


class IoUTracker:
    """Ghép khung theo IoU tham lam, cùng lớp. Mất dấu quá max_gap mẫu -> kết thúc track."""

    def __init__(self, iou_thr: float = 0.3, max_gap: int = 3, prefix: str = "T"):
        self.iou_thr, self.max_gap, self.prefix = iou_thr, max_gap, prefix
        self.tracks: list[dict] = []
        self._n = 0

    def update(self, idx: int, t: float, dets: list[dict]) -> None:
        live = [tr for tr in self.tracks if idx - tr["_last_idx"] <= self.max_gap]
        pairs = []
        for di, d in enumerate(dets):
            for tr in live:
                if tr["label"] == d["label"]:
                    v = iou(tr["_last_box"], d["box"])
                    if v >= self.iou_thr:
                        pairs.append((v, di, tr))
        used_d, used_t = set(), set()
        for v, di, tr in sorted(pairs, key=lambda x: -x[0]):
            if di in used_d or id(tr) in used_t:
                continue
            used_d.add(di)
            used_t.add(id(tr))
            self._add(tr, idx, t, dets[di])
        for di, d in enumerate(dets):
            if di not in used_d:
                self._n += 1
                tr = {"id": f"{self.prefix}{self._n}", "label": d["label"], "cls": d["cls"], "points": [],
                      "_last_idx": idx, "_last_box": d["box"]}
                self._add(tr, idx, t, d)
                self.tracks.append(tr)

    @staticmethod
    def _add(tr, idx, t, d):
        if tr["points"] and idx - tr["_last_idx"] > 1:
            tr.setdefault("gaps", []).append([tr["points"][-1]["t"], t])
        tr["points"].append({"t": t, "box": d["box"], "score": d["score"]})
        tr["_last_idx"], tr["_last_box"] = idx, d["box"]

    def result(self, min_points: int = 2) -> list[dict]:
        out = []
        for tr in self.tracks:
            if len(tr["points"]) < min_points:
                continue
            d = {k: v for k, v in tr.items() if not k.startswith("_")}
            d["start"], d["end"] = tr["points"][0]["t"], tr["points"][-1]["t"]
            d["mean_score"] = round(float(np.mean([p["score"] for p in tr["points"]])), 3)
            d.setdefault("gaps", [])
            out.append(d)
        return out


# ---------------------------------------------------------------- bám vùng khoanh tay (NCC)
def _integral(a: np.ndarray) -> np.ndarray:
    s = np.zeros((a.shape[0] + 1, a.shape[1] + 1), np.float64)
    s[1:, 1:] = a.cumsum(0).cumsum(1)
    return s


def ncc_match(search: np.ndarray, tmpl: np.ndarray) -> tuple[int, int, float]:
    """Vị trí (y, x) góc trên-trái khớp nhất của tmpl trong search + điểm NCC (-1..1). FFT + ảnh tích phân."""
    H, W = search.shape
    h, w = tmpl.shape
    if h > H or w > W or h < 4 or w < 4:
        return 0, 0, -1.0
    t = tmpl.astype(np.float64) - tmpl.mean()
    tn = np.sqrt((t * t).sum())
    if tn < 1e-6:
        return 0, 0, -1.0
    s = search.astype(np.float64)
    fh, fw = H + h, W + w
    corr = np.fft.irfft2(np.fft.rfft2(s, (fh, fw)) * np.conj(np.fft.rfft2(t, (fh, fw))), (fh, fw))
    corr = corr[:H - h + 1, :W - w + 1]
    i1, i2 = _integral(s), _integral(s * s)
    def box(ii):
        return ii[h:, w:] - ii[:-h, w:] - ii[h:, :-w] + ii[:-h, :-w]
    n = h * w
    ssum, ssq = box(i1)[:H - h + 1, :W - w + 1], box(i2)[:H - h + 1, :W - w + 1]
    var = np.clip(ssq - ssum * ssum / n, 1e-6, None)
    score = corr / (np.sqrt(var) * tn)
    y, x = np.unravel_index(int(np.argmax(score)), score.shape)
    return int(y), int(x), float(score[y, x])


def _resize(g: np.ndarray, w: int, h: int) -> np.ndarray:
    from PIL import Image
    return np.asarray(Image.fromarray(g).resize((max(1, w), max(1, h)), Image.BILINEAR))


def track_roi(frames: list[tuple[float, np.ndarray]], t0: float, box: list[float], lost_thr: float = 0.5,
              scales=(0.94, 1.0, 1.06), search_mul: float = 2.2, reacquire_thr: float = 0.62,
              directions=("forward", "backward"), checkpoint=None, anchor_scale=False) -> list[dict]:
    """frames: [(t, gray HxW uint8)] của MỘT cảnh. box: [x1,y1,x2,y2] px ảnh xám, tại thời điểm gần t0.
    Bám xuôi + ngược từ khung gần t0. Trả [{'t','box','score','state': tracked|lost}] theo thứ tự thời gian."""
    if not frames:
        return []
    k0 = int(np.argmin([abs(t - t0) for t, _ in frames]))
    H, W = frames[k0][1].shape
    x1, y1, x2, y2 = [float(v) for v in box]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(W, x2), min(H, y2)
    if x2 - x1 < 6 or y2 - y1 < 6:
        raise ValueError("Vùng chọn quá nhỏ")
    base = frames[k0][1][int(y1):int(y2), int(x1):int(x2)].astype(np.float32)
    res = {k0: {"t": frames[k0][0], "box": [x1, y1, x2, y2], "score": 1.0, "state": "tracked"}}

    def run(order):
        tmpl = base.copy()
        cur = [x1, y1, x2, y2]
        lost = False
        last_match = k0
        velocity = (0.0, 0.0)
        for k in order:
            if checkpoint is not None:
                checkpoint(len(res))
            g = frames[k][1]
            cw, ch = cur[2] - cur[0], cur[3] - cur[1]
            cx, cy = (cur[0] + cur[2]) / 2, (cur[1] + cur[3]) / 2
            if anchor_scale:
                steps = min(abs(k - last_match), 6)
                cx = min(W - 1, max(0, cx + velocity[0] * steps))
                cy = min(H - 1, max(0, cy + velocity[1] * steps))
                cw, ch = x2 - x1, y2 - y1
            best = (-2.0, None, None)
            best_rank = -float("inf")
            mul = search_mul * (1.6 if lost else 1.0)       # mất dấu -> tìm rộng hơn
            for sc in scales:
                tw, th = int(round(cw * sc)), int(round(ch * sc))
                if tw < 6 or th < 6 or tw > W or th > H:
                    continue
                sx1 = int(max(0, cx - tw * mul / 2))
                sy1 = int(max(0, cy - th * mul / 2))
                sx2 = int(min(W, cx + tw * mul / 2))
                sy2 = int(min(H, cy + th * mul / 2))
                tm = _resize(tmpl.clip(0, 255).astype(np.uint8), tw, th)
                yy, xx, s = ncc_match(g[sy1:sy2, sx1:sx2], tm)
                rank = s - (0.12 * abs(sc - 1) if anchor_scale else 0)
                if rank > best_rank:
                    best_rank = rank
                    best = (s, [sx1 + xx, sy1 + yy, sx1 + xx + tw, sy1 + yy + th], (tw, th))
            s, nb, _ = best
            if nb is None:
                lost = True
                res[k] = {"t": frames[k][0], "box": [round(v, 1) for v in cur], "score": -1.0, "state": "lost"}
                continue
            state = "tracked" if s >= (reacquire_thr if lost else lost_thr) else "lost"
            lost = state == "lost"
            if state == "tracked":
                if anchor_scale:
                    elapsed = abs(k - last_match)
                    velocity = ((nb[0] + nb[2] - cur[0] - cur[2]) / (2 * elapsed),
                                (nb[1] + nb[3] - cur[1] - cur[3]) / (2 * elapsed))
                    last_match = k
                cur = [float(v) for v in nb]
                if s >= 0.75:                    # cập nhật mẫu chậm để chịu đổi sáng, không trôi
                    patch = g[int(cur[1]):int(cur[3]), int(cur[0]):int(cur[2])]
                    if patch.size:
                        tmpl = 0.85 * _resize(tmpl.clip(0, 255).astype(np.uint8), patch.shape[1], patch.shape[0]
                                              ).astype(np.float32) + 0.15 * patch.astype(np.float32)
                        if anchor_scale:
                            tmpl = 0.8 * _resize(tmpl.astype(np.uint8), base.shape[1], base.shape[0]) + 0.2 * base
            res[k] = {"t": frames[k][0], "box": [round(v, 1) for v in cur],
                      "score": round(float(s), 3), "state": state}
    if "forward" in directions:
        run(range(k0 + 1, len(frames)))
    if "backward" in directions:
        run(range(k0 - 1, -1, -1))
    return [res[k] for k in sorted(res)]


# ---------------------------------------------------------------- chuyển động toàn khung
def phase_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    """Dịch chuyển toàn cục (dx, dy) px từ a sang b bằng phase correlation + độ tin (đỉnh)."""
    a = a.astype(np.float32) - a.mean()
    b = b.astype(np.float32) - b.mean()
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1])).astype(np.float32)
    fa, fb = np.fft.rfft2(a * win), np.fft.rfft2(b * win)
    r = fb * np.conj(fa)
    r /= np.abs(r) + 1e-6
    c = np.fft.irfft2(r, a.shape)
    y, x = np.unravel_index(int(np.argmax(c)), c.shape)
    peak = float(c[y, x])
    if y > a.shape[0] // 2:
        y -= a.shape[0]
    if x > a.shape[1] // 2:
        x -= a.shape[1]
    return float(x), float(y), peak


def camera_shift(a: np.ndarray, b: np.ndarray, band: float = 0.22) -> tuple[float, float, float, int]:
    """Ước lượng máy quay di chuyển: phase correlation trên 4 dải viền (trên/dưới/trái/phải).
    Vật thể chạy giữa khung chỉ làm lệch 1-2 dải -> lấy trung vị các dải đồng thuận. -> (dx, dy, độ tin, số dải dùng)"""
    H, W = a.shape
    bh, bw = max(8, int(H * band)), max(8, int(W * band))
    regions = [(slice(0, bh), slice(0, W)), (slice(H - bh, H), slice(0, W)),
               (slice(0, H), slice(0, bw)), (slice(0, H), slice(W - bw, W))]
    shifts = []
    for ry, rx in regions:
        ra, rb = a[ry, rx], b[ry, rx]
        if ra.std() < 3 or rb.std() < 3:          # vùng phẳng (tường trơn) -> không đo được
            continue
        dx, dy, pk = phase_shift(ra, rb)
        if pk > 0.08:
            shifts.append((dx, dy))
    if len(shifts) < 2:
        return 0.0, 0.0, 0.0, len(shifts)
    s = np.array(shifts)
    med = np.median(s, 0)
    agree = int((np.abs(s - med).max(1) <= 1.5).sum())
    if agree < max(2, int(np.ceil(len(shifts) * 0.6))):
        return 0.0, 0.0, 0.0, len(shifts)          # các dải không đồng thuận -> vật thể chạy, không phải máy quay
    return float(med[0]), float(med[1]), agree / len(shifts), len(shifts)
