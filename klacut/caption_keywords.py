"""Phân tầng phụ đề chữ 2 tầng THEO DANH SÁCH TỪ KHÓA (30/11/2026) — chạy hoàn toàn local, không AI, không Whisper.

Từ / cụm từ trong danh sách -> tầng 2 (chữ to, đúng cú pháp *...* đang có); mọi chữ khác -> tầng 1 (chữ nhỏ).
Thẻ không chứa từ khóa -> chỉ tầng 1 (spec "main": [0, 0], hiện trong ô SRT là "**").
KHÔNG đổi: chữ, mốc thời gian, số thẻ / ranh giới thẻ, clip, giọng, mẫu phụ đề (font, màu, hiệu ứng, cỡ, vị trí).
Chỉ ghi lại khóa "cards" của các mục phụ đề. Chạy lại nhiều lần cho cùng kết quả (không sinh thêm dấu *).

Khớp: nguyên từ (không khớp một phần của từ khác), cụm dài trước cụm ngắn, mọi lần xuất hiện. Cụm từ khóa nằm
vắt qua 2 thẻ: không đổi ranh giới thẻ (giữ thời gian), không tô — báo lại trong danh sách "cross"."""
from __future__ import annotations

import json
import re
import unicodedata

from . import caption_cards as CC

STORE_NAME = "caption_keywords.json"
_EDGE = " \t\"'“”‘’()[]{}<>«»,.;:!?…-–—*/\\|"
_THOUSANDS = re.compile(r"^\d{1,3}([.,]\d{3})+$")


# ------------------------------------------------------------------ danh sách từ khóa
def parse_keywords(text) -> list[str]:
    """'miễn phí, key\nKLACUT' -> ['miễn phí', 'key', 'KLACUT'] (bỏ trùng, bỏ dấu *, gộp khoảng trắng)."""
    if isinstance(text, (list, tuple)):
        raw = [str(x) for x in text]
    else:
        raw = re.split(r"[,\n;\r]+", str(text or ""))
    out, seen = [], set()
    for k in raw:
        k = " ".join(k.replace("*", " ").split()).strip(_EDGE)
        k = " ".join(k.split())
        if not k:
            continue
        key = k.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(k)
    return out


def _store_path():
    from .util import home_dir
    return home_dir() / STORE_NAME


def load_saved() -> dict:
    """Danh sách + tùy chọn đã lưu (dùng lại cho mọi dự án). Chưa lưu -> mặc định."""
    d = {"keywords": [], "case_insensitive": True, "accent_insensitive": False, "mode": "replace"}
    p = _store_path()
    if p.is_file():
        try:
            got = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            d["error"] = f"Không đọc được {p.name}: {e}"
            return d
        if isinstance(got, dict):
            d["keywords"] = parse_keywords(got.get("keywords") or [])
            for k in ("case_insensitive", "accent_insensitive"):
                if isinstance(got.get(k), bool):
                    d[k] = got[k]
            if got.get("mode") in ("replace", "keep"):
                d["mode"] = got["mode"]
    return d


def save_saved(keywords, case_insensitive=True, accent_insensitive=False, mode="replace") -> str:
    p = _store_path()
    data = {"keywords": parse_keywords(keywords), "case_insensitive": bool(case_insensitive),
            "accent_insensitive": bool(accent_insensitive), "mode": mode if mode in ("replace", "keep") else "replace"}
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return str(p)


# ------------------------------------------------------------------ chuẩn hóa từ
def strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")


def norm_token(tok: str, case_insensitive=True, accent_insensitive=False) -> str:
    t = unicodedata.normalize("NFC", str(tok)).strip(_EDGE)
    if _THOUSANDS.match(t):                          # 2.000 / 2,000 = 2000
        t = re.sub(r"[.,]", "", t)
    if case_insensitive:
        t = t.lower()
    if accent_insensitive:
        t = strip_accents(t)
    return t


def _kw_tokens(kw: str, ci: bool, ai: bool) -> list[str]:
    return [t for t in (norm_token(x, ci, ai) for x in kw.split()) if t]


def _merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


# ------------------------------------------------------------------ tính phân tầng
def plan(items: list[dict], cs: dict, keywords, case_insensitive=True, accent_insensitive=False,
         mode="replace") -> dict:
    """Tính phân tầng mới (không sửa `items`). Trả {items, changed, cards, cards_kw, hits, cross, rows}.
    rows: từng thẻ {item, start, end, tier1, tier2, has_kw} để xem trước."""
    kws = parse_keywords(keywords)
    ci, ai = bool(case_insensitive), bool(accent_insensitive)
    parts = CC._parts_full(items, cs)
    flat = []                                        # (thẻ, vị trí trong thẻ, từ chuẩn hóa)
    for pi, (_idx, ch, _a, _b, _ms) in enumerate(parts):
        for wi, w in enumerate(ch):
            flat.append((pi, wi, norm_token(w["w"], ci, ai)))
    by_first: dict[str, list[int]] = {}
    for gi, (_p, _w, t) in enumerate(flat):
        if t:
            by_first.setdefault(t, []).append(gi)
    order = sorted(((k, _kw_tokens(k, ci, ai)) for k in kws), key=lambda x: (-len(x[1]), -len(" ".join(x[1]))))
    taken = [False] * len(flat)
    hits = {k: 0 for k in kws}
    card_ranges: dict[int, list[list[int]]] = {}
    cross = []
    for k, toks in order:
        if not toks:
            continue
        L = len(toks)
        for g in by_first.get(toks[0], []):
            if g + L > len(flat) or any(taken[g:g + L]):
                continue
            if any(flat[g + j][2] != toks[j] for j in range(1, L)):
                continue
            for j in range(L):
                taken[g + j] = True
            p0, p1 = flat[g][0], flat[g + L - 1][0]
            if p0 != p1:                             # vắt qua 2 thẻ: giữ nguyên ranh giới + thời gian, chỉ báo
                ch0 = parts[p0][1]
                ch1 = parts[p1][1]
                left = " ".join(w["w"] for w in ch0[flat[g][1]:])
                right = " ".join(w["w"] for w in ch1[:flat[g + L - 1][1] + 1])
                cross.append({"keyword": k, "start": round(float(ch0[flat[g][1]]["s"]), 3),
                              "text": f"{left} / {right}", "cards": [p0, p1]})
                continue
            hits[k] += 1
            card_ranges.setdefault(p0, []).append([flat[g][1], flat[g + L - 1][1] + 1])

    new_items = [dict(it) for it in items]
    specs: dict[int, list[dict]] = {}
    rows = []
    for pi, (idx, ch, a, b, ms) in enumerate(parts):
        n = len(ch)
        rs = _merge(card_ranges.get(pi, []))
        if mode == "keep":
            if not rs:
                rs = [list(r) for r in ms]           # giữ phân tầng cũ của thẻ không có từ khóa
            else:
                rs = _merge([list(r) for r in ms] + rs)
        if rs:
            c = {"n": n, "main": [rs[0][0], rs[-1][1]]}
            if len(rs) > 1:
                c["mains"] = rs
        else:
            c = {"n": n, "main": [0, 0]}
        specs.setdefault(idx, []).append(c)
        big = {i for x, y in rs for i in range(x, y)}
        rows.append({"item": idx, "start": round(float(ch[0]["s"]), 3), "end": round(float(ch[-1]["e"]), 3),
                     "tier1": " ".join(w["w"] for i, w in enumerate(ch) if i not in big),
                     "tier2": " … ".join(" ".join(w["w"] for w in ch[x:y]) for x, y in rs),
                     "has_kw": pi in card_ranges})
    changed = 0
    kw_items = {r["item"] for r in rows if r["has_kw"]}
    for idx, spec in specs.items():
        old = items[idx].get("cards")
        if mode == "keep" and idx not in kw_items:
            continue                                 # giữ: câu không có từ khóa -> để nguyên hoàn toàn
        if old != spec:
            new_items[idx] = dict(items[idx], cards=spec)
            changed += 1
    return {"items": new_items, "changed": changed, "cards": len(parts),
            "cards_kw": sum(1 for r in rows if r["has_kw"]), "hits": hits, "cross": cross, "rows": rows,
            "keywords": kws}


# ------------------------------------------------------------------ vùng an toàn
def safe_zone(items: list[dict], cs: dict, W: int, H: int, margin=0.04) -> list[dict]:
    """Thẻ có chữ to phải thu nhỏ nhiều / xuống 2 dòng / tràn mép trên-dưới (cùng công thức với build_events)."""
    from . import fonts as F
    s = min(W, H) / 1080.0
    font = cs.get("font") or CC.MAIN_FONT
    fs_main = float(cs.get("size", 118)) * s
    ratio = float(cs.get("sub_ratio", CC.SUB_RATIO))
    fs_sub = fs_main * ratio
    y = float(cs.get("pos_y", 0.70)) * H
    maxw = W * float(cs.get("max_width", 0.86))
    out = []
    for c in CC.make_cards(items, cs):
        if c.get("tier1_only") or not c["main"]:
            continue
        txt = " ".join(w["w"] for w in c["main"]).strip(" ,.;:…").upper()
        fm, lines = fs_main, 1
        tw = F.measure(font, txt, fm)
        reasons = []
        if tw > maxw:
            if tw * 0.72 <= maxw:
                fm = fm * maxw / tw
            else:
                lines = 2 if len(txt.split()) > 1 else 1
                ws = txt.split()
                widest = tw if lines == 1 else min(max(F.measure(font, " ".join(ws[:i]), fm),
                                                       F.measure(font, " ".join(ws[i:]), fm))
                                                   for i in range(1, len(ws)))
                if widest > maxw:
                    fm = fm * maxw / widest
                reasons.append("chữ to dài — tự xuống 2 dòng" if lines == 2 else "chữ to dài — tự thu nhỏ")
        if fm < fs_main * 0.6:
            reasons.append(f"chữ to bị thu còn {fm / fs_main:.0%}")
        main_h = fm * lines
        my = y + (main_h - fm) / 2 if lines > 1 else y
        top = my - main_h / 2 - (fs_sub * 1.2 + 6 * s if c["sub"] else 0)
        bot = my + main_h / 2 + (fs_sub * 1.2 + 10 * s if c["after"] else 0)
        if top < H * margin or bot > H * (1 - margin):
            reasons.append("chạm vùng an toàn mép khung")
        if reasons:
            out.append({"start": round(float(c["start"]), 3), "text": txt, "reasons": reasons})
    return out
