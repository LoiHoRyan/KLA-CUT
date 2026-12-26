"""Kế hoạch cảnh: chia kịch bản thành cảnh, căn thời gian theo giọng thật, gợi ý media có sẵn, chữ trên hình từ dữ liệu
đã duyệt. Thuần dữ liệu (không đụng project.json) để kiểm thử được và để GUI / lệnh dùng chung.

Dữ liệu đã duyệt (approved):
  {"brand": "Shop Mẫu", "logo": "D:/.../logo.png", "headline": "Polo Mẫu",
   "products": [{"code": "SP041", "name": "Polo Mẫu"}],
   "prices":   [{"label": "Áo Polo", "amount": 160000}],
   "facts":    [{"text": "Size M – 3XL", "keywords": ["size"]}],
   "contact":  {"hotline": "090 000 0000", "website": "example.com"}}
Chữ trên hình CHỈ lấy từ đây (mã, tên, giá, ý chính, liên hệ). Giá / mã đọc trong lời mà không có ở đây -> lỗi kiểm.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

VERSION = 1
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VID_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
SENT_END = re.compile(r"[.!?…]+[\"'”)]*$")
CLAUSE_END = re.compile(r"[,;:]+[\"'”)]*$")
CODE_LIKE = re.compile(r"^[A-Z]{2,4}\d{2,4}[A-Z]?$")
CTA_WORDS = ("nhan ngay", "lien he", "hotline", "inbox", "goi ngay", "dat hang", "chot don", "nhan tin")
MIN_SCENE = 0.6          # giây: cảnh ngắn hơn -> gộp
LONG_SCENE = 7.0         # giây: cảnh dài hơn và có dấu phẩy -> tách đôi
FIT_COVER_RANGE = (0.85, 1.18)


class PlanError(RuntimeError):
    pass


# ------------------------------------------------------------------ tiện ích chữ
def fold(s: str) -> str:
    """chữ thường, bỏ dấu, đ->d (so khớp từ khóa)."""
    s = unicodedata.normalize("NFD", (s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def norm_token(w: str) -> str:
    return re.sub(r"[^\w%]", "", w, flags=re.U)


def code_key(s: str) -> str:
    """ZCT041 / zct41 / ZCT-041 -> ZCT41 (so mã không phân biệt số 0 đứng đầu)."""
    t = re.sub(r"[^A-Z0-9]", "", (s or "").upper())
    m = re.fullmatch(r"([A-Z]+)0*(\d+)([A-Z]?)", t)
    return f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else t


def fmt_vnd(amount: int) -> str:
    return f"{int(amount):,}".replace(",", ".") + "đ"


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha1_json(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ dữ liệu đã duyệt
def normalize_approved(a: dict | None) -> dict:
    a = dict(a or {})
    out = {"brand": str(a.get("brand") or ""), "logo": a.get("logo") or None, "headline": str(a.get("headline") or ""),
           "products": [], "prices": [], "facts": [], "contact": {}}
    for p in a.get("products") or []:
        p = {"code": str(p["code"]).strip()} if isinstance(p, str) else dict(p)
        if not p.get("code"):
            raise PlanError("Sản phẩm trong dữ liệu duyệt thiếu mã")
        out["products"].append({"code": str(p["code"]).strip().upper(), "name": str(p.get("name") or "")})
    for p in a.get("prices") or []:
        amt = int(p["amount"])
        if amt <= 0:
            raise PlanError(f"Giá không hợp lệ: {p}")
        out["prices"].append({"label": str(p.get("label") or ""), "amount": amt})
    for f in a.get("facts") or []:
        f = {"text": f} if isinstance(f, str) else dict(f)
        kws = [str(k) for k in (f.get("keywords") or []) if str(k).strip()]
        out["facts"].append({"text": str(f["text"]), "keywords": kws})
    c = a.get("contact") or {}
    out["contact"] = {k: str(c[k]) for k in ("hotline", "website", "address") if c.get(k)}
    return out


# ------------------------------------------------------------------ tách chữ
def tokenize(script: str) -> list[dict]:
    """Mỗi chữ: {w, sent_end, clause_end}. Dòng [Nhãn] bị bỏ (như captions_align_script). Hết dòng = hết câu."""
    toks: list[dict] = []
    for raw in (script or "").splitlines():
        line = unicodedata.normalize("NFC", raw.strip())
        if not line or (line.startswith("[") and line.endswith("]")):
            continue
        ws = line.split()
        for i, w in enumerate(ws):
            toks.append({"w": w, "sent_end": bool(SENT_END.search(w)) or i == len(ws) - 1,
                         "clause_end": bool(CLAUSE_END.search(w))})
    return toks


def find_codes(words: list[str], approved: dict) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """(mã có trong dữ liệu duyệt, mã lạ) theo vị trí chữ."""
    known = {code_key(p["code"]): p["code"] for p in approved["products"]}
    hit, unknown = [], []
    for i, w in enumerate(words):
        t = re.sub(r"[^A-Za-z0-9]", "", w).upper()
        if not t:
            continue
        k = code_key(t)
        if k in known:
            hit.append((i, known[k]))
        elif CODE_LIKE.match(t) and any(c.isdigit() for c in t) and any(c.isalpha() for c in t):
            unknown.append((i, t))
    return hit, unknown


_NUM = re.compile(r"^(\d{1,3}(?:[.,]\d{3})+|\d+)(k|K|đ|vnd|VND|vnđ)?$")


def find_prices(words: list[str]) -> list[tuple[int, int]]:
    """Số tiền đọc trong lời: '160.000', '160k', '160 nghìn', '1,2 triệu' (chữ số). Không đoán số đọc bằng chữ."""
    out = []
    for i, w in enumerate(words):
        t = re.sub(r"[^\w.,]", "", w).rstrip(".,")
        m = _NUM.match(t)
        if not m:
            continue
        digits, suf = m.group(1), (m.group(2) or "").lower()
        val = int(re.sub(r"[.,]", "", digits)) if re.search(r"[.,]\d{3}", digits) else int(digits)
        nxt = fold(norm_token(words[i + 1])) if i + 1 < len(words) else ""
        if suf == "k" or nxt in ("nghin", "ngan", "k"):
            val *= 1000
        elif nxt == "trieu":
            val *= 1_000_000
        elif nxt in ("dong", "d", "vnd") or suf in ("đ", "vnd", "vnđ"):
            pass
        elif val < 1000:
            continue                      # "5 mẫu", "7 ngày", "2 áo" không phải giá
        elif not re.search(r"[.,]\d{3}", digits) and val % 1000:
            continue                      # "99999" (số điện thoại), "2026" không phải giá
        out.append((i, val))
    return out


# ------------------------------------------------------------------ chia cảnh
def split_units(toks: list[dict], approved: dict) -> list[tuple[int, int]]:
    """Chia theo câu; câu nhắc >= 2 mục chính (mã/giá) -> tách theo vế dấu phẩy; vế còn >= 2 mã -> tách tại từng mã."""
    words = [t["w"] for t in toks]
    codes = {i for i, _ in find_codes(words, approved)[0]}
    prices = {i for i, _ in find_prices(words)}
    keys = codes | prices
    sents, a = [], 0
    for i, t in enumerate(toks):
        if t["sent_end"]:
            sents.append((a, i + 1))
            a = i + 1
    if a < len(toks):
        sents.append((a, len(toks)))
    units: list[tuple[int, int]] = []
    for s0, s1 in sents:
        if len([k for k in keys if s0 <= k < s1]) < 2:
            units.append((s0, s1))
            continue
        cl, c0 = [], s0
        for i in range(s0, s1):
            if toks[i]["clause_end"] and i + 1 < s1:
                cl.append((c0, i + 1))
                c0 = i + 1
        cl.append((c0, s1))
        merged: list[list[int]] = []
        pending = None                    # vế không có mục chính -> gộp vào vế có mục chính kế tiếp
        for c0, c1 in cl:
            has = any(c0 <= k < c1 for k in keys)
            if pending is not None:
                c0, pending = pending, None
            if has or not merged:
                if has:
                    merged.append([c0, c1])
                else:
                    pending = c0
            else:
                merged[-1][1] = c1
        if pending is not None:
            if merged:
                merged[-1][1] = s1
            else:
                merged.append([pending, s1])
        for c0, c1 in merged:
            cc = sorted(k for k in codes if c0 <= k < c1)
            if len(cc) < 2:
                units.append((c0, c1))
                continue
            if cc[0] - c0 >= 3:            # lời dẫn dài trước mã đầu tiên -> cảnh riêng
                units.append((c0, cc[0]))
                c0 = cc[0]
            starts = [c0] + cc[1:]
            for j, st in enumerate(starts):
                units.append((st, starts[j + 1] if j + 1 < len(starts) else c1))
    return units


def _clause_cut(toks, a, b) -> int | None:
    cands = [i + 1 for i in range(a, b - 1) if toks[i]["clause_end"]]
    if not cands:
        return None
    mid = (a + b) / 2
    return min(cands, key=lambda c: abs(c - mid))


def time_units(units, toks, words_t, total, fps, keys: set | None = None) -> list[dict]:
    """Mốc cảnh = lúc chữ đầu tiên của cảnh được đọc (đã căn theo giọng thật), làm tròn theo khung hình."""
    snap = lambda t: round(round(float(t) * fps) / fps, 4)
    out = []
    units = list(units)
    # tách cảnh quá dài tại dấu phẩy gần giữa
    k = 0
    while k < len(units):
        a, b = units[k]
        dur = (words_t[b]["s"] if b < len(words_t) else total) - words_t[a]["s"]
        cut = _clause_cut(toks, a, b) if dur > LONG_SCENE else None
        if cut:
            units[k:k + 1] = [(a, cut), (cut, b)]
            continue
        k += 1
    starts = [0.0 if i == 0 else snap(words_t[a]["s"]) for i, (a, _b) in enumerate(units)]
    for i, (a, b) in enumerate(units):
        end = starts[i + 1] if i + 1 < len(units) else snap(total)
        out.append({"w0": a, "w1": b, "start": starts[i], "end": end})
    # gộp cảnh quá ngắn vào cảnh trước (cảnh đầu: vào cảnh sau); cảnh có mã / giá giữ riêng nếu >= 0,3s
    keys = keys or set()
    i = 0
    while i < len(out) and len(out) > 1:
        d = out[i]["end"] - out[i]["start"]
        has_key = any(out[i]["w0"] <= k < out[i]["w1"] for k in keys)
        if d < (0.3 if has_key else MIN_SCENE):
            if i == 0:
                out[1].update(w0=out[0]["w0"], start=out[0]["start"])
                out.pop(0)
            else:
                out[i - 1].update(w1=out[i]["w1"], end=out[i]["end"])
                out.pop(i)
            continue
        i += 1
    return out


# ------------------------------------------------------------------ chữ trên hình
def overlays_for(text_words: list[str], idx: int, n: int, approved: dict, is_cta: bool,
                 is_outro: bool = False) -> tuple[list[dict], list[str]]:
    ov, issues = [], []
    codes, _unk = find_codes(text_words, approved)
    names = {p["code"]: p["name"] for p in approved["products"]}
    for _i, c in codes[:1]:
        ov.append({"type": "code", "text": c, "text2": names.get(c, "")})
    by_amt = {p["amount"]: p for p in approved["prices"]}
    for _i, amt in find_prices(text_words):
        p = by_amt.get(amt)
        if p is None:
            issues.append(f"Giá {fmt_vnd(amt)} trong lời đọc không có trong dữ liệu đã duyệt")
            continue
        ov.append({"type": "price", "text": fmt_vnd(amt), "label": p["label"], "amount": amt})
    f = fold(" ".join(text_words))
    if not codes and not ov:
        for fa in approved["facts"]:
            if any(fold(k) in f for k in fa["keywords"]):
                ov.append({"type": "fact", "text": fa["text"]})
                break
    if idx == 0:
        if approved["logo"]:
            ov.append({"type": "logo", "path": approved["logo"]})
        if approved["headline"]:
            ov.append({"type": "title", "text": approved["headline"]})
    if is_cta:
        c = approved["contact"]
        lines = [x for x in (("Hotline " + c["hotline"]) if c.get("hotline") else "", c.get("website", "")) if x]
        if lines:
            ov.append({"type": "contact", "text": "\n".join(lines)})
    if (is_cta or is_outro) and approved["logo"] and idx != 0:
        ov.append({"type": "logo", "path": approved["logo"]})
    if is_outro and not is_cta and approved["brand"] and idx != 0:
        ov.append({"type": "title", "text": approved["brand"]})
    return ov, issues


def scene_kind(ov: list[dict], idx: int, is_cta: bool, is_outro: bool = False) -> str:
    t = {o["type"] for o in ov}
    if "price" in t:
        return "price"
    if "code" in t:
        return "product"
    if is_cta:
        return "cta"
    if is_outro:
        return "outro"
    return "intro" if idx == 0 else "info"


# ------------------------------------------------------------------ thư viện media
def scan_library(paths: list[str], approved: dict, exclude: set[str] | None = None) -> list[dict]:
    files: list[Path] = []
    for p in paths or []:
        q = Path(p).expanduser()
        if q.is_file():
            files.append(q)
        elif q.is_dir():
            for f in sorted(q.iterdir()):
                if f.is_file():
                    files.append(f)
                elif f.is_dir():
                    files += sorted(x for x in f.iterdir() if x.is_file())
    ex = {str(Path(e).expanduser().resolve()).lower() for e in (exclude or set()) if e}
    known = {code_key(p["code"]): p["code"] for p in approved["products"]}
    lib, seen = [], set()
    for f in files:
        ext = f.suffix.lower()
        if ext not in IMG_EXT | VID_EXT:
            continue
        rp = str(f.resolve())
        if rp.lower() in ex or rp.lower() in seen:
            continue
        seen.add(rp.lower())
        stem = f.stem
        parts = re.split(r"[^A-Za-z0-9]+", stem)
        codes = sorted({known[code_key(x)] for x in parts if x and code_key(x) in known} |
                       {known[k] for k in known if k in code_key(stem) and len(k) >= 4})
        tags = {t for t in ("life", "poster", "set", "quan", "vay", "logo", "banner") if t in fold(stem)}
        lib.append({"path": rp, "name": f.name, "kind": "video" if ext in VID_EXT else "image", "codes": codes,
                    "tags": sorted(tags), "pure": bool(codes) and code_key(stem) in {code_key(c) for c in codes}})
    return lib


def suggest_media(scenes: list[dict], lib: list[dict], probe=None) -> None:
    """Gán media cho từng cảnh (sửa tại chỗ). Ưu tiên: đúng mã > khớp nhãn giá > video/ảnh đời thường chưa dùng."""
    used: Counter = Counter()
    shown_code: Counter = Counter()
    vid_pos: dict[str, float] = {}
    for sc in scenes:
        if sc.get("media", {}).get("locked"):
            m = sc["media"]
            used[m["path"]] += 1
            continue
        dur = sc["end"] - sc["start"]
        codes = [o["text"] for o in sc["overlays"] if o["type"] == "code"]
        labels = [fold(o.get("label", "")) for o in sc["overlays"] if o["type"] == "price"]
        best, best_s, why, conf = None, -1e9, "", "thấp"
        for f in lib:
            s, r, c = 0.0, [], "thấp"
            if codes:
                if codes[0] in f["codes"]:
                    s += 100
                    r.append(f"đúng mã {codes[0]}")
                    c = "cao"
                    if shown_code[codes[0]] == 0 and f["pure"]:
                        s += 20
                        r.append("ảnh sản phẩm chính")
                    elif shown_code[codes[0]] > 0 and "life" in f["tags"]:
                        s += 20
                        r.append("ảnh đời thường cùng mã")
                elif f["codes"]:
                    s -= 60                    # ảnh mã khác: không dùng cho cảnh mã này
            elif labels:
                toks = {t for lb in labels for t in re.split(r"\W+", lb) if len(t) >= 3 and t not in ("ao", "polo")}
                hit = toks & set(re.split(r"\W+", fold(f["name"])))
                if hit:
                    s += 30 * len(hit)
                    r.append("khớp nhãn giá: " + ", ".join(sorted(hit)))
                    c = "trung bình"
            if f["kind"] == "video" and dur >= 2.5:
                s += 15
                r.append("video cho cảnh dài")
            if not codes and "life" in f["tags"]:
                s += 10
            if sc["kind"] == "intro" and ("poster" in f["tags"] or f["kind"] == "video"):
                s += 12
            if "logo" in f["tags"]:
                s -= 80
            s -= used[f["path"]] * 50
            if s > best_s or (s == best_s and best and f["name"] < best["name"]):
                best, best_s, why, conf = f, s, "; ".join(r) or "media chưa dùng", c
        if best is None:
            sc["media"] = {"path": None, "reason": "thư viện trống", "confidence": "thiếu"}
            continue
        used[best["path"]] += 1
        for cd in codes:
            shown_code[cd] += 1
        m = {"path": best["path"], "name": best["name"], "kind": best["kind"], "reason": why, "confidence": conf,
             "src_in": 0.0, "locked": False}
        if best["kind"] == "video":
            m["src_in"] = round(vid_pos.get(best["path"], 0.0), 3)
            info = probe(best["path"]) if probe else None
            if info:
                m["duration"] = float(info["duration"])
                if m["src_in"] + dur > m["duration"]:
                    m["src_in"] = 0.0 if dur <= m["duration"] else 0.0
                vid_pos[best["path"]] = (m["src_in"] + dur) % max(m["duration"], 0.1)
        sc["media"] = m


def choose_fit(mw: int, mh: int, W: int, H: int) -> str:
    if not mw or not mh:
        return "blur"
    r = (mw / mh) / (W / H)
    return "cover" if FIT_COVER_RANGE[0] <= r <= FIT_COVER_RANGE[1] else "blur"


def scene_hash(sc: dict) -> str:
    m = sc.get("media") or {}
    return sha1_json({"start": sc["start"], "end": sc["end"], "media": [m.get("path"), m.get("sha256"), m.get("src_in")],
                      "fit": sc.get("fit"), "kb": sc.get("kenburns"), "ov": sc.get("overlays"),
                      "audio": (sc.get("audio") or {}).get("sha256")})


# ------------------------------------------------------------------ lập kế hoạch
def build_scenes(script: str, approved: dict, words_t: list[dict] | None, total: float, fps: int,
                 seq_durations: list[float] | None = None, gap: float = 0.12) -> tuple[list[dict], list[str]]:
    """words_t: mốc từng chữ của kịch bản (đã căn) - chế độ file giọng. seq_durations: thời lượng giọng từng cảnh
    (chế độ Voice V2: cảnh nối tiếp nhau). Trả (cảnh, vấn đề)."""
    toks = tokenize(script)
    if not toks:
        raise PlanError("Kịch bản trống")
    words = [t["w"] for t in toks]
    units = split_units(toks, approved)
    if words_t is not None:
        if len(words_t) != len(words):
            raise PlanError("Số chữ đã căn không khớp kịch bản")
        keys = {i for i, _ in find_codes(words, approved)[0]} | {i for i, _ in find_prices(words)}
        timed = time_units(units, toks, words_t, total, fps, keys)
    else:
        timed = [{"w0": a, "w1": b, "start": 0.0, "end": 0.0} for a, b in units]
    issues: list[str] = []
    _hit, unknown = find_codes(words, approved)
    for _i, c in unknown:
        issues.append(f"Mã '{c}' trong kịch bản không có trong dữ liệu đã duyệt")
    scenes = []
    n = len(timed)
    cta = {i for i, u in enumerate(timed) if any(k in fold(" ".join(words[u["w0"]:u["w1"]])) for k in CTA_WORDS)}
    if not cta:
        cta = {n - 1}                     # không có câu kêu gọi -> cảnh cuối hiện liên hệ
    for i, u in enumerate(timed):
        tw = words[u["w0"]:u["w1"]]
        is_cta, is_outro = i in cta, i == n - 1
        ov, iss = overlays_for(tw, i, n, approved, is_cta, is_outro)
        issues += [f"Cảnh {i + 1}: {x}" for x in iss]
        scenes.append({"id": f"s{i + 1:02d}", "text": " ".join(tw), "w0": u["w0"], "w1": u["w1"],
                       "start": u["start"], "end": u["end"], "overlays": ov,
                       "kind": scene_kind(ov, i, is_cta, is_outro), "approved": False})
    if seq_durations is not None:
        layout_sequential(scenes, seq_durations, fps, gap)
    return scenes, issues


def layout_sequential(scenes: list[dict], durations: list[float], fps: int, gap: float = 0.12) -> None:
    """Chế độ giọng từng câu: cảnh nối tiếp, mỗi cảnh dài = giọng của cảnh + khoảng nghỉ (làm tròn khung hình)."""
    t = 0.0
    for sc, d in zip(scenes, durations):
        dd = round(round((float(d) + gap) * fps) / fps, 4)
        sc["start"], sc["end"] = round(t, 4), round(t + dd, 4)
        t += dd


def words_in_scene(sc: dict, words_t: list[dict]) -> list[dict]:
    return words_t[sc["w0"]:sc["w1"]]


def new_plan(**kw) -> dict:
    return {"version": VERSION, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), **kw}


# ------------------------------------------------------------------ kiểm trước dựng
def check_plan(plan: dict) -> dict:
    """'Kiểm trước dựng': FAIL chặn dựng; NEEDS_REVIEW = dựng được nhưng bạn nên xem. Không có phép đo -> không PASS."""
    items = []
    add = lambda st, chk, detail, scene=None, t=None: items.append(
        {"status": st, "check": chk, "detail": detail, "scene": scene, "time": t})
    ap = plan["approved"]
    for x in plan.get("issues", []):
        add("FAIL", "Dữ liệu đã duyệt", x)
    v = plan["voice"]
    if v["mode"] == "file":
        p = Path(v["path"])
        if not p.is_file():
            add("FAIL", "Giọng đọc", f"Không thấy file giọng: {p}")
        elif sha256_file(p) != v["sha256"]:
            add("FAIL", "Giọng đọc", "File giọng đã đổi sau khi lập kế hoạch — lập lại kế hoạch")
        else:
            add("PASS", "Giọng đọc", f"Đúng file đã căn ({v['duration']:.2f}s, sha256 khớp)")
        al = plan.get("alignment") or {}
        if al:
            ratio = al.get("ratio", 0)
            add("PASS" if ratio >= 0.8 else "NEEDS_REVIEW", "Căn lời theo giọng",
                f"{al.get('matched')}/{al.get('total')} chữ khớp giọng ({ratio:.0%})")
    else:
        miss = [sc["id"] for sc in plan["scenes"] if not (sc.get("audio") or {}).get("path")
                or not Path(sc["audio"]["path"]).is_file()]
        add("FAIL" if miss else "PASS", "Giọng từng câu (Voice V2)",
            ("Thiếu giọng cảnh: " + ", ".join(miss)) if miss else f"Đủ {len(plan['scenes'])} câu")
    spoken = set()
    for sc in plan["scenes"]:
        sid, t = sc["id"], sc["start"]
        if sc["end"] - sc["start"] < 0.3:
            add("FAIL", "Thời lượng cảnh", f"Cảnh quá ngắn ({sc['end'] - sc['start']:.2f}s)", sid, t)
        m = sc.get("media") or {}
        if not m.get("path"):
            add("FAIL", "Media", "Chưa có media", sid, t)
        elif not Path(m["path"]).is_file():
            add("FAIL", "Media", f"Không thấy file: {m['path']}", sid, t)
        elif m.get("sha256") and sha256_file(m["path"]) != m["sha256"]:
            add("FAIL", "Media", f"File đã đổi sau khi chọn: {m['name']}", sid, t)
        elif m.get("confidence") in ("thấp", "thiếu") and not sc.get("approved"):
            add("NEEDS_REVIEW", "Media", f"Gợi ý chưa chắc ({m.get('reason')}): {m.get('name')} — duyệt hoặc đổi", sid, t)
        if (sc.get("timing") or {}).get("estimated"):
            add("NEEDS_REVIEW", "Mốc cảnh", "Mốc cảnh ước lượng (chữ đầu cảnh không khớp giọng) — xem lại", sid, t)
        for o in sc["overlays"]:
            if o["type"] == "code":
                spoken.add(o["text"])
            if o["type"] == "logo" and not Path(o["path"]).is_file():
                add("FAIL", "Logo", f"Không thấy logo: {o['path']}", sid, t)
    for p in ap["products"]:
        if p["code"] not in spoken:
            add("NEEDS_REVIEW", "Đủ sản phẩm", f"Mã {p['code']} có trong dữ liệu duyệt nhưng lời đọc không nhắc tới")
    if not any(i["status"] == "FAIL" and i["check"] == "Dữ liệu đã duyệt" for i in items):
        add("PASS", "Dữ liệu đã duyệt", "Mã và giá trong lời đọc đều có trong dữ liệu đã duyệt")
    pend = [sc["id"] for sc in plan["scenes"] if not sc.get("approved")]
    if pend:
        add("NEEDS_REVIEW", "Duyệt cảnh", f"{len(pend)}/{len(plan['scenes'])} cảnh chưa duyệt")
    fails = sum(1 for i in items if i["status"] == "FAIL")
    rev = sum(1 for i in items if i["status"] == "NEEDS_REVIEW")
    return {"ready": fails == 0, "fail": fails, "needs_review": rev, "items": items,
            "summary": "Sẵn sàng dựng" if fails == 0 else f"Chưa dựng được: {fails} lỗi"}
