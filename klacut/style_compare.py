"""So KẾT QUẢ timeline với VIDEO THAM CHIẾU bằng SỐ ĐO (học cách làm của skill reanimate: dựng → quay lại →
so từng khung → sửa → lặp đến khi đạt ngưỡng). Nội dung 2 video khác nhau (video của người dùng vs video mẫu) nên
không so từng điểm ảnh; so PHONG CÁCH đo được:
  - nhịp cắt: độ dài cảnh trung bình, số cắt / phút
  - màu từng cặp khung: độ sáng, tương phản, bão hòa, ấm / lạnh, khoảng cách histogram màu (Bhattacharyya)
  - bố cục: mật độ nét (chữ, đồ họa, chi tiết) trên lưới 3×3 -> vùng nào có chữ / đồ họa, độ tương quan bố cục
  - khổ hình
Mỗi mục có ngưỡng ĐẠT, độ lệch và gợi ý công cụ KLACUT để sửa."""
from __future__ import annotations

import math

import numpy as np

SAMPLE_W = 192
GRID = 3

# ngưỡng: (lệch tuyệt đối tối đa) hoặc (tỉ lệ min, max)
TH = {"brightness": 0.08, "contrast": (0.75, 1.33), "saturation": 0.08, "warmth": 0.05, "hist": 0.35,
      "layout": 0.45, "shot_avg": (0.67, 1.5)}
REGION = ["trên-trái", "trên-giữa", "trên-phải", "giữa-trái", "chính giữa", "giữa-phải",
          "dưới-trái", "dưới-giữa", "dưới-phải"]


def load(path, width: int = SAMPLE_W) -> np.ndarray:
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGB")
        h = max(1, round(im.height * width / im.width))
        return np.asarray(im.resize((width, h)), dtype=np.float64) / 255.0


def metrics(rgb: np.ndarray) -> dict:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 1e-6, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
    gy, gx = np.gradient(luma)
    edge = np.hypot(gx, gy)
    h, w = luma.shape
    cells = []
    for i in range(GRID):
        for j in range(GRID):
            c = edge[i * h // GRID:(i + 1) * h // GRID, j * w // GRID:(j + 1) * w // GRID]
            cells.append(float(c.mean()))
    hsv_hist = _hist(rgb, sat, mx)
    bh, bw = h // 8 * 8, w // 8 * 8                   # tỉ lệ ô 8×8 gần như phẳng (so với tương phản cả khung, nên tối /
                                                      # sáng hơn không đổi kết quả): đồ họa / slide cao, cảnh quay thấp
    blocks = luma[:bh, :bw].reshape(bh // 8, 8, bw // 8, 8).std(axis=(1, 3))
    return {"brightness": float(luma.mean()), "contrast": float(luma.std()), "saturation": float(sat.mean()),
            "warmth": float((r - b).mean()), "layout": cells, "hist": hsv_hist,
            "aspect": round(w / h, 3), "flat": float((blocks < 0.1 * max(float(luma.std()), 0.02)).mean()),
            "accent": accent(rgb, sat, mx)}


def accent(rgb, sat, val) -> str | None:
    """Màu nhấn: màu rực (bão hòa > 0,5, sáng > 0,35) chiếm nhiều nhất, dạng #RRGGBB; không có thì None."""
    m = (sat > 0.5) & (val > 0.35)
    if m.sum() < 0.002 * m.size:
        return None
    px = rgb[m]
    mx, mn = px.max(axis=1), px.min(axis=1)
    d = np.maximum(mx - mn, 1e-6)
    r, g, b = px[:, 0], px[:, 1], px[:, 2]
    hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6.0
    bins = np.minimum((hue * 12).astype(int), 11)
    top = np.bincount(bins, minlength=12).argmax()
    c = px[bins == top].mean(axis=0)
    return "#" + "".join(f"{int(round(v * 255)):02X}" for v in c)


GRAPHIC_FLAT = 0.6


def kind(m: dict) -> str:
    return "do_hoa" if m["flat"] >= GRAPHIC_FLAT else "canh_quay"


def _hist(rgb, sat, val, bins=(12, 3, 3)) -> np.ndarray:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = val, rgb.min(axis=2)
    d = np.maximum(mx - mn, 1e-6)
    hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6.0
    hue = np.where(mx - mn < 1e-6, 0.0, hue)
    hst, _ = np.histogramdd(np.stack([hue.ravel(), sat.ravel(), val.ravel()], axis=1), bins=bins,
                            range=((0, 1), (0, 1), (0, 1)))
    return hst.ravel() / max(1.0, hst.sum())


def bhattacharyya(p: np.ndarray, q: np.ndarray) -> float:
    bc = float(np.sum(np.sqrt(p * q)))
    return float(math.sqrt(max(0.0, 1.0 - bc)))


def corr(a, b) -> float:
    a, b = np.asarray(a), np.asarray(b)
    if a.std() < 1e-9 or b.std() < 1e-9:
        return 1.0 if np.allclose(a, b, atol=1e-3) else 0.0
    return float(np.corrcoef(a, b)[0, 1])


def busiest(cells, n=2) -> list[str]:
    order = sorted(range(len(cells)), key=lambda i: -cells[i])
    return [REGION[i] for i in order[:n]]


def video_mismatch(refs: list[dict], outs: list[dict]) -> bool:
    """Quyết định theo CẢ VIDEO (1 khung lẻ dễ nhầm: cảnh quay tường trơn cũng 'phẳng'): mẫu là đồ họa / slide khi
    trung vị độ phẳng ≥ 0,6 và phẳng hơn rõ rệt (≥ 0,15) so với video của bạn."""
    if not refs or not outs:
        return False
    rf = float(np.median([m["flat"] for m in refs]))
    of = float(np.median([m["flat"] for m in outs]))
    return rf >= 0.6 and rf - of >= 0.15


def compare_pair(ref: dict, out: dict, cur: dict | None = None, clip: str | None = None,
                 mismatch: bool | None = None) -> dict:
    """1 cặp khung: trả các mục + ĐẠT / LỆCH / KHÔNG ÁP DỤNG + gợi ý (giá trị ĐÍCH tuyệt đối nếu biết clip_color hiện tại).
    Mẫu là đồ họa / slide (nền phẳng) mà khung của bạn là cảnh quay -> KHÔNG so màu cả khung (ép cảnh quay tối như nền
    slide là sai); chỉ giữ bố cục chữ / đồ họa."""
    items = []
    cur = cur or {}
    target = f"clip_color clip={clip} " if clip else "clip_color "
    if mismatch is None:
        mismatch = kind(ref) != kind(out)
    COLOR = ("brightness", "contrast", "saturation", "warmth", "hist")

    def add(key, name, rv, ov, ok, hint):
        na = mismatch and key in COLOR
        items.append({"muc": name, "key": key, "mau": round(rv, 3), "cua_ban": round(ov, 3),
                      "dat": None if na else bool(ok),
                      "goi_y": ("không áp dụng: mẫu là đồ họa / slide, khung của bạn là cảnh quay — đừng chỉnh màu cả khung "
                                "cho giống nền mẫu") if na else ("" if ok else hint)})
    d = out["brightness"] - ref["brightness"]
    ev = max(-2.0, min(2.0, math.log2(max(ref["brightness"], 0.02) / max(out["brightness"], 0.02)) * 0.7))
    add("brightness", "Độ sáng", ref["brightness"], out["brightness"], abs(d) <= TH["brightness"],
        f"{'giảm' if d > 0 else 'tăng'} sáng: {target}exposure={max(-3.0, min(3.0, float(cur.get('exposure', 0)) + ev)):.2f}")
    ratio = out["contrast"] / max(ref["contrast"], 1e-6)
    want = max(0.0, min(2.0, float(cur.get("contrast", 1)) / max(ratio, 1e-6)))
    add("contrast", "Tương phản", ref["contrast"], out["contrast"], TH["contrast"][0] <= ratio <= TH["contrast"][1],
        f"{'giảm' if ratio > 1 else 'tăng'} tương phản: {target}contrast={want:.2f} (của bạn đang ×{ratio:.2f} so với mẫu)")
    d = out["saturation"] - ref["saturation"]
    want = max(0.0, min(3.0, float(cur.get("saturation", 1)) * (1 - d * 3)))
    add("saturation", "Độ bão hòa", ref["saturation"], out["saturation"], abs(d) <= TH["saturation"],
        f"{'nhạt' if d > 0 else 'đậm'} màu hơn: {target}saturation={want:.2f}")
    d = out["warmth"] - ref["warmth"]
    want = max(-100.0, min(100.0, float(cur.get("temperature", 0)) - d * 400))
    add("warmth", "Ấm / lạnh", ref["warmth"], out["warmth"], abs(d) <= TH["warmth"],
        f"{'lạnh' if d > 0 else 'ấm'} hơn: {target}temperature={want:.0f}")
    hd = bhattacharyya(ref["hist"], out["hist"])
    add("hist", "Bảng màu tổng thể (khoảng cách histogram, 0 = giống)", 0.0, hd, hd <= TH["hist"],
        "thử Bộ lọc LUT / LUT đầu vào gần tông mẫu, rồi chỉnh lại sáng + bão hòa")
    lc = corr(ref["layout"], out["layout"])
    add("layout", f"Bố cục chữ / đồ họa (tương quan; mẫu dày ở {', '.join(busiest(ref['layout']))})",
        1.0, lc, lc >= TH["layout"],
        f"mẫu đặt chữ / đồ họa ở {', '.join(busiest(ref['layout']))}, của bạn ở {', '.join(busiest(out['layout']))} "
        "— dời text / mg / phụ đề (vị trí y) cho khớp")
    return {"items": items, "ok": all(i["dat"] is not False for i in items), "khac_loai": mismatch,
            "loai_mau": "do_hoa" if mismatch else kind(ref), "loai_ban": "canh_quay" if mismatch else kind(out),
            "mau_nhan": ref.get("accent"),
            "vung_chu_mau": busiest(ref["layout"])}


def timeline_cuts(proj: dict) -> list[float]:
    """Mốc chuyển cảnh trên timeline: điểm bắt đầu các clip hình (video / ảnh) trên mọi track hình đang hiện."""
    starts = set()
    for t in proj.get("tracks", []):
        if t.get("kind") != "video" or t.get("hidden"):
            continue
        for c in t.get("clips", []):
            if c.get("media") and c.get("kind") not in ("text", "mg"):
                if float(c.get("start", 0)) > 0.05:
                    starts.add(round(float(c["start"]), 2))
    return sorted(starts)


def compare_pace(ref_facts: dict, cuts: list[float], duration: float) -> dict:
    rd = float(ref_facts.get("duration") or 0)
    r_avg = float(ref_facts.get("shot_avg") or (rd / max(1, int(ref_facts.get("shots") or 1))))
    o_avg = duration / (len(cuts) + 1) if duration > 0 else 0.0
    ratio = o_avg / max(r_avg, 1e-6)
    ok = TH["shot_avg"][0] <= ratio <= TH["shot_avg"][1]
    want = max(1, round(duration / max(r_avg, 0.2)) - 1)
    return {"muc": "Nhịp cắt (độ dài cảnh trung bình, giây)", "key": "shot_avg", "mau": round(r_avg, 2),
            "cua_ban": round(o_avg, 2), "dat": ok,
            "goi_y": "" if ok else (f"{'cắt nhanh hơn' if ratio > 1 else 'để cảnh dài hơn'}: khoảng {want} điểm cắt cho "
                                    f"{duration:.0f} s (hiện {len(cuts)}) — clip_split / cắt bớt đoạn thừa"),
            "cuts_per_min": {"mau": ref_facts.get("cuts_per_min"),
                             "cua_ban": round(len(cuts) * 60 / duration, 1) if duration > 0 else 0}}


def score(rows: list[dict]) -> int:
    """Chỉ tính mục áp dụng được (dat là True / False; None = không áp dụng)."""
    allitems = [i for r in rows for i in r.get("items", [r]) if i.get("dat") is not None]
    return round(100 * sum(bool(i["dat"]) for i in allitems) / max(1, len(allitems)))


ROWS = ["trên", "giữa", "dưới"]


def text_rows(cells, frac: float = 0.6) -> list[int]:
    """Hàng (0 trên, 1 giữa, 2 dưới) có nhiều nét chữ / đồ họa nhất trong khung mẫu (dùng cho mẫu đồ họa / slide)."""
    rows = [sum(cells[r * GRID:(r + 1) * GRID]) for r in range(GRID)]
    top = max(rows) or 1.0
    return [i for i, v in enumerate(rows) if v >= frac * top]


def overlay_item(ref: dict, our_rows: list[int]) -> dict:
    """Mẫu đồ họa vs cảnh quay: so VỊ TRÍ LỚP CHỮ / ĐỒ HỌA của bạn (đọc từ timeline: text, mg, phụ đề) với hàng có chữ
    trong mẫu — không đo nét của cảnh quay (tường, người, phụ đề in sẵn làm sai)."""
    want = text_rows(ref["layout"])
    have = sorted(set(our_rows))
    ok = bool(have) and any(r in want for r in have)
    names = lambda rs: ", ".join(ROWS[r] for r in rs) or "không có"          # noqa: E731
    if not have:
        hint = f"chưa có chữ / đồ họa tại khung này — thêm text_add / mg_add ở vùng {names(want)} (mẫu có chữ ở đó)"
    else:
        hint = f"chữ / đồ họa của bạn ở vùng {names(have)}, mẫu ở vùng {names(want)} — dời (style y) cho khớp"
    return {"muc": "Lớp chữ / đồ họa đúng vùng như mẫu", "key": "layout", "mau": names(want), "cua_ban": names(have),
            "dat": ok, "goi_y": "" if ok else hint}


# ------------------------------------------------------------------ hiệu ứng / chuyển động (mật độ thay đổi hình)
EFFECT_FPS = 5


def motion_events(frames: np.ndarray, fps: float = EFFECT_FPS) -> list[float]:
    """Mốc (giây) có THAY ĐỔI HÌNH rõ trong video mẫu: thẻ / chữ / icon hiện ra, chuyển cảnh, zoom giật…
    frames: (N, h, w) xám 0–1 lấy mẫu đều `fps` khung / giây. Đo theo Ô 8×8 điểm (thẻ nhỏ hiện ra cũng bắt được),
    lấy ô đổi nhiều nhất; chỉ tính ĐỈNH nổi hẳn so với nền chuyển động xung quanh (cảnh quay rung máy không bị đếm)."""
    if len(frames) < 3:
        return []
    d = np.abs(np.diff(frames, axis=0))
    n, h, w = d.shape
    h8, w8 = h // 8 * 8, w // 8 * 8
    cell = d[:, :h8, :w8].reshape(n, h8 // 8, 8, w8 // 8, 8).mean(axis=(2, 4)).reshape(n, -1).max(axis=1)
    out, last = [], -1e9
    for i in range(1, n - 1):
        lo, hi = max(0, i - 5), min(n, i + 6)
        base = float(np.median(cell[lo:hi]))
        if cell[i] >= max(0.08, 2.0 * base) and cell[i] >= cell[i - 1] and cell[i] >= cell[i + 1]:
            t = (i + 1) / fps
            if t - last >= 0.35:
                out.append(round(t, 2))
                last = t
    return out


def timeline_events(proj: dict) -> tuple[list[float], dict]:
    """Mốc hiệu ứng trên timeline: chữ / đồ họa (text, mg, sticker), chuyển cảnh, hiệu ứng hạt / ánh sáng, SFX, cắt cảnh,
    chuyển động máy (Ken Burns / zoom). Trả (mốc, đếm theo loại)."""
    ev, kinds = [], {}

    def add(t, k):
        ev.append(float(t))
        kinds[k] = kinds.get(k, 0) + 1
    base = True
    for tr in proj.get("tracks", []):
        if tr.get("hidden"):
            continue
        for c in tr.get("clips", []):
            k = c.get("kind")
            if k == "mg":
                add(c["start"], "đồ họa " + str((c.get("mg") or {}).get("template", "mg")))
            elif k == "text":
                add(c["start"], "chữ " + str(c.get("anim") or "tĩnh"))
            elif k == "sticker":
                add(c["start"], "sticker")
            elif tr.get("kind") == "video":
                if c.get("trans_in"):
                    add(c["start"], "chuyển cảnh " + str(c["trans_in"].get("kind")))
                elif base and float(c.get("start", 0)) > 0.05:
                    add(c["start"], "cắt cảnh")
                if c.get("fx"):
                    add(c["start"], "hiệu ứng " + str(c["fx"]))
                if c.get("kenburns") or c.get("motion") or (c.get("anim") not in (None, "none", "fade")):
                    add(c["start"], "chuyển động hình")
            elif tr.get("kind") == "audio" and c.get("role") == "sfx":
                add(c["start"], "SFX")
        if tr.get("kind") == "video":
            base = False
    return sorted(ev), kinds


def compare_effects(ref_events: list[float], ref_dur: float, our_events: list[float], our_dur: float,
                    kinds: dict) -> dict:
    r = len(ref_events) * 10.0 / max(ref_dur, 1.0)
    o = len(our_events) * 10.0 / max(our_dur, 1.0)
    groups = {k.split(" ")[0] for k in kinds if k != "cắt cảnh"}       # chữ / đồ họa / chuyển cảnh / SFX / hiệu ứng…
    ok = r < 1.0 or (o >= 0.6 * r and (r < 3.0 or len(groups) >= 3))
    need = max(0, round(0.8 * r * our_dur / 10.0) - len(our_events))
    have = ", ".join(f"{k} ×{v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:6]) or "chưa có"
    few = "" if len(groups) >= 3 else f" Của bạn mới có {len(groups)} loại — mẫu kiểu này cần ≥ 3 loại khác nhau."
    hint = (f"mẫu thay đổi hình ~{r:.1f} lần / 10 s (thẻ, chữ, icon hiện ra, chuyển cảnh…), của bạn {o:.1f}.{few} Thêm "
            f"khoảng {max(need, 3)} hiệu ứng rải đều, NHIỀU LOẠI: mg_add (callout, bullets, icon, highlight_box, typewriter, kinetic, "
            "chapter, progress_bar), transition_add, sfx_auto / sfx_add (whoosh, pop), fx_add, sticker_add. Bám nội dung "
            "lời nói, không chồng lên chữ đã có. Đang có: " + have)
    return {"muc": "Mật độ hiệu ứng (thay đổi hình / 10 giây)", "key": "effects", "mau": round(r, 1),
            "cua_ban": round(o, 1), "dat": ok, "goi_y": "" if ok else hint, "dang_co": kinds}


# ------------------------------------------------------------------ khớp lời nói + không chồng chữ
def overlays(proj: dict) -> list[dict]:
    out = []
    for tr in proj.get("tracks", []):
        if tr.get("hidden"):
            continue
        for c in tr.get("clips", []):
            if c.get("kind") in ("text", "mg"):
                s = float(c["start"])
                out.append({"id": c.get("id"), "start": s, "end": s + float(c.get("duration") or 0),
                            "label": str(c.get("text") or (c.get("mg") or {}).get("template") or "")[:40]})
    return sorted(out, key=lambda x: x["start"])


def speech_sync(ovs: list[dict], caps: list[dict], tol: float = 0.6) -> dict:
    """Chữ / đồ họa nên HIỆN ĐÚNG LÚC câu nói tương ứng bắt đầu (± tol giây). Không có phụ đề -> không đo được."""
    name = "Chữ / đồ họa hiện đúng lúc câu nói"
    if not caps:
        return {"muc": name, "key": "sync", "mau": None, "cua_ban": None, "dat": None,
                "goi_y": "không đo được: chưa có phụ đề — chạy captions_generate trước để căn chữ theo lời nói"}
    if not ovs:
        return {"muc": name, "key": "sync", "mau": None, "cua_ban": None, "dat": None, "goi_y": ""}
    starts = [(float(c["start"]), str(c.get("text", ""))) for c in caps]
    bad = []
    for o in ovs:
        if o["start"] < 0.05:
            continue                                     # chữ mở đầu video
        t, txt = min(starts, key=lambda x: abs(x[0] - o["start"]))
        if abs(t - o["start"]) > tol:
            bad.append(f"{o['id']} «{o['label']}» bắt đầu {o['start']:.1f}s, câu gần nhất {t:.1f}s «{txt[:45]}»")
    n = len([o for o in ovs if o["start"] >= 0.05])
    ok = len(bad) <= max(0, round(0.2 * n))
    return {"muc": name, "key": "sync", "mau": f"lệch ≤ {tol} s", "cua_ban": f"{n - len(bad)}/{n} khớp", "dat": ok,
            "goi_y": "" if ok else ("dời start (text_set / mg_set) về ĐÚNG đầu câu nói CÓ NỘI DUNG KHỚP chữ (đọc phụ đề, "
                                    "không chỉ lấy câu gần nhất); nếu chữ nói việc khác thì sửa chữ cho đúng lời: "
                                    + "; ".join(bad[:8]))}


def clutter(ovs: list[dict], duration: float, max_frac: float = 0.15) -> dict:
    """Thời gian có ≥ 2 lớp chữ / đồ họa cùng lúc (không tính phụ đề) — rối mắt, che cảnh."""
    pts = sorted({x for o in ovs for x in (o["start"], o["end"])})
    both, pairs = 0.0, set()
    for a, b in zip(pts, pts[1:]):
        act = [o for o in ovs if o["start"] <= a and o["end"] >= b]
        if len(act) >= 2:
            both += b - a
            pairs.add(tuple(sorted(o["id"] for o in act[:2])))
    frac = both / max(duration, 1.0)
    ok = frac <= max_frac
    return {"muc": "Không chồng nhiều lớp chữ / đồ họa cùng lúc", "key": "clutter", "mau": f"≤ {int(max_frac * 100)} %",
            "cua_ban": f"{frac * 100:.0f} % thời lượng", "dat": ok,
            "goi_y": "" if ok else ("rút ngắn / dời các cặp đang chồng nhau (mỗi lúc 1 thẻ chính, đồ họa thay cho tiêu đề "
                                    "trong lúc nó hiện): " + ", ".join("+".join(p) for p in sorted(pairs)[:8]))}
