"""Mốc 6 – Không để API key lọt vào dự án / báo cáo / bản sao lưu phiên bản / bộ cài.

Nhận diện bằng (1) mẫu khóa phổ biến và (2) so khớp CHÍNH các key đã cài trên máy (đọc trong bộ nhớ, không in, không
ghi log). Chỉ trả về SỐ LƯỢNG và tên nhà cung cấp — không bao giờ trả lại giá trị key.
"""
from __future__ import annotations

import json
import re

PATTERNS = [
    ("anthropic", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{32,}")),
    ("gemini", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
]
MASK = "«đã ẩn khóa»"


def _known_keys() -> list[tuple[str, str]]:
    out = []
    try:
        from .ai_hub import keys as K
        for p in (*K.LLM_PROVIDERS, "elevenlabs"):
            k = K.get(p)
            if k and len(k) >= 16:
                out.append((p, k))
    except Exception:                     # máy không có DPAPI / chưa cài key: chỉ dùng mẫu
        return out
    return out


def scan_text(text: str, known: list | None = None) -> list[str]:
    """Danh sách nhà cung cấp có key xuất hiện trong văn bản (có thể lặp)."""
    hits = [name for name, rx in PATTERNS for _ in rx.finditer(text or "")]
    for p, k in (known if known is not None else _known_keys()):
        if k in (text or ""):
            hits.append(p)
    return hits


def scrub_text(text: str, known: list | None = None) -> tuple[str, int]:
    n = 0
    for p, k in (known if known is not None else _known_keys()):
        if k in text:
            n += text.count(k)
            text = text.replace(k, MASK)
    for _name, rx in PATTERNS:
        text, c = rx.subn(MASK, text)
        n += c
    return text, n


def scrub(obj, known: list | None = None):
    """Bản sao đã ẩn key của một đối tượng JSON. Trả (obj, số chỗ đã ẩn)."""
    s, n = scrub_text(json.dumps(obj, ensure_ascii=False), known)
    return (json.loads(s) if n else obj), n
