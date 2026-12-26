"""Logic thuần (không Qt) cho giao diện chỉnh phụ đề 2 tầng: bôi đen cụm từ -> gán Tầng 2, tách / gộp câu,
tìm & thay, sửa giờ. Mọi hàm nhận / trả mục phụ đề dạng dict của dự án ({start, end, text, words, cards}) và KHÔNG
sửa dữ liệu vào tại chỗ (trả bản sao). Phân tầng lưu bằng item["cards"] (xem caption_cards.valid_spec) nên xuất SRT vẫn
là chữ đầy đủ và bộ dựng Chương trình / xuất video không đổi."""
from __future__ import annotations

import copy
import html
import re
import unicodedata

from .caption_cards import _parts_full, parse_markup, valid_spec
from .subtitles import split_words

# ------------------------------------------------------------------ trạng thái từng từ
def _toks(item: dict) -> list[str]:
    return (item.get("text") or "").split()


def tier_state(item: dict, cs: dict) -> dict:
    """{'words': [str], 'flags': [bool: từ thuộc Tầng 2], 'breaks': [chỉ số từ bắt đầu thẻ mới, không gồm 0]}.
    Theo ĐÚNG cách bộ dựng chia thẻ (kể cả khi mục chưa có "cards": tự chia)."""
    words = _toks(item)
    if not words:
        return {"words": [], "flags": [], "breaks": []}
    parts = _parts_full([item], cs)
    flags: list[bool] = []
    breaks: list[int] = []
    k = 0
    for _i, ch, _a, _b, mains in parts:
        if k:
            breaks.append(k)
        on = {i for x, y in mains for i in range(x, y)}
        flags += [i in on for i in range(len(ch))]
        k += len(ch)
    if len(flags) != len(words):                       # dữ liệu lệch (không nên xảy ra): coi như chưa phân tầng
        return {"words": words, "flags": [False] * len(words), "breaks": []}
    return {"words": words, "flags": flags, "breaks": breaks}


def row_tier(item: dict, cs: dict) -> int:
    """2 nếu có chữ Tầng 2, 1 nếu chỉ chữ nhỏ."""
    return 2 if any(tier_state(item, cs)["flags"]) else 1


def state_markup(words: list[str], flags: list[bool], breaks: list[int]) -> str:
    """Dựng chuỗi đánh dấu (*chữ to*, ' / ' ngắt thẻ, '**' thẻ chỉ tầng 1) từ trạng thái từng từ."""
    for w in words:
        if "*" in w or w == "/":
            raise ValueError("Câu có ký tự * hoặc / đứng riêng — không gán tầng bằng giao diện được, sửa trong chế độ SRT.")
    cuts = [0] + sorted(set(b for b in breaks if 0 < b < len(words))) + [len(words)]
    cards = []
    for a, b in zip(cuts, cuts[1:]):
        toks, run = [], []
        for i in range(a, b):
            if flags[i]:
                run.append(words[i])
            else:
                if run:
                    toks.append("*" + " ".join(run) + "*")
                    run = []
                toks.append(words[i])
        if run:
            toks.append("*" + " ".join(run) + "*")
        if not any(flags[a:b]):
            toks.append("**")
        cards.append(" ".join(toks))
    return " / ".join(cards)


def with_state(item: dict, words: list[str], flags: list[bool], breaks: list[int]) -> dict:
    """Bản sao của item với "cards" tính từ trạng thái từng từ (chữ, giờ, từng-từ-có-mốc giữ nguyên)."""
    it = copy.deepcopy(item)
    text, spec = parse_markup(state_markup(words, flags, breaks))
    if spec is None or not valid_spec(spec, len(words)) or text.split() != words:
        raise ValueError("Không dựng được cách chia tầng hợp lệ.")
    it["cards"] = spec
    return it


# ------------------------------------------------------------------ bôi đen -> tầng
def char_range_to_words(text: str, c0: int, c1: int) -> tuple[int, int] | None:
    """Vùng bôi đen (ký tự [c0, c1)) -> khoảng từ [w0, w1) (từ nào bị chạm vào đều tính). None nếu không chạm từ nào."""
    if c1 < c0:
        c0, c1 = c1, c0
    hit = [i for i, m in enumerate(re.finditer(r"\S+", text or "")) if m.end() > c0 and m.start() < max(c1, c0 + 1)]
    return (hit[0], hit[-1] + 1) if hit else None


def set_tier(item: dict, cs: dict, w0: int, w1: int, tier: int) -> dict:
    """Gán các từ [w0, w1) sang tầng 1 hoặc 2 (phần còn lại giữ nguyên)."""
    st = tier_state(item, cs)
    n = len(st["words"])
    if n == 0:
        return copy.deepcopy(item)
    w0, w1 = max(0, int(w0)), min(n, int(w1))
    if w1 <= w0:
        return copy.deepcopy(item)
    flags = list(st["flags"])
    if int(tier) == 2 and not valid_spec(item.get("cards"), n):
        flags = [False] * n          # câu chưa phân tầng tay: bôi đen cụm -> cụm là Tầng 2, phần còn lại là Tầng 1
    for i in range(w0, w1):
        flags[i] = (int(tier) == 2)
    return with_state(item, st["words"], flags, st["breaks"])


def set_row_tier(item: dict, cs: dict, tier: int) -> dict:
    """Cả câu sang Tầng 2 (hoặc chỉ Tầng 1)."""
    return set_tier(item, cs, 0, len(_toks(item)), tier)


def auto_tier(item: dict) -> dict:
    """Bỏ phân tầng tay: bộ dựng tự chia thẻ và chọn chữ chính (như mặc định)."""
    it = copy.deepcopy(item)
    it.pop("cards", None)
    return it


# ------------------------------------------------------------------ thời gian
_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?\s*$")


def parse_time(s: str) -> float | None:
    """'00:00:03,563' | '00:03.5' | '12.5' -> giây; None nếu sai khuôn dạng."""
    s = (s or "").strip()
    if not s:
        return None
    m = _TIME_RE.match(s)
    if m:
        h, mi, se, ms = m.groups()
        return int(h or 0) * 3600 + int(mi) * 60 + int(se) + (int((ms or "0").ljust(3, "0")) / 1000.0)
    try:
        v = float(s.replace(",", "."))
    except ValueError:
        return None
    return v if v >= 0 else None


def fmt_time(t: float) -> str:
    ms = int(round(max(0.0, float(t)) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def retime_words(words: list[dict], s0: float, e0: float, s1: float, e1: float) -> list[dict]:
    """Co dãn mốc từng từ theo khoảng thời gian mới (giữ đúng tỉ lệ)."""
    if not words:
        return []
    k = (e1 - s1) / (e0 - s0) if e0 > s0 else 1.0
    return [dict(w, s=round(s1 + (float(w["s"]) - s0) * k, 3), e=round(s1 + (float(w["e"]) - s0) * k, 3)) for w in words]


def set_times(item: dict, start: float, end: float, min_len: float = 0.05) -> dict:
    if end - start < min_len:
        raise ValueError("Giờ kết thúc phải sau giờ bắt đầu.")
    it = copy.deepcopy(item)
    it["words"] = retime_words(item.get("words") or [], float(item["start"]), float(item["end"]), start, end)
    it["start"], it["end"] = float(start), float(end)
    return it


# ------------------------------------------------------------------ chữ
def set_text(item: dict, new_text: str) -> dict:
    """Sửa chữ. Cùng số từ -> giữ mốc từng từ và cách phân tầng; khác số từ -> bỏ mốc từng từ + phân tầng của câu đó."""
    new = " ".join((new_text or "").split())
    if not new:
        raise ValueError("Nội dung phụ đề không được để trống.")
    it = copy.deepcopy(item)
    old_w, new_w = _toks(item), new.split()
    if new_w == old_w:
        return it
    it["text"] = new
    if len(new_w) == len(old_w):
        if it.get("words") and len(it["words"]) == len(old_w):
            for w, t in zip(it["words"], new_w):
                w["w"] = t
        return it
    it["words"] = []
    it.pop("cards", None)
    return it


def split_item(item: dict, cs: dict, k: int) -> tuple[dict, dict]:
    """Tách câu thành 2 tại vị trí từ k (1..n-1): [0:k] và [k:]."""
    toks = _toks(item)
    n = len(toks)
    if not (1 <= k < n):
        raise ValueError("Đặt con trỏ giữa câu (không phải đầu / cuối) để tách.")
    ws = split_words(item)
    had_spec = valid_spec(item.get("cards"), n)
    st = tier_state(item, cs) if had_spec else None
    t_cut = float(ws[k]["s"])
    t_a_end = min(float(ws[k - 1]["e"]), t_cut)
    a, b = copy.deepcopy(item), copy.deepcopy(item)
    a.update(text=" ".join(toks[:k]), end=max(float(item["start"]) + 0.05, t_a_end))
    b.update(text=" ".join(toks[k:]), start=min(t_cut, float(item["end"]) - 0.05))
    has_w = bool(item.get("words"))
    a["words"] = [dict(w) for w in item["words"][:k]] if has_w else []
    b["words"] = [dict(w) for w in item["words"][k:]] if has_w else []
    a.pop("cards", None)
    b.pop("cards", None)
    if st:
        a = with_state(a, st["words"][:k], st["flags"][:k], [x for x in st["breaks"] if 0 < x < k])
        b = with_state(b, st["words"][k:], st["flags"][k:], [x - k for x in st["breaks"] if x > k])
    return a, b


def merge_items(a: dict, b: dict, cs: dict) -> dict:
    """Gộp câu a với câu kế b."""
    ta, tb = _toks(a), _toks(b)
    sa = valid_spec(a.get("cards"), len(ta))
    sb = valid_spec(b.get("cards"), len(tb))
    out = copy.deepcopy(a)
    out.update(text=" ".join(ta + tb), start=float(a["start"]), end=float(b["end"]))
    out["words"] = ([dict(w) for w in a["words"]] + [dict(w) for w in b["words"]]) if (a.get("words") and b.get("words")) else []
    out.pop("cards", None)
    if sa or sb:
        s1, s2 = tier_state(a, cs), tier_state(b, cs)
        out = with_state(out, s1["words"] + s2["words"], s1["flags"] + s2["flags"],
                         s1["breaks"] + [len(ta)] + [x + len(ta) for x in s2["breaks"]])
    return out


# ------------------------------------------------------------------ tìm / thay
def unaccent(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def find_rows(items: list[dict], query: str, accent_insensitive: bool = True) -> list[int]:
    """Chỉ số các mục có chứa chuỗi tìm (không phân biệt hoa thường; mặc định cũng bỏ qua dấu)."""
    q = (query or "").strip()
    if not q:
        return list(range(len(items)))
    f = unaccent if accent_insensitive else (lambda s: (s or "").lower())
    qq = f(q)
    return [i for i, it in enumerate(items) if qq in f(it.get("text", ""))]


def replace_all(items: list[dict], find: str, repl: str, case_sensitive: bool = False, whole_word: bool = False,
                only: set[int] | None = None) -> tuple[list[dict], int]:
    """Thay chữ trong các mục (hoặc chỉ các chỉ số trong `only`). Trả (mục mới, số lần thay)."""
    if not find:
        raise ValueError("Ô \"Tìm\" đang trống.")
    pat = re.escape(find)
    if whole_word:
        pat = r"(?<!\w)" + pat + r"(?!\w)"
    rx = re.compile(pat, 0 if case_sensitive else re.IGNORECASE)
    out, total = [], 0
    for i, it in enumerate(items):
        if only is not None and i not in only:
            out.append(copy.deepcopy(it))
            continue
        new, n = rx.subn(lambda _m: repl, it.get("text", ""))
        if n and " ".join(new.split()):
            total += n
            out.append(set_text(it, new))
        else:
            out.append(copy.deepcopy(it))
    return out, total


# ------------------------------------------------------------------ áp 1 cụm cho mọi chỗ xuất hiện
_PUNCT = " ,.;:!?…\"'()[]“”‘’"


def _norm_tok(w: str) -> str:
    return unaccent(w.strip(_PUNCT))


def phrase_hits(item: dict, phrase: str) -> list[tuple[int, int]]:
    """Các khoảng từ [w0, w1) trong câu khớp cụm `phrase` (không phân biệt hoa thường / dấu / dấu câu cuối từ)."""
    pt = [_norm_tok(x) for x in (phrase or "").split()]
    pt = [x for x in pt if x]
    if not pt:
        return []
    words = [_norm_tok(w) for w in _toks(item)]
    n, k, out, i = len(words), len(pt), [], 0
    while i + k <= n:
        if words[i:i + k] == pt:
            out.append((i, i + k))
            i += k
        else:
            i += 1
    return out


def apply_phrase_everywhere(items: list[dict], cs: dict, phrase: str, tier: int) -> tuple[list[dict], int, int]:
    """Gán `phrase` sang tầng `tier` ở MỌI câu có cụm đó. Trả (mục mới, số lần khớp, số câu đổi)."""
    out, hits, changed = [], 0, 0
    for it in items:
        spans = phrase_hits(it, phrase)
        if not spans:
            out.append(copy.deepcopy(it))
            continue
        hits += len(spans)
        new = it
        try:
            for a, b in spans:
                new = set_tier(new, cs, a, b, tier)
        except ValueError:
            out.append(copy.deepcopy(it))
            continue
        if tier_state(new, cs)["flags"] != tier_state(it, cs)["flags"]:
            changed += 1
        out.append(new)
    return out, hits, changed


# ------------------------------------------------------------------ hiển thị
def rich_html(item: dict, cs: dict, color: str = "#FFE600") -> str:
    """HTML cho ô nội dung: chữ Tầng 2 tô màu + đậm."""
    st = tier_state(item, cs)
    parts, run = [], []

    def flush():
        if run:
            parts.append(f'<b style="color:{color}">{html.escape(" ".join(run))}</b>')
            run.clear()
    for w, f in zip(st["words"], st["flags"]):
        if f:
            run.append(w)
        else:
            flush()
            parts.append(html.escape(w))
    flush()
    return " ".join(parts)


def tier_text(item: dict, cs: dict) -> tuple[str, str]:
    """(chữ Tầng 1, chữ Tầng 2) của cả câu — để xem nhanh / preview."""
    st = tier_state(item, cs)
    t1 = " ".join(w for w, f in zip(st["words"], st["flags"]) if not f)
    t2 = " ".join(w for w, f in zip(st["words"], st["flags"]) if f)
    return t1, t2


# ------------------------------------------------------------------ kiểu chữ: mẫu nhanh + ánh xạ ô giao diện <-> khóa kiểu
QUICK_STYLES: dict[str, dict] = {
    "Mặc định": {"highlight": "#FFFFFF", "glow_color": "#FFFFFF", "glow": 0.35, "outline": 0, "outline_color": "#0A0A0A"},
    "Neon Vàng": {"highlight": "#FFE600", "glow_color": "#FFE600", "glow": 0.7, "outline": 4, "outline_color": "#0A0A0A"},
    "Xanh Neon": {"highlight": "#29D9FF", "glow_color": "#1E8CFF", "glow": 0.9, "outline": 0, "outline_color": "#0A0A0A"},
    "Hồng Neon": {"highlight": "#FF4FB0", "glow_color": "#FF2D95", "glow": 0.9, "outline": 0, "outline_color": "#0A0A0A"},
    "Tím Neon": {"highlight": "#A27BFF", "glow_color": "#7A4DFF", "glow": 0.9, "outline": 0, "outline_color": "#0A0A0A"},
    "Xanh Lá": {"highlight": "#3CFF7A", "glow_color": "#1FD25A", "glow": 0.8, "outline": 0, "outline_color": "#0A0A0A"},
    "Đỏ Nổi": {"highlight": "#FF3B30", "glow_color": "#FF0000", "glow": 0.8, "outline": 0, "outline_color": "#0A0A0A"},
    "Trắng Viền": {"highlight": "#FFFFFF", "glow_color": "#FFFFFF", "glow": 0.0, "outline": 5, "outline_color": "#000000"},
}


def style_to_fields(cs: dict) -> dict:
    """Khóa kiểu của dự án -> giá trị hiện trên các ô (cỡ chữ tầng 1 = cỡ chữ to × tỉ lệ)."""
    size = float(cs.get("size", 118))
    ratio = float(cs.get("sub_ratio", 2 / 3))
    return {
        "t1_font": cs.get("sub_font") or "montserrat_xbold", "t1_size": int(round(size * ratio)),
        "t1_bold": bool(cs.get("sub_bold", False)), "t1_italic": bool(cs.get("sub_italic", False)),
        "t1_color": (cs.get("color") or "#FFFFFF").upper(),
        "t1_outline": float(cs["sub_outline"]) if cs.get("sub_outline") is not None else 2.5,
        "t1_shadow": bool(cs.get("sub_shadow", True)) if cs.get("sub_shadow") is not None else True,
        "t2_font": cs.get("font") or "gilroy_black", "t2_size": int(round(size)),
        "t2_bold": bool(cs.get("main_bold", False)), "t2_italic": bool(cs.get("main_italic", False)),
        "t2_color": (cs.get("highlight") or "#3FD0FF").upper(),
        "t2_outline": float(cs.get("outline", 0)),
        "t2_glow_on": float(cs.get("glow", 1.0)) > 0, "t2_glow_color": (cs.get("glow_color") or cs.get("highlight") or "#3FD0FF").upper(),
        "t2_glow_pct": int(round(min(2.0, max(0.0, float(cs.get("glow", 1.0)))) * 100)),
    }


def fields_to_style(f: dict) -> dict:
    """Giá trị các ô -> tham số cho lệnh captions_style."""
    size = max(20, int(f["t2_size"]))
    t1 = max(10, int(f["t1_size"]))
    glow = (max(0, int(f["t2_glow_pct"])) / 100.0) if f["t2_glow_on"] else 0.0
    return {"sub_font": f["t1_font"], "sub_ratio": round(t1 / size, 4), "sub_bold": bool(f["t1_bold"]),
            "sub_italic": bool(f["t1_italic"]), "color": f["t1_color"], "sub_outline": float(f["t1_outline"]),
            "sub_shadow": bool(f["t1_shadow"]), "font": f["t2_font"], "size": size, "main_bold": bool(f["t2_bold"]),
            "main_italic": bool(f["t2_italic"]), "highlight": f["t2_color"], "outline": float(f["t2_outline"]),
            "glow": glow, "glow_color": f["t2_glow_color"]}
