"""Xử lý chữ tiếng Việt cho bộ dữ liệu giọng: chuẩn hóa, tách âm tiết (phụ âm đầu + vần + thanh), độ phủ, so sánh lời."""
from __future__ import annotations

import difflib
import re
import unicodedata

TONE_MARKS = {"̀": "huyền", "́": "sắc", "̉": "hỏi", "̃": "ngã", "̣": "nặng"}
TONES = ["ngang", "huyền", "sắc", "hỏi", "ngã", "nặng"]
INITIALS = ["ngh", "ng", "nh", "ch", "gh", "gi", "kh", "ph", "th", "tr", "qu",
            "b", "c", "d", "đ", "g", "h", "k", "l", "m", "n", "p", "r", "s", "t", "v", "x"]
# vần thường gặp (không dấu thanh) — dùng để báo độ phủ & gợi ý vần còn thiếu
COMMON_RHYMES = """a ai ao au ay âu ây an ang anh ac ach ap at ăm ăn ăng ăp ăt ăc âm ân âng âp ât âc
e eo em en eng ep et ec ê êu êm ên ênh êp êt êch i ia iu im in inh ip it ich iêu iêm iên iêng iêp iêt iêc
o oi om on ong op ot oc oa oai oay oan oang oanh oac oach oat oăn oăng oăt oăc oe oem oen oet ô ôi ôm ôn ông ôp ôt ôc
ơ ơi ơm ơn ơp ơt u ua ui um un ung up ut uc uân uâng uât uây uê uênh uêch uy uya uyu uyn uynh uyt uych uyên uyêt
uôi uôm uôn uông uôt uôc ư ưa ưi ưu ưng ưt ưc ươi ươu ươm ươn ương ươp ươt ươc""".split()


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def norm_text(s: str) -> str:
    """Chuẩn hóa để so sánh lời: chữ thường, NFC, bỏ dấu câu, gộp khoảng trắng."""
    s = nfc(s).lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def words(s: str) -> list[str]:
    return norm_text(s).split()


def syllable(word: str) -> dict | None:
    w = nfc(word).lower()
    if not re.fullmatch(r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]+", w):
        return None
    d = unicodedata.normalize("NFD", w)
    tone = "ngang"
    base = []
    for ch in d:
        if ch in TONE_MARKS:
            tone = TONE_MARKS[ch]
        else:
            base.append(ch)
    base = unicodedata.normalize("NFC", "".join(base))
    if re.search(r"[fjwz]", base):                # từ nước ngoài (KLACUT, Comfort…) — không tính vào độ phủ
        return None
    ini = next((i for i in INITIALS if base.startswith(i) and len(base) > len(i)), "")
    if base.startswith("gi"):
        ini = "gi"
        rhyme = base[2:] if len(base) > 2 and base[2] in "aăâeêoôơuư" else "i" + base[2:]
    elif ini == "qu":
        rhyme = "u" + base[2:]
    else:
        rhyme = base[len(ini):]
    return {"initial": ini or "∅", "rhyme": rhyme, "tone": tone}


def coverage(texts: list[str]) -> dict:
    tones, inits, rhymes, n = {}, {}, {}, 0
    for t in texts:
        for w in words(t):
            sy = syllable(w)
            if not sy:
                continue
            n += 1
            tones[sy["tone"]] = tones.get(sy["tone"], 0) + 1
            inits[sy["initial"]] = inits.get(sy["initial"], 0) + 1
            rhymes[sy["rhyme"]] = rhymes.get(sy["rhyme"], 0) + 1
    common = set(COMMON_RHYMES)
    have = {r for r in rhymes if r in common}
    return {"syllables": n, "tones": {t: tones.get(t, 0) for t in TONES},
            "initials_covered": sorted(i for i in inits if i != "∅"), "initials_total": len(INITIALS),
            "rhymes_covered": len(have), "rhymes_common_total": len(common),
            "rhymes_missing": sorted(common - have), "rare_rhymes": sorted(r for r, c in rhymes.items() if c == 1)[:40]}


def edit_distance(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1]


_DIG = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
_UNITS = ["", "nghìn", "triệu", "tỷ", "nghìn tỷ"]


def _block(n: int, full: bool) -> list[str]:
    """Đọc 1 khối 3 chữ số. full=True: khối không đứng đầu (đọc cả 'không trăm', 'linh')."""
    h, t, u = n // 100, n // 10 % 10, n % 10
    out = []
    if h or full:
        out += [_DIG[h], "trăm"]
    if t == 0:
        if u:
            out += (["linh"] if out else []) + [_DIG[u]]
    elif t == 1:
        out += ["mười"] + (["lăm"] if u == 5 else [_DIG[u]] if u else [])
    else:
        out += [_DIG[t], "mươi"] + ({1: ["mốt"], 4: ["tư"], 5: ["lăm"]}.get(u, [_DIG[u]] if u else []))
    return out


def number_words(n: int) -> str:
    if n == 0:
        return "không"
    blocks = []
    while n:
        blocks.append(n % 1000)
        n //= 1000
    out = []
    for i in range(len(blocks) - 1, -1, -1):
        b = blocks[i]
        if b == 0:
            continue
        out += _block(b, full=i != len(blocks) - 1)
        if _UNITS[i] if i < len(_UNITS) else "":
            out.append(_UNITS[i])
    return " ".join(out)


_NUM_RX = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?\s*(%|k\b|K\b|đ\b|vnđ\b|VNĐ\b)?")


_TIME_RX = re.compile(r"\b(\d{1,2})\s*[hH](?:\s*(\d{1,2})(?:\s*(?:p|ph|phút)\b)?)?(?![A-Za-zÀ-ỹ])")
# Mã hàng: chữ cái DÍNH LIỀN số ('F01', 'ZT012', 'U23', 'ZT-012') — KHÔNG nhận 'ngay 30', 'qua 10' (có dấu cách) làm mã.
_CODE_RX = re.compile(r"\b([A-Za-z]{1,4})-?(\d{1,5})\b|(?<![\d.,])\b(0\d{1,4})\b(?![.,]\d)")


def _digits(ds: str) -> str:
    return " ".join(_DIG[int(c)] for c in ds)


def spell_codes(s: str) -> str:
    """Giờ và mã: '9h' -> 'chín giờ', '9h30' -> 'chín giờ ba mươi', 'F01' -> 'f không một', 'ZT012' -> 'zt không một hai',
    '.com' -> 'chấm com'. Mã có chữ cái hoặc số 0 đầu được đọc TỪNG CHỮ SỐ (đúng cách đọc mã hàng)."""
    s = re.sub(r"\.(com|vn|net)\b", r" chấm \1", s, flags=re.I)
    s = _TIME_RX.sub(lambda m: f" {number_words(int(m.group(1)))} giờ" + (f" {number_words(int(m.group(2)))}" if m.group(2) else "") + " ", s)

    def code(m):
        if m.group(3):
            return " " + _digits(m.group(3)) + " "
        return f" {m.group(1).lower()} {_digits(m.group(2))} "
    return _CODE_RX.sub(code, s)


def spell_numbers(s: str) -> str:
    """Số viết bằng chữ số (Whisper hay xuất '20.000', '10', '50%', '199k') -> chữ tiếng Việt."""
    s = spell_codes(nfc(s))

    def rep(m):
        whole = int(m.group(1).replace(".", ""))
        txt = number_words(whole)
        if m.group(2):
            txt += " phẩy " + " ".join(_DIG[int(c)] for c in m.group(2))
        suf = (m.group(3) or "").lower()
        txt += {"%": " phần trăm", "k": " nghìn", "đ": " đồng", "vnđ": " đồng"}.get(suf, "")
        return " " + txt + " "
    return _NUM_RX.sub(rep, nfc(s))


# Biến thể đọc số / từ vùng miền coi là như nhau khi so lời (áp dụng CẢ HAI phía nên không làm sai lệch).
# Thứ tự quan trọng: '1,5 lít' -> 'một phẩy năm lít' -> 'một lít rưỡi'; 'hai trăm rưỡi' -> 'hai trăm năm mươi'.
_EQUIV = [(r"\bngàn\b", "nghìn"), (r"\blẻ\b", "linh"), (r"\btỉ\b", "tỷ"), (r"\bmươi tư\b", "mươi bốn"),
          (r"\b(\w+) phẩy năm (\w+)\b", r"\1 \2 rưỡi"), (r"\btrăm rưỡi\b", "trăm năm mươi"),
          (r"\bnghìn rưỡi\b", "nghìn năm trăm"), (r"\btriệu rưỡi\b", "triệu năm trăm nghìn"), (r"\btỷ rưỡi\b", "tỷ năm trăm triệu"),
          (r"\blăm\b", "năm"), (r"\bmốt\b", "một"), (r"\bgiờ rưỡi\b", "giờ ba mươi"), (r"\b(kg|ki lô|ki lô gam|cân)\b", "ký")]


def norm_spoken(s: str) -> str:
    """Chuẩn hóa để chấm đọc đúng lời: đổi số sang chữ + gộp biến thể đọc số."""
    t = norm_text(spell_numbers(s))
    for a, b in _EQUIV:
        t = re.sub(a, b, t)
    return t


def wer(ref: str, hyp: str) -> float:
    r = norm_spoken(ref).split()
    return edit_distance(r, norm_spoken(hyp).split()) / max(1, len(r))


def cer(ref: str, hyp: str) -> float:
    r = norm_spoken(ref).replace(" ", "")
    return edit_distance(list(r), list(norm_spoken(hyp).replace(" ", ""))) / max(1, len(r))


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()


def split_script(text: str, max_words: int = 30) -> list[str]:
    """Tách đoạn văn dài thành câu để đọc (theo dấu . ! ? … và xuống dòng; câu quá dài cắt tại dấu phẩy)."""
    out = []
    for para in re.split(r"[\r\n]+", nfc(text)):
        for sent in re.split(r"(?<=[.!?…])\s+", para.strip()):
            sent = sent.strip(" -•\t")
            if not sent:
                continue
            if len(sent.split()) <= max_words:
                out.append(sent)
                continue
            buf = []
            for part in re.split(r"(?<=,)\s+", sent):
                if buf and len((" ".join(buf + [part])).split()) > max_words:
                    out.append(" ".join(buf))
                    buf = []
                buf.append(part)
            if buf:
                out.append(" ".join(buf))
    return out
