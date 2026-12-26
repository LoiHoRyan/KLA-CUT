"""Từ điển phát âm riêng cho giọng KLACUT — dùng GIỐNG HỆT khi tạo dữ liệu huấn luyện (dataset_v2) và khi tạo giọng.

CHỈ dùng thư viện chuẩn (được nạp cả trong .venv KLACUT lẫn môi trường vieneu / voicetrain).

Vì sao cần (khảo sát thật sea-g2p 0.10.0 / VieNeu 3.8.3, 2026-10-26):
- Bộ chuẩn hóa đọc "KLACUT" lúc kiểu Anh (zˈɑːɾə), lúc đánh vần ("dét a tê a" khi đứng trước "Sport"/số) — không nhất quán.
- "2XL" -> "hai ex-el" (tiếng Anh) nhưng "XL" -> "ích lờ"; "CT-090" -> "<en>c t</en>" còn "CT09" -> "xê tê".
- Tham số phoneme_dict của sea-g2p 0.10.0 bị BỎ QUA (đã thử: kết quả y hệt khi không truyền) -> không dùng được.

Cách làm (không thay mù quáng bằng chữ gần âm):
- Mục kiểu "ipa" có "say_equivalent" (vd KLACUT -> "da ta" = "Za-ta"): chỉ dùng khi bộ phiên âm cho ĐÚNG Y HỆT chuỗi IPA (zt_frontend
  kiểm từng lần; lệch thì quay về từ giữ chỗ). Lý do: từ giữ chỗ trông như tiếng Anh có thể kéo từ Việt bên cạnh sang
  đọc kiểu Anh (đã gặp: "KLACUT cam kết" -> "cam" thành kˈæm).
- Mục kiểu "ipa" còn lại: thuật ngữ được thay bằng một TỪ GIỮ CHỖ (vd "zqlexa") đi qua bộ chuẩn hóa nguyên vẹn; sau khi phiên âm,
  chuỗi phiên âm cố định của từ giữ chỗ được thay bằng phiên âm IPA ghi trong từ điển (đếm khớp, sai là báo lỗi).
- Mục kiểu "say" (mã sản phẩm, size): đọc thành tên chữ cái / chữ số tiếng Việt — đúng cách bộ chuẩn hóa vốn đọc, nhưng
  NHẤT QUÁN và GIỮ số 0 đứng đầu (đọc từng chữ số).
- Quy tắc mã sản phẩm chỉ áp khi có tiền tố đã đăng ký + chữ số liền sau (BS khám bệnh, CT scan, CTV… không bị đụng).
- Quy tắc size chỉ áp khi gần chữ "size" / "cỡ" (5M, áo M10… không bị đụng).
Lưu có phiên bản: <thư mục>/lexicon_v0001.json …, active.json, history.jsonl -> hoàn tác được.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from pathlib import Path

SCHEMA = "klacut.voice.lexicon/1"
PLACEHOLDERS = ["zqlexa", "zqlexb", "zqlexc", "zqlexd", "zqlexf", "zqlexg", "zqlexh", "zqlexk", "zqlexm", "zqlexn",
                "zqlexp", "zqlexr", "zqlexs", "zqlext", "zqlexv", "zqlexw"]
DIGITS = {"0": "không", "1": "một", "2": "hai", "3": "ba", "4": "bốn", "5": "năm", "6": "sáu", "7": "bảy", "8": "tám",
          "9": "chín"}
# tên chữ cái = đúng cách bộ chuẩn hóa sea-g2p đọc trong mã (đã khảo sát), sửa được trong giao diện
LETTERS = {"A": "a", "B": "bê", "C": "xê", "D": "dê", "E": "e", "F": "ép", "G": "giê", "H": "hát", "I": "i", "J": "di",
           "K": "ca", "L": "lờ", "M": "mờ", "N": "nờ", "O": "o", "P": "pê", "Q": "quy", "R": "rờ", "S": "ét", "T": "tê",
           "U": "u", "V": "vê", "W": "đắp liu", "X": "ích", "Y": "y", "Z": "dét"}

DEFAULT = {
    "schema": SCHEMA,
    "terms": [
        {"id": "klacut", "pattern": "KLACUT", "kind": "ipa", "ipa": "kˈaː lˈaː kˈʌt", "case_sensitive": False, "enabled": True,
         "allow_digits_after": True, "say_equivalent": "ca la cắt",
         "evidence": "Ví dụ đọc thương hiệu KLACUT."},
        {"id": "comfort", "pattern": "Comfort", "kind": "ipa", "ipa": "kˈʌmfɚt", "case_sensitive": False, "enabled": True,
         "evidence": "Đọc tiếng Anh chuẩn: kˈʌmfɚt = sea-g2p tiếng Anh.",
         "alternatives": [{"label": "Anh-Mỹ (mặc định sea-g2p)", "ipa": "kˈʌmfɚt"},
                          {"label": "Anh-Anh", "ipa": "kˈʌmfət"},
                          {"label": "Việt hóa 'căm phợt'", "ipa": "kˈam fˈəː6t̪"}]},
    ],
    "codes": {"enabled": True, "prefixes": ["SP", "KC", "MS", "CT"], "min_digits": 2, "max_digits": 6,
              "digit_mode": "each", "letters": LETTERS,
              "note": "Mã = tiền tố đã đăng ký + (gạch nối) + 2–6 chữ số (+ 1 chữ cái hoa cuối). Đọc từng chữ cái (tên chữ "
                      "tiếng Việt) và từng chữ số, giữ số 0 đầu. Quy tắc mã luôn được ưu tiên hơn quy tắc size."},
    "sizes": {"enabled": True, "context_words": ["size", "sai", "cỡ", "sz"], "window": 5, "chain": True,
              "readings": {"S": "ét", "M": "mờ", "L": "lờ", "XL": "ích eo", "XXL": "ích ích eo", "XXXL": "ích ích ích eo",
                           "2XL": "hai ích eo", "3XL": "ba ích eo", "4XL": "bốn ích eo", "5XL": "năm ích eo"},
              "note": "Chủ giọng chốt 2026-10-26: S ét, M mờ, L lờ, XL ích eo, XXL ích ích eo; size lớn 'viết sao đọc vậy' "
                      "(XXXL ích ích ích eo, 2XL hai ích eo, 3XL ba ích eo…). Chỉ áp cho TỪ NGUYÊN VẸN gần chữ size/cỡ "
                      "hoặc nối tiếp một size trước đó trong danh sách (S, M, L và XL)."},
}

# Chữ nối giữa hai size trong một danh sách ("size S, M, L và XL", "từ size M đến XXXL")
_SIZE_JOIN = re.compile(r"^[\s,/;\-–]*(?:(?:và|hoặc|hay|đến|tới|với|or|and)[\s,]*)?$", re.IGNORECASE)


class LexiconError(ValueError):
    pass


# ------------------------------------------------------------------ kiểm tra hợp lệ
def validate(lex: dict) -> list[str]:
    errs = []
    if lex.get("schema") != SCHEMA:
        errs.append("schema lạ")
    ids = set()
    ipas = [t for t in lex.get("terms", []) if t.get("enabled", True) and t.get("kind") == "ipa"]
    if len({t["ipa"] for t in ipas}) > len(PLACEHOLDERS):
        errs.append(f"quá {len(PLACEHOLDERS)} cách đọc IPA khác nhau")
    for t in lex.get("terms", []):
        if t.get("id") in ids:
            errs.append(f"trùng id {t.get('id')}")
        ids.add(t.get("id"))
        p = (t.get("pattern") or "").strip()
        if not p or not re.fullmatch(r"[\w .\-]+", p):
            errs.append(f"{t.get('id')}: mẫu chữ không hợp lệ '{p}'")
        if t.get("kind") not in ("ipa", "say"):
            errs.append(f"{t.get('id')}: kind phải là ipa hoặc say")
        if t.get("kind") == "ipa" and not (t.get("ipa") or "").strip():
            errs.append(f"{t.get('id')}: thiếu phiên âm IPA")
        if t.get("kind") == "say" and not (t.get("say") or "").strip():
            errs.append(f"{t.get('id')}: thiếu cách đọc")
        if t.get("kind") == "ipa" and re.search(r"[<>|]", t.get("ipa") or ""):
            errs.append(f"{t.get('id')}: IPA chứa ký tự cấm")
    c = lex.get("codes") or {}
    for p in c.get("prefixes", []):
        if not re.fullmatch(r"[A-Z][A-Z0-9]{0,5}", p):
            errs.append(f"tiền tố mã không hợp lệ '{p}' (chữ HOA, bắt đầu bằng chữ cái)")
        for ch in p:
            if ch.isalpha() and ch not in c.get("letters", {}):
                errs.append(f"thiếu cách đọc chữ '{ch}'")
    return errs


# ------------------------------------------------------------------ áp dụng
def _spoken_code(prefix: str, digits: str, suffix: str, c: dict) -> str:
    L, out = c.get("letters", LETTERS), []
    for ch in prefix:
        out.append(L[ch] if ch.isalpha() else DIGITS[ch])
    if c.get("pause_after_letters") and out:              # "dét tê, không một hai": ngắt nhẹ giữa phần chữ và phần số
        out[-1] += ","
    out += [DIGITS[d] for d in digits]                     # TỪNG chữ số -> giữ số 0 đứng đầu
    if suffix:
        out.append(L.get(suffix, suffix.lower()))
    return " ".join(out)


def _tokens_before(text: str, pos: int, n: int) -> list[str]:
    return re.findall(r"[\w]+", text[:pos].lower())[-n:]


def _size_hits(text: str, s: dict) -> list[dict]:
    """Size là TỪ NGUYÊN VẸN (không đụng chữ S trong 'BS2', 'SALE', 'XS', '5M'…) và chỉ áp khi:
    - có chữ ngữ cảnh (size / cỡ …) trong `window` từ phía trước, hoặc
    - nối tiếp ngay sau một size đã nhận (chỉ cách nhau dấu phẩy / 'và' / 'đến'…) khi "chain" bật.
    Chữ thường ('size s', 'size xl') chỉ nhận khi đứng NGAY sau chữ ngữ cảnh."""
    R = s["readings"]
    upper = {k.upper(): k for k in R}
    keys = sorted(upper, key=len, reverse=True)
    rx = re.compile(r"(?<![\w\-])(" + "|".join(re.escape(k) for k in keys) + r")(?![\w\-])", re.IGNORECASE)
    ctx = {w.lower() for w in s.get("context_words", [])}
    out, prev_end = [], None
    for m in rx.finditer(text):
        tok = m.group(1)
        key = upper[tok.upper()]
        before = _tokens_before(text, m.start(), int(s.get("window", 5)))
        if tok != tok.upper():                               # chữ thường: chỉ ngay sau "size"/"cỡ"
            ok = bool(before) and before[-1] in ctx
        else:
            ok = bool(ctx & set(before))
            if not ok and s.get("chain", True) and prev_end is not None:
                ok = bool(_SIZE_JOIN.match(text[prev_end:m.start()]))
        if ok:
            out.append({"start": m.start(), "end": m.end(), "src": tok, "rule": f"size {key}", "kind": "say",
                        "out": R[key], "prio": 1})
            prev_end = m.end()
        else:
            prev_end = None
    return out


def plan(text: str, lex: dict) -> list[dict]:
    """Các đoạn sẽ được đọc theo từ điển: [{start, end, src, rule, kind, out}] (không chồng nhau, theo thứ tự)."""
    hits = []
    c = lex.get("codes") or {}
    if c.get("enabled", True) and c.get("prefixes"):
        pref = "|".join(re.escape(p) for p in sorted(c["prefixes"], key=len, reverse=True))
        rx = re.compile(rf"(?<![A-Za-z0-9])({pref})-?(\d{{{c.get('min_digits', 2)},{c.get('max_digits', 6)}}})([A-Z])?(?![A-Za-z0-9])")
        for m in rx.finditer(text):
            hits.append({"start": m.start(), "end": m.end(), "src": m.group(0), "rule": f"mã {m.group(1)}", "kind": "say",
                         "out": _spoken_code(m.group(1), m.group(2), m.group(3) or "", c), "prio": 3})
    for t in lex.get("terms", []):
        if not t.get("enabled", True):
            continue
        flags = 0 if t.get("case_sensitive") else re.IGNORECASE
        tail = r"(?![^\W\d_])" if t.get("allow_digits_after") else r"(?!\w)"
        rx = re.compile(rf"(?<!\w){re.escape(t['pattern'])}{tail}", flags)
        for m in rx.finditer(text):
            digits_after = bool(re.match(r"\d", text[m.end():m.end() + 1]))
            hits.append({"start": m.start(), "end": m.end(), "src": m.group(0), "rule": t["id"], "kind": t["kind"],
                         "out": t.get("ipa") if t["kind"] == "ipa" else t.get("say"), "space_after": digits_after,
                         "prio": 2 + len(t["pattern"]) / 1000})
    s = lex.get("sizes") or {}
    if s.get("enabled", True) and s.get("readings"):
        hits += _size_hits(text, s)
    hits.sort(key=lambda h: (h["start"], -h["prio"], -(h["end"] - h["start"])))
    out, last = [], -1
    for h in hits:
        if h["start"] >= last:
            out.append(h)
            last = h["end"]
    return out


def apply(text: str, lex: dict, use_say_equivalent: bool = True) -> tuple[str, dict, list[dict]]:
    """-> (văn bản đưa vào bộ chuẩn hóa, {từ_giữ_chỗ: ipa}, các đoạn đã áp).
    use_say_equivalent: thay thuật ngữ "ipa" có say_equivalent bằng chính chữ Việt tương đương (đã kiểm phiên âm trùng IPA)."""
    errs = validate(lex)
    if errs:
        raise LexiconError("; ".join(errs))
    hits = plan(text, lex)
    ipa_to_ph: dict[str, str] = {}
    parts, pos = [], 0
    for h in hits:
        parts.append(text[pos:h["start"]])
        term = next((t for t in lex.get("terms", []) if t.get("id") == h["rule"]), {})
        if h["kind"] == "ipa" and use_say_equivalent and term.get("say_equivalent"):
            rep = term["say_equivalent"]
            h["via"] = "say_equivalent"
        elif h["kind"] == "ipa":
            ph = ipa_to_ph.setdefault(h["out"], PLACEHOLDERS[len(ipa_to_ph)])
            h["placeholder"] = ph
            rep = ph
        else:
            rep = h["out"]
        lead = " " if parts[-1] and not parts[-1][-1].isspace() and parts[-1][-1].isalnum() else ""
        nxt = hits[hits.index(h) + 1] if hits.index(h) + 1 < len(hits) else None
        dense = bool((lex.get("prosody") or {}).get("dense_pause") and nxt and not h.get("space_after")
                     and text[h["end"]:nxt["start"]].strip() == "")
        parts.append(lead + rep + ("," if dense else "") + (" " if h.get("space_after") else ""))
        if dense:
            h["pause_after"] = True                        # 2 thuật ngữ đứng sát nhau: ngắt nhẹ (dấu phẩy) cho rõ
        pos = h["end"]
    parts.append(text[pos:])
    return "".join(parts), {v: k for k, v in ipa_to_ph.items()}, hits


def sha(lex: dict) -> str:
    clean = {k: v for k, v in lex.items() if not k.startswith("_")}
    return hashlib.sha256(json.dumps(clean, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ lưu có phiên bản
class Store:
    """<dir>/lexicon_v0001.json … (KHÔNG BAO GIỜ ghi đè bản cũ), active.json, history.jsonl (chỉ ghi thêm)."""

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)

    def _write(self, p: Path, data) -> None:
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def _log(self, rec: dict) -> None:
        with open(self.root / "history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}, ensure_ascii=False) + "\n")

    def versions(self) -> list[int]:
        return sorted(int(p.stem.split("_v")[1]) for p in self.root.glob("lexicon_v*.json"))

    def path(self, v: int) -> Path:
        return self.root / f"lexicon_v{v:04d}.json"

    def ensure(self) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.versions():
            return self.save(copy.deepcopy(DEFAULT), "từ điển mặc định (khảo sát 2026-10-26)")
        return self.active_version()

    def active_version(self) -> int:
        a = self.root / "active.json"
        if a.exists():
            return int(json.loads(a.read_text(encoding="utf-8"))["version"])
        v = self.versions()
        if not v:
            raise LexiconError("chưa có từ điển")
        return v[-1]

    def load(self, v: int | None = None) -> dict:
        v = v or self.active_version()
        d = json.loads(self.path(v).read_text(encoding="utf-8"))
        d["_version"] = v
        return d

    def save(self, lex: dict, note: str) -> int:
        lex = {k: v for k, v in lex.items() if not k.startswith("_")}
        errs = validate(lex)
        if errs:
            raise LexiconError("; ".join(errs))
        self.root.mkdir(parents=True, exist_ok=True)
        v = (self.versions() or [0])[-1] + 1
        lex = {**lex, "note": note, "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        p = self.path(v)
        if p.exists():
            raise LexiconError(f"{p.name} đã tồn tại — không ghi đè")
        self._write(p, lex)
        prev = self.active_version() if (self.root / "active.json").exists() else None
        self._write(self.root / "active.json", {"version": v, "sha256": sha(lex)})
        self._log({"action": "save", "version": v, "from": prev, "note": note, "sha256": sha(lex)})
        return v

    def activate(self, v: int, reason: str) -> int:
        if v not in self.versions():
            raise LexiconError(f"không có phiên bản {v}")
        prev = self.active_version()
        self._write(self.root / "active.json", {"version": v, "sha256": sha(self.load(v))})
        self._log({"action": "activate", "version": v, "from": prev, "note": reason})
        return v

    def undo(self) -> int:
        """Quay về phiên bản đang dùng TRƯỚC lần đổi gần nhất (không xóa bản nào)."""
        hist = [json.loads(l) for l in (self.root / "history.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        cur = self.active_version()
        for h in reversed(hist):
            if h.get("version") == cur and h.get("from"):
                return self.activate(int(h["from"]), f"hoàn tác (từ v{cur})")
        raise LexiconError("không có gì để hoàn tác")
