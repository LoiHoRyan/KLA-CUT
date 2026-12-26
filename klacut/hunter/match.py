"""Phase B — AI so khớp: ảnh mẫu ↔ ảnh xem trước + khung hình đại diện của video (CLIP trên máy), kết hợp thương hiệu /
chữ (từ tiêu đề, mô tả, kênh), màu sắc -> "Đúng sản phẩm" / "Sản phẩm tương tự" / "Không liên quan".

Điểm tương đồng = cosine CLIP lớn nhất giữa ảnh mẫu (cả ảnh + vùng sản phẩm do Gemini khoanh) và các khung hình
(cả khung + 5 vùng cắt: giữa, 4 góc) (0–100%). Đây là ĐỘ GIỐNG HÌNH ẢNH, không phải
xác suất đúng sản phẩm: phân loại "đúng" cần cả hình giống nhiều LẪN không có dấu hiệu thương hiệu khác.
Kết quả + vector lưu cache (metadata.json + thumbnails/emb/*.npz): lần sau không phân tích lại."""
from __future__ import annotations

import hashlib
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

from . import clip as C
from .library import Product

CLASSES = {"dung": "Đúng sản phẩm", "tuong_tu": "Sản phẩm tương tự", "khong": "Không liên quan"}
# Ngưỡng cosine CLIP ViT-B/16 (ảnh–ảnh). Hiệu chỉnh trên dữ liệu thật Phase B (docs/media-hunter-phase-b-report.md).
T_HI, T_VHI, T_SIM, T_LINE = 0.84, 0.90, 0.70, 0.72
THR = [T_HI, T_VHI, T_SIM, T_LINE]
DUP_COS = 0.965
FRAME_NAMES = ("hqdefault", "hq1", "hq2", "hq3")             # ảnh bìa + 3 khung hình tự động (25/50/75% video)
CROPS = ("full", "c", "tl", "tr", "bl", "br")                # cả khung + giữa 64% + 4 góc 60%
EMB_SCHEME = "crops6-v2"
VERSION = 6


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() + " "


GENERIC = {"san", "pham", "the", "and", "for", "with", "new", "chinh", "hang", "loai", "size", "mau", "vai", "nuoc"}


def brand_terms(analysis: dict) -> tuple[list[str], list[str]]:
    """-> (thương hiệu / chữ của sản phẩm, thương hiệu dễ nhầm). Lấy từ bước nhận diện Gemini."""
    own = []
    for t in [analysis.get("logo") or ""] + re.split(r"[,;/|]", analysis.get("chu_tren_sp") or ""):
        n = norm(t).strip()
        if len(n) >= 3 and n not in GENERIC:
            own.append(n)
    comp = [norm(x).strip() for x in analysis.get("thuong_hieu_de_nham") or [] if len(norm(x).strip()) >= 3]
    comp = [c for c in comp if c not in own]
    return list(dict.fromkeys(own)), list(dict.fromkeys(comp))


VN_WEAK = {"tinh", "khoi", "thien", "nhien", "huong", "dam", "dac", "moi", "sieu", "mot", "tui", "chai", "goi",
           "hop", "thom", "sach", "mem", "dang", "cho", "danh", "cua"}


DESCRIPTOR = re.compile(r"^ (cho|danh cho|dung cho|giup) | nhay cam | dam dac | tre em | em be | cho be | khang khuan | tiet kiem ")


def line_terms(analysis: dict, own: list[str]) -> list[str]:
    """Dòng / phiên bản cụ thể (vd. 'pure', 'tinh khoi') — tách khỏi thương hiệu để phân biệt các dòng cùng hãng.
    Mỗi tên dòng khớp NGUYÊN CỤM (không tách cặp từ: 'lần xả', 'hương gió' quá chung); từ đơn chỉ giữ từ không dấu."""
    src = analysis.get("dong_sp")
    if not src:                                         # dự phòng: chữ trên bao bì bỏ tên thương hiệu
        src = analysis.get("chu_tren_sp") or ""
    parts = re.split(r"[,;/|]| - ", src) if isinstance(src, str) else list(src)
    # công dụng / đối tượng ('cho da nhạy cảm', 'đậm đặc', 'cho bé') là dòng KHÁC hoặc lời quảng cáo, không phải tên phiên bản
    parts = [x for x in parts if not DESCRIPTOR.search(norm(str(x)))]
    brand = set(norm(analysis.get("logo") or "").split())
    out = []
    for part in parts:
        w = [x for x in norm(part).split() if x not in brand]
        if not w:
            continue
        if len(w) <= 4 and (len(w) > 1 or len(w[0]) >= 4):
            out.append(" ".join(w))
        plain = {norm(x).strip() for x in str(part).split() if x.isascii()}
        out += [x for x in w if len(x) >= 4 and x in plain and x not in VN_WEAK and x not in GENERIC]
    return [t for t in dict.fromkeys(out) if t and t not in own and len(t) >= 3]


def text_signals(it: dict, own: list[str], comp: list[str], line: list[str] | None = None) -> dict:
    ck = it.get("check") or {}
    txt = norm(" ".join(str(x) for x in (it.get("title"), ck.get("title"), ck.get("description"), " ".join(ck.get("tags") or []),
                                          it.get("author")) if x))
    has = lambda term: f" {term} " in txt or (len(term) >= 5 and term.replace(" ", "") in txt.replace(" ", ""))  # noqa: E731
    o = [t for t in own if has(t)]
    c = [t for t in comp if has(t)]
    # dòng SP: chỉ xét TIÊU ĐỀ, khớp nguyên cụm (mô tả dài hay có câu chung chung kiểu "chỉ 1 lần xả")
    ttl = norm(" ".join(str(x) for x in (it.get("title"), ck.get("title")) if x))
    ln = [t for t in (line or []) if f" {t} " in ttl]
    # hashtag do người đăng gắn = nhãn rõ ràng: '#ComfortPure', '#comforttinhkhoi', '#tinhkhoi' (từ ≥ 6 chữ)
    raw = " ".join(str(x) for x in (it.get("title"), ck.get("title"), ck.get("description"), " ".join(
        "#" + str(t) for t in ck.get("tags") or [])) if x)
    tags = {norm(h).replace(" ", "") for h in re.findall(r"#([^\s#@]+)", raw)}
    brands = [o.replace(" ", "") for o in own if " " not in o.strip()]
    for t in line or []:
        tt = t.replace(" ", "")
        if t not in ln and (any(b + tt in tags for b in brands) or (len(tt) >= 6 and tt in tags)):
            ln.append(t)
    return {"own": o, "competitor": c, "line": ln, "line_known": bool(line)}


def color_hist(path: str) -> np.ndarray:
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("HSV").resize((96, 96))
        a = np.asarray(im)
    h, s, v = a[..., 0].ravel() // 16, a[..., 1].ravel() // 64, a[..., 2].ravel() // 64
    keep = (a[..., 1].ravel() > 40) & (a[..., 2].ravel() > 40)          # bỏ trắng/đen/xám (nền) -> so màu chủ đạo
    if keep.sum() < 50:
        keep = np.ones_like(keep, bool)
    hist = np.bincount((h * 16 + s * 4 + v)[keep], minlength=256).astype(np.float32)
    return hist / max(hist.sum(), 1.0)


def classify(clip_cos: float, sig: dict) -> tuple[str, list[str]]:
    why = []
    if sig["competitor"] and not sig["own"]:
        why.append("tiêu đề/mô tả nhắc thương hiệu khác: " + ", ".join(sig["competitor"]))
        return ("tuong_tu" if clip_cos >= T_SIM else "khong"), why
    if sig.get("line") and sig["own"] and clip_cos >= T_LINE:
        why.append(f"đúng thương hiệu + đúng dòng ({', '.join(sig['line'][:3])}), hình giống {clip_cos:.0%}")
        return "dung", why
    # cùng hãng có nhiều dòng (biết tên dòng) mà tiêu đề không nhắc đúng dòng -> chỉ "đúng" khi hình gần như y hệt
    need = T_VHI if (sig.get("line_known") and not sig.get("line")) else T_HI
    if clip_cos >= need and (sig["own"] or clip_cos >= T_VHI):
        why.append(f"hình rất giống ({clip_cos:.0%})" + (f" + đúng thương hiệu/chữ: {', '.join(sig['own'])}" if sig["own"] else ""))
        return "dung", why
    if clip_cos >= T_SIM:
        why.append(f"hình khá giống ({clip_cos:.0%})" + ("" if sig["own"] else ", chưa thấy đúng thương hiệu"))
        return "tuong_tu", why
    if sig["own"]:
        why.append(f"đúng thương hiệu trong tiêu đề nhưng hình ít giống ({clip_cos:.0%})")
        return "tuong_tu", why
    why.append(f"hình ít giống ({clip_cos:.0%})")
    return "khong", why


def _get(url: str, dst: Path, timeout: int = 15) -> bool:
    if dst.exists() and dst.stat().st_size > 0:
        return True
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "KLACUT-MediaHunter/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(3 * 1024 * 1024)
    except (urllib.error.URLError, OSError):
        return False
    if len(data) < 1500:                                   # ảnh giữ chỗ / lỗi
        return False
    tmp = dst.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(dst)
    return True


def _is_image(f: Path) -> bool:
    from PIL import Image
    try:
        with Image.open(f) as im:
            im.convert("RGB").load()                  # webp / heic lỗi -> bỏ, không làm hỏng lượt so khớp
        return True
    except Exception:
        f.unlink(missing_ok=True)
        return False


def frames_for(p: Product, it: dict) -> list[str]:
    """Ảnh xem trước + khung hình đại diện KHÔNG cần tải video (YouTube cung cấp sẵn ảnh 25/50/75%)."""
    d = p.dir / "thumbnails" / "frames"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    if it["platform"] == "youtube":
        for n in FRAME_NAMES:
            f = d / f"{it['source_id']}_{n}.jpg"
            if _get(f"https://i.ytimg.com/vi/{it['source_id']}/{n}.jpg", f):
                out.append(str(f))
    elif it["platform"] == "tiktok":                   # TikTok: ảnh bìa tĩnh (bìa gốc, bìa chia sẻ…), không tải video
        urls = list(dict.fromkeys([u for u in [it.get("thumbnail"), *((it.get("check") or {}).get("thumbs") or [])] if u]))
        for i, u in enumerate(urls[:3]):
            f = d / f"tt_{it['source_id']}_{i}.jpg"
            if _get(u, f) and _is_image(f):
                out.append(str(f))
    if not out and it.get("thumbnail"):
        f = d / f"{it['key'].replace(':', '_')}_thumb.jpg"
        if _get(it["thumbnail"], f):
            out.append(str(f))
    return out


def _trim_bars(im):
    """Bỏ viền đen trên/dưới (ảnh bìa YouTube 4:3 chứa video 16:9)."""
    a = np.asarray(im.convert("L"), dtype=np.float32)
    rows = np.where(a.mean(1) > 18)[0]
    cols = np.where(a.mean(0) > 18)[0]
    if len(rows) < a.shape[0] * 0.3 or len(cols) < a.shape[1] * 0.3:
        return im
    return im.crop((int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1))


def frame_crops(path: str) -> list:
    """Khung hình -> 6 ảnh: cả khung, giữa 64%, 4 góc 60% (sản phẩm thường chỉ chiếm 1 phần khung hình)."""
    from PIL import Image
    with Image.open(path) as im:
        im = _trim_bars(im.convert("RGB"))
        im.load()
    w, h = im.size
    cw, ch = int(w * 0.6), int(h * 0.6)
    out = [im, im.crop((int(w * 0.18), int(h * 0.18), int(w * 0.82), int(h * 0.82))),
           im.crop((0, 0, cw, ch)), im.crop((w - cw, 0, w, ch)), im.crop((0, h - ch, cw, h)), im.crop((w - cw, h - ch, w, h))]
    return out


def ref_crops(path: str, box) -> list:
    """Ảnh mẫu -> [cả ảnh, vùng sản phẩm]. box = [ymin,xmin,ymax,xmax] 0-1000 (Gemini); không có -> giữa 64%."""
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.load()
    w, h = im.size
    if box:
        y0, x0, y1, x1 = box
        py, px = (y1 - y0) * 0.08, (x1 - x0) * 0.08
        c = im.crop((int(max(0, x0 - px) * w / 1000), int(max(0, y0 - py) * h / 1000),
                     int(min(1000, x1 + px) * w / 1000), int(min(1000, y1 + py) * h / 1000)))
    else:
        c = im.crop((int(w * 0.18), int(h * 0.18), int(w * 0.82), int(h * 0.82)))
    return [im, c]


def _ref_embeddings(p: Product, enc) -> tuple[np.ndarray, np.ndarray, list[str], str]:
    """-> (vector cả ảnh mẫu, vector vùng sản phẩm, đường dẫn ảnh mẫu, chữ ký)."""
    d = p.load()
    refs = p.reference_paths()
    boxes = list((d.get("analysis") or {}).get("khung_sp") or [])
    boxes += [None] * (len(refs) - len(boxes))
    sig = hashlib.sha1(("|".join(sorted(r["sha256"] for r in d["references"])) + C.MODEL_ID + EMB_SCHEME
                        + repr(boxes)).encode()).hexdigest()[:16]
    f = p.dir / "reference" / f"emb_{sig}.npz"
    if f.exists():
        z = np.load(f)
        return z["full"], z["prod"], refs, sig
    ims = [c for r, b in zip(refs, boxes) for c in ref_crops(r, b)]
    v = enc.embed(ims)
    full, prod = v[0::2], v[1::2]
    np.savez(f, full=full, prod=prod)
    return full, prod, refs, sig


def match(p: Product, keys: list[str] | None = None, force: bool = False, on_progress=None, cancel=None,
          prefer_gpu: bool = True) -> dict:
    """Chấm điểm + phân loại các kết quả (mặc định: mục chưa chấm hoặc chấm theo ảnh mẫu / model cũ)."""
    say = on_progress or (lambda f, m: None)
    d = p.load()
    a = d.get("analysis") or {}
    own, comp = brand_terms(a)
    line = line_terms(a, own)
    items = d["items"]
    keys = keys or list(items)
    t0 = time.perf_counter()
    stats = {"items": 0, "frames": 0, "cached": 0, "no_frames": 0, "device": None, "reason": "", "seconds": 0.0}
    emb_dir = p.dir / "thumbnails" / "emb"
    emb_dir.mkdir(parents=True, exist_ok=True)
    with C.Encoder(prefer_gpu=prefer_gpu) as enc:
        stats["device"], stats["reason"] = enc.device, enc.reason
        RF, RP, refs, rsig = _ref_embeddings(p, enc)
        R = np.concatenate([RF, RP])
        ref_hist = [color_hist(r) for r in refs]
        results = {}
        for i, k in enumerate(keys):
            if cancel is not None and cancel.is_set():
                break
            it = items[k]
            mt = it.get("match") or {}
            if not force and mt.get("ref_sig") == rsig and mt.get("version") == VERSION and mt.get("brand_sig") == [own, comp, line] \
                    and mt.get("thr") == THR:
                stats["cached"] += 1
                continue
            say(i / max(1, len(keys)), f"So khớp {i + 1}/{len(keys)}")
            ef = emb_dir / f"{k.replace(':', '_')}.npz"
            fr = None
            if ef.exists():
                z = np.load(ef, allow_pickle=False)
                if str(z["model"]) == C.MODEL_ID and "scheme" in z.files and str(z["scheme"]) == EMB_SCHEME:
                    V, fr = z["v"], [str(x) for x in z["frames"]]
            if fr is None:
                fr = frames_for(p, it)
                V = enc.embed([c for f in fr for c in frame_crops(f)]) if fr else np.zeros((0, R.shape[1]), np.float32)
                np.savez(ef, v=V, frames=np.array(fr), model=np.array(C.MODEL_ID), scheme=np.array(EMB_SCHEME))
                stats["frames"] += len(fr)
            if not len(fr):
                stats["no_frames"] += 1
                results[k] = {"cls": "khong", "clip": 0.0, "why": ["không lấy được ảnh xem trước / khung hình"]}
                continue
            nc = len(CROPS)
            Vf = V[0::nc]                                       # cả khung
            s_full = Vf @ RF.T                                  # khung × ảnh mẫu (cả ảnh)
            s_prod = V @ RP.T                                   # (khung × vùng cắt) × vùng sản phẩm mẫu
            clip_full, clip_prod = float(s_full.max()), float(s_prod.max())
            best = max(clip_full, clip_prod)
            fi = (int(np.unravel_index(int(s_prod.argmax()), s_prod.shape)[0]) // nc if clip_prod >= clip_full
                  else int(np.unravel_index(int(s_full.argmax()), s_full.shape)[0]))
            col = max(float(np.minimum(color_hist(fr[fi]), h).sum()) for h in ref_hist)
            sig = text_signals(it, own, comp, line)
            cls, why = classify(best, sig)
            results[k] = {"cls": cls, "clip": round(best, 4), "clip_full": round(clip_full, 4),
                          "clip_prod": round(clip_prod, 4), "color": round(col, 3), "own": sig["own"],
                          "line": sig["line"], "competitor": sig["competitor"], "why": why,
                          "best_frame": Path(fr[fi]).name, "frames": len(fr), "mean_vec": Vf.mean(0)}
            stats["items"] += 1
        stats["images_embedded"], stats["embed_seconds"] = enc.images, round(enc.seconds, 2)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    def fn(dd):
        for k, r in results.items():
            mv = r.pop("mean_vec", None)
            dd["items"][k]["match"] = {**r, "ref_sig": rsig, "brand_sig": [own, comp, line], "model": C.MODEL_ID,
                                       "version": VERSION, "thr": THR, "time": now}
            dd["items"][k]["similarity"] = r["clip"]
            dd["items"][k].pop("duplicate_of_visual", None)
            if mv is not None:
                np.save(emb_dir / f"{k.replace(':', '_')}_mean.npy", mv)
        _visual_dedup(dd, emb_dir)
    p.edit(fn)
    stats["seconds"] = round(time.perf_counter() - t0, 1)
    return {"stats": stats, "own_terms": own, "competitor_terms": comp, "line_terms": line,
            "counts": _counts(p.load()), "matched": list(results)}


def _visual_dedup(d: dict, emb_dir: Path) -> None:
    """Video gần như y hệt (đăng lại / cắt lại) -> đánh dấu trùng, giữ bản phân loại tốt hơn / nét hơn / tìm thấy trước."""
    rank = {"dung": 0, "tuong_tu": 1, "khong": 2}
    rows = []
    for k, it in d["items"].items():
        f = emb_dir / f"{k.replace(':', '_')}_mean.npy"
        if f.exists() and it.get("match"):
            v = np.load(f)
            rows.append((k, v / max(np.linalg.norm(v), 1e-9)))
    rows.sort(key=lambda kv: (rank.get(d["items"][kv[0]]["match"]["cls"], 3),
                              -((d["items"][kv[0]].get("height") or 0)), d["items"][kv[0]].get("found_at") or ""))
    kept: list[tuple[str, np.ndarray]] = []
    for k, v in rows:
        dup = next((kk for kk, vv in kept if float(v @ vv) >= DUP_COS), None)
        if dup:
            d["items"][k]["duplicate_of_visual"] = dup
        else:
            kept.append((k, v))


def _counts(d: dict) -> dict:
    c = {k: 0 for k in CLASSES}
    for it in d["items"].values():
        m = it.get("match")
        if m and not it.get("duplicate_of_visual"):
            c[m["cls"]] += 1
    c["trung_hinh"] = sum(1 for it in d["items"].values() if it.get("duplicate_of_visual"))
    return c


# ------------------------------------------------------------------ Phase C2: kiểm tra thêm khung hình (video dễ nhầm)
DEEP_SHEETS = 4                                            # tối đa 4 tấm storyboard (~ 4×(3×3..5×5) khung)


def storyboard_frames(p: Product, it: dict, max_sheets: int = DEEP_SHEETS, ydl_factory=None) -> list[str]:
    """YouTube: khung hình nhỏ rải đều cả video lấy từ 'storyboard' công khai (ảnh ghép xem trước khi tua) — KHÔNG tải video.
    Bắt được sản phẩm chỉ xuất hiện vài giây mà 4 ảnh đại diện bỏ sót. Nền tảng khác: [] (cần tải video)."""
    if it.get("platform") != "youtube":
        return []
    from PIL import Image
    from .sources import _ydl
    with (ydl_factory or _ydl)({}) as y:
        e = y.extract_info(it["url"], download=False)
    sbs = [f for f in e.get("formats") or [] if str(f.get("format_id", "")).startswith("sb") and f.get("fragments")]
    if not sbs:
        return []
    sb = max(sbs, key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))
    rows, cols = int(sb.get("rows") or 1), int(sb.get("columns") or 1)
    frags = sb["fragments"]
    k = min(max_sheets, len(frags))
    pick = sorted({round(i * (len(frags) - 1) / max(1, k - 1)) for i in range(k)})      # rải đều đầu -> cuối video
    d = p.dir / "thumbnails" / "frames"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for si in pick:
        u = frags[si].get("url") or (sb.get("url", "") + frags[si].get("path", ""))
        sheet = d / f"sb_{it['source_id']}_{si}.jpg"
        if not (_get(u, sheet) and _is_image(sheet)):
            continue
        with Image.open(sheet) as im:
            im = im.convert("RGB")
            tw, th = im.width // cols, im.height // rows
            for r in range(rows):
                for c in range(cols):
                    tile = im.crop((c * tw, r * th, (c + 1) * tw, (r + 1) * th))
                    a = np.asarray(tile.convert("L"), dtype=np.float32)
                    if a.mean() < 12 or a.std() < 4:          # khung đen / trống (cuối video, chuyển cảnh)
                        continue
                    f = d / f"sb_{it['source_id']}_{si}_{r}{c}.jpg"
                    if not f.exists():
                        tile.save(f, quality=90)
                    out.append(str(f))
    return out


def deep_candidates(d: dict, limit: int = 10) -> list[str]:
    """Video 'dễ nhầm' đáng xem thêm khung hình: chưa 'Đúng', không nhắc hãng khác, có đúng thương hiệu hoặc hình khá giống."""
    c = []
    for k, it in d["items"].items():
        m = it.get("match") or {}
        if it.get("platform") != "youtube" or m.get("deep") or m.get("cls") == "dung" or it.get("duplicate_of_visual"):
            continue
        if m.get("competitor") and not m.get("own"):
            continue
        if m.get("own") or (m.get("clip") or 0) >= T_SIM - 0.05:
            c.append((-(1 if m.get("line") else 0), -(m.get("clip") or 0), k))
    return [k for *_, k in sorted(c)[:limit]]


def deep_check(p: Product, keys: list[str] | None = None, on_progress=None, cancel=None, prefer_gpu: bool = True,
               ydl_factory=None) -> dict:
    """Chấm lại các video dễ nhầm bằng khung hình storyboard (cả khung + vùng giữa) -> nâng điểm nếu thấy sản phẩm, phân loại
    lại theo CÙNG quy tắc (không nới ngưỡng: thiếu bằng chứng thương hiệu/dòng vẫn không thành 'Đúng')."""
    say = on_progress or (lambda f, m: None)
    d = p.load()
    a = d.get("analysis") or {}
    own, comp = brand_terms(a)
    line = line_terms(a, own)
    keys = keys or deep_candidates(d)
    res, stats = {}, {"items": 0, "frames": 0, "upgraded": 0, "no_storyboard": 0, "errors": []}
    if not keys:
        return {"stats": stats, "results": res}
    with C.Encoder(prefer_gpu=prefer_gpu) as enc:
        RF, RP, refs, rsig = _ref_embeddings(p, enc)
        for i, k in enumerate(keys):
            if cancel is not None and cancel.is_set():
                break
            say(i / len(keys), f"Xem thêm khung hình {i + 1}/{len(keys)}")
            it = d["items"][k]
            try:
                fr = storyboard_frames(p, it, ydl_factory=ydl_factory)
            except Exception as e:
                stats["errors"].append({"key": k, "error": str(e)[:200]})
                continue
            if not fr:
                stats["no_storyboard"] += 1
                res[k] = {"deep": {"frames": 0, "clip": None}}
                continue
            ims = []
            for f in fr:
                from PIL import Image
                with Image.open(f) as im:
                    im = im.convert("RGB")
                    im.load()
                w, h = im.size
                ims += [im, im.crop((int(w * .18), int(h * .18), int(w * .82), int(h * .82)))]
            V = enc.embed(ims)
            best = float(max((V @ RP.T).max(), (V[0::2] @ RF.T).max()))
            fi = int(np.unravel_index(int((V @ RP.T).argmax()), (len(V), len(RP)))[0]) // 2
            m = dict(it.get("match") or {})
            sig = text_signals(it, own, comp, line)
            sig["line_known"] = bool(line)
            new_clip = max(best, m.get("clip") or 0)
            cls, why = classify(new_clip, sig)
            if cls == "dung" and m.get("cls") != "dung" and not sig["own"]:
                cls = "tuong_tu"                          # khung storyboard nhỏ, mờ: chỉ nâng lên 'Đúng' khi có cả thương hiệu
                why = why + ["khung hình nhỏ — cần thêm bằng chứng thương hiệu trong tiêu đề/mô tả mới xếp 'Đúng'"]
            res[k] = {"deep": {"frames": len(fr), "clip": round(best, 4), "best_frame": Path(fr[fi]).name},
                      "cls": cls, "clip": round(new_clip, 4), "why": why + ([f"xem thêm {len(fr)} khung hình: giống nhất {best:.0%}"])}
            stats["items"] += 1
            stats["frames"] += len(fr)
            if cls == "dung" and m.get("cls") != "dung":
                stats["upgraded"] += 1
        stats["device"], stats["embed_seconds"] = enc.device, round(enc.seconds, 2)

    def fn(dd):
        for k, r in res.items():
            mt = dd["items"][k].setdefault("match", {})
            mt.update(r)
            if r.get("clip") is not None:
                dd["items"][k]["similarity"] = r["clip"]
    p.edit(fn)
    return {"stats": stats, "results": res, "counts": _counts(p.load())}
