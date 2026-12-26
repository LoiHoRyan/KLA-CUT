"""Từ điển thương hiệu / tên sản phẩm / mã hàng (dùng chung mọi dự án): ~/.klacut/glossary.json

Mỗi mục: {id, term (cách viết đúng), variants (các cách Whisper hay nghe sai), pronounce (cách đọc cho TTS, tùy chọn),
          kind: brand|product|sku|other, note}
- Sửa lời nhận dạng: thay mọi biến thể sai -> term (không phân biệt hoa thường, nguyên cụm từ).
- Khi tạo giọng: term -> pronounce (nếu có), ví dụ "CF-01" -> "xê ép không một".
Ghi file nguyên tử, giữ bản trước ở glossary.bak.json.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from ...util import home_dir

KINDS = {"brand": "Thương hiệu", "product": "Tên sản phẩm", "sku": "Mã hàng", "other": "Khác"}


def path() -> Path:
    return home_dir() / "glossary.json"


def load() -> list[dict]:
    f = path()
    if not f.exists():
        return []
    return json.loads(f.read_text(encoding="utf-8")).get("entries", [])


def _save(entries: list[dict]) -> None:
    f = path()
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists():
        f.with_name("glossary.bak.json").write_bytes(f.read_bytes())
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema": 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "entries": entries},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def _clean_list(v) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[;,\n]", v)
    return [x.strip() for x in (v or []) if x and x.strip()]


def add(term: str, variants=None, pronounce: str = "", kind: str = "brand", note: str = "", eid: str | None = None) -> dict:
    term = (term or "").strip()
    if not term:
        raise ValueError("Cần 'term' (cách viết đúng)")
    if kind not in KINDS:
        raise ValueError(f"kind phải là một trong {list(KINDS)}")
    entries = load()
    var = [v for v in _clean_list(variants) if v.lower() != term.lower()]
    for e in entries:
        if e["id"] != eid and e["term"].lower() == term.lower():
            eid = e["id"]                       # cùng từ -> cập nhật mục cũ, gộp biến thể, giữ cách viết đã lưu
            term = e["term"]
            var = sorted(set(e.get("variants", [])) | set(var), key=str.lower)
            pronounce = pronounce or e.get("pronounce", "")
    rec = {"id": eid or "g_" + uuid.uuid4().hex[:6], "term": term, "variants": var,
           "pronounce": (pronounce or "").strip(), "kind": kind, "note": (note or "").strip()}
    entries = [e for e in entries if e["id"] != rec["id"]] + [rec]
    _save(entries)
    return rec


def remove(eid: str) -> None:
    entries = load()
    if not any(e["id"] == eid for e in entries):
        raise KeyError(f"Không có mục {eid}")
    _save([e for e in entries if e["id"] != eid])


def _rx(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![\w])" + re.escape(phrase) + r"(?![\w])", re.IGNORECASE)


def correct(text: str, entries: list[dict] | None = None) -> tuple[str, list[dict]]:
    """Sửa lời nhận dạng: biến thể sai -> cách viết đúng. Trả (văn bản mới, danh sách thay đổi)."""
    entries = load() if entries is None else entries
    changes = []
    # biến thể dài trước để "com pho rờ" không bị "com pho" ăn trước
    pairs = sorted(((v, e["term"]) for e in entries for v in e.get("variants", [])), key=lambda x: -len(x[0]))
    for wrong, right in pairs:
        rx = _rx(wrong)
        if rx.search(text):
            n = len(rx.findall(text))
            text = rx.sub(right, text)
            changes.append({"from": wrong, "to": right, "count": n})
    return text, changes


def for_tts(text: str, entries: list[dict] | None = None) -> str:
    """Cách đọc cho TTS: term -> pronounce (nếu có)."""
    entries = load() if entries is None else entries
    for e in sorted(entries, key=lambda e: -len(e["term"])):
        if e.get("pronounce"):
            text = _rx(e["term"]).sub(e["pronounce"], text)
    return text


def whisper_prompt(entries: list[dict] | None = None, limit: int = 40) -> str:
    """Gợi ý từ vựng cho Whisper (initial_prompt) khi nhận dạng lại."""
    entries = load() if entries is None else entries
    return ", ".join(e["term"] for e in entries[:limit])
