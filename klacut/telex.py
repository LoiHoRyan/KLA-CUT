"""Bộ gõ Telex dựng sẵn (không cần Unikey): biến từ đang gõ + phím mới -> từ có dấu.

    apply("tie", "e") -> "tiê"      apply("tiên", "g") -> None (gõ bình thường)
    apply("tiêng", "s") -> "tiếng"  apply("d", "d") -> "đ"   apply("tu", "w") -> "tư"
Trả về None khi phím không phải phím dấu (để gõ chữ bình thường).
"""
from __future__ import annotations

import unicodedata

TONES = {"s": "́", "f": "̀", "r": "̉", "x": "̃", "j": "̣"}
TONE_MARKS = set(TONES.values())
VOWELS = set("aăâeêioôơuưy")
HAT = {"a": "â", "e": "ê", "o": "ô"}
UNHAT = {"â": "a", "ê": "e", "ô": "o"}
HORN = {"a": "ă", "o": "ơ", "u": "ư"}
UNHORN = {"ă": "a", "ơ": "o", "ư": "u"}
PRIORITY = "ơêâăôư"          # nguyên âm có mũ/móc được ưu tiên mang dấu thanh


def _split(ch: str) -> tuple[str, str]:
    """'ế' -> ('ê', '́')"""
    d = unicodedata.normalize("NFD", ch)
    tone = next((c for c in d if c in TONE_MARKS), "")
    base = unicodedata.normalize("NFC", "".join(c for c in d if c not in TONE_MARKS))
    return base, tone


def _compose(base: str, tone: str) -> str:
    return unicodedata.normalize("NFC", base + tone) if tone else base


def _strip(word: str) -> tuple[list[str], str]:
    bases, tone = [], ""
    for ch in word:
        b, t = _split(ch)
        bases.append(b)
        tone = t or tone
    return bases, tone


def _vowel_span(low: list[str]) -> tuple[int, int] | None:
    """Vị trí cụm nguyên âm chính (bỏ 'qu', 'gi' đầu từ)."""
    start = 0
    if len(low) >= 2 and low[0] == "q" and low[1] == "u":
        start = 2
    elif len(low) >= 3 and low[0] == "g" and low[1] == "i" and low[2] in VOWELS:
        start = 2
    i = start
    while i < len(low) and low[i] not in VOWELS:
        i += 1
    if i >= len(low):
        if start == 2 and low[0] == "g":          # "gi" + dấu -> dấu trên i
            return 1, 2
        return None
    j = i
    while j < len(low) and low[j] in VOWELS:
        j += 1
    return i, j


def _tone_pos(low: list[str]) -> int | None:
    sp = _vowel_span(low)
    if not sp:
        return None
    i, j = sp
    cl = low[i:j]
    for k, v in enumerate(cl):                    # ưu tiên nguyên âm có mũ/móc (ươ -> ơ)
        if v in PRIORITY and not (v == "ư" and k + 1 < len(cl) and cl[k + 1] == "ơ"):
            return i + k
    if len(cl) == 1:
        return i
    closed = j < len(low)                         # có phụ âm cuối
    if len(cl) == 3:
        return i + 1
    if closed:
        return i + 1
    if "".join(cl) in ("oa", "oe", "uy"):          # kiểu cũ: hòa, khỏe, thúy
        return i
    return i


def _case(src: str, dst: str) -> str:
    return dst.upper() if src.isupper() else dst


INITIALS = {"", "b", "c", "ch", "d", "đ", "g", "gh", "gi", "h", "k", "kh", "l", "m", "n", "ng", "ngh", "nh", "p", "ph",
            "q", "qu", "r", "s", "t", "th", "tr", "v", "x"}


def _valid_initial(low: list[str]) -> bool:
    i = 0
    while i < len(low) and low[i] not in VOWELS:
        i += 1
    ini = "".join(low[:i])
    return ini in INITIALS or (ini == "dd")


def apply(word: str, key: str) -> str | None:
    if not key or len(key) != 1:
        return None
    k = key.lower()
    if not word:
        return None
    bases, tone = _strip(word)
    low = [b.lower() for b in bases]
    if not _valid_initial(low):              # từ tiếng Anh / tên riêng (KLACUT, Facebook…) -> không đụng
        return None
    has_vowel = any(c in VOWELS for c in low)

    def build(bs, tn, pos_override=None):
        lw = [b.lower() for b in bs]
        pos = pos_override if pos_override is not None else (_tone_pos(lw) if tn else None)
        out = []
        for n, b in enumerate(bs):
            out.append(_compose(b, tn) if (tn and n == pos) else b)
        return "".join(out)

    # dấu thanh
    if k in TONES and has_vowel:
        if _vowel_span(low) is None:
            return None
        t = TONES[k]
        if tone == t:                             # gõ lại -> bỏ dấu, giữ phím
            return build(bases, "") + key
        return build(bases, t)
    if k == "z" and tone:
        return build(bases, "")
    # đ (dd, hoặc d ở cuối: "dongd" -> "đong")
    if k == "d":
        if low[0] == "d":
            nb = list(bases)
            nb[0] = _case(bases[0], "đ")
            return build(nb, tone)
        if low[0] == "đ" and len(low) == 1:
            return _case(bases[0], "d") + key
        return None
    # mũ: aa ee oo
    if k in HAT:
        sp = _vowel_span(low)
        if not sp:
            return None
        for n in range(sp[1] - 1, sp[0] - 1, -1):
            if low[n] == k:
                nb = list(bases)
                nb[n] = _case(bases[n], HAT[k])
                return build(nb, tone)
            if low[n] == HAT[k]:                       # âa -> aa (bỏ mũ)
                nb = list(bases)
                nb[n] = _case(bases[n], k)
                return build(nb, tone) + key
        return None
    # móc / trăng: w
    if k == "w":
        if not has_vowel:
            if word and low[-1] not in VOWELS:
                return word + _case(key, "ư")
            return None
        # ưo / uo -> ươ
        for n in range(len(low) - 1):
            if low[n] in ("u", "ư") and low[n + 1] == "o" and _in_last_cluster(low, n):
                nb = list(bases)
                nb[n] = _case(bases[n], "ư")
                nb[n + 1] = _case(bases[n + 1], "ơ")
                return build(nb, tone)
        for n in range(len(low) - 1, -1, -1):
            c = low[n]
            if c in HORN and _in_last_cluster(low, n):
                nb = list(bases)
                nb[n] = _case(bases[n], HORN[c])
                return build(nb, tone)
            if c in UNHORN and _in_last_cluster(low, n):          # ăw -> aw
                nb = list(bases)
                nb[n] = _case(bases[n], UNHORN[c])
                return build(nb, tone) + key
        return None
    # chữ thường sau từ đã có dấu: đặt lại vị trí dấu (vd. "thúy" + "ê"… / "hóa" + "n" -> "hoán")
    if tone and key.isalpha():
        nb = list(bases) + [key]
        new = build(nb, tone)
        if new != word + key:
            return new
    return None


def _in_last_cluster(low: list[str], n: int) -> bool:
    sp = _vowel_span(low)
    if not sp:
        return False
    i, j = sp
    return i <= n < j or (low[:2] == ["g", "i"] and n == 1)


def convert(text: str) -> str:
    """Gõ cả chuỗi Telex (dùng cho kiểm thử): 'tieengs Vieetj' -> 'tiếng Việt'."""
    out, word = [], ""
    for ch in text:
        if ch.isalpha():
            r = apply(word, ch) if word else None
            word = r if r is not None else word + ch
        else:
            out.append(word + ch)
            word = ""
    out.append(word)
    return "".join(out)
