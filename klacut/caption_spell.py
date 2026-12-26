"""Sửa chính tả phụ đề bằng AI (nút "Sửa chính tả AI"). Chạy trên BẢN SAO, chỉ nhận câu AI trả về khi GIỮ ĐÚNG SỐ CHỮ
(nên mốc từng từ, giờ, phân tầng Tầng 1 / Tầng 2 của câu đều giữ nguyên); câu AI đổi số chữ bị bỏ, giữ nguyên bản gốc."""
from __future__ import annotations

import copy
import json
import re
import sys

from . import subtitle_tiers as ST

BATCH = 60

SYSTEM = """Bạn là biên tập viên tiếng Việt cho phụ đề video bán hàng / review / thể thao. Phụ đề do nhận dạng giọng nói
tạo ra nên có lỗi chính tả. Việc của bạn: SỬA LỖI CHÍNH TẢ trong từng dòng.
QUY TẮC BẮT BUỘC:
1. GIỮ NGUYÊN SỐ CHỮ (các chữ cách nhau bằng dấu cách) và đúng thứ tự: không thêm, bớt, gộp hay tách chữ.
2. Chỉ sửa: sai dấu / sai chữ (vd. "giải" - "dải"), viết hoa tên riêng / đầu câu, dấu câu rõ ràng bị thiếu hoặc thừa.
3. Không viết lại câu, không đổi nghĩa, không dịch, không "làm mượt" văn nói.
4. Giữ nguyên tên thương hiệu, tên miền, số điện thoại, giá tiền, từ tiếng Anh (KLACUT, key, free, app...).
5. Dòng đã đúng thì trả lại y nguyên.
6. Trả kết quả bằng công cụ tra_ket_qua, đủ mọi dòng, giữ đúng số thứ tự i."""

TOOL = {"name": "tra_ket_qua", "description": "Trả các dòng đã sửa chính tả",
        "parameters": {"type": "object", "properties": {"lines": {"type": "array", "items": {
            "type": "object", "properties": {"i": {"type": "integer"}, "text": {"type": "string"}},
            "required": ["i", "text"]}}}, "required": ["lines"]}}


def _ask(llm, texts: list[str]) -> dict[int, str]:
    body = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    r = llm.chat(SYSTEM, [{"role": "user", "text": "Các dòng phụ đề:\n" + body}], [TOOL], max_tokens=8000)
    lines = None
    for c in r.get("tool_calls") or []:
        if c.get("name") == "tra_ket_qua":
            lines = (c.get("args") or {}).get("lines")
    if lines is None:
        m = re.search(r"\{.*\}", r.get("text") or "", re.S)
        if m:
            try:
                lines = json.loads(m.group(0)).get("lines")
            except ValueError as e:
                print(f"[caption_spell] AI trả JSON hỏng: {e}", file=sys.stderr)
    out = {}
    for x in lines or []:
        try:
            out[int(x["i"]) - 1] = str(x["text"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def apply_fixes(items: list[dict], idx: list[int], got: dict[int, str]) -> tuple[int, int]:
    """Ghi các câu đã sửa vào `items` (tại chỗ). Trả (số câu đổi, số câu bị từ chối vì AI đổi số chữ)."""
    changed = rejected = 0
    for j, gi in enumerate(idx):
        new = got.get(j)
        if new is None:
            continue
        old = items[gi].get("text") or ""
        new = " ".join(new.split())
        if not new or new == " ".join(old.split()):
            continue
        if len(new.split()) != len(old.split()):
            rejected += 1
            continue
        items[gi] = ST.set_text(items[gi], new)
        changed += 1
    return changed, rejected


def compute(items: list[dict], only: list[int] | None = None, llm=None) -> tuple[list[dict], dict]:
    """Trả (mục mới, thống kê). Chạy được trong luồng nền (không đụng giao diện)."""
    new = copy.deepcopy(items)
    idx = [i for i in (only if only is not None else range(len(new))) if (new[i].get("text") or "").strip()]
    if not idx:
        return new, {"changed": 0, "rejected": 0, "total": 0}
    if llm is None:
        from .caption_ai import make_llm
        llm = make_llm()
    from .ai_hub import cost
    task = cost.llm_task(getattr(llm, "provider", "?"), getattr(llm, "model", "?"),
                         f"Sửa chính tả phụ đề bằng AI ({len(idx)} dòng)", "nội dung chữ của các dòng phụ đề",
                         chars=sum(len(new[i].get("text") or "") for i in idx) + 1200 * (-(-len(idx) // BATCH)),
                         max_requests=max(1, -(-len(idx) // BATCH)))
    changed = rejected = 0
    with cost.ensure(task):
        for k in range(0, len(idx), BATCH):
            part = idx[k:k + BATCH]
            got = _ask(llm, [" ".join((new[i].get("text") or "").split()) for i in part])
            c, r = apply_fixes(new, part, got)
            changed += c
            rejected += r
    return new, {"changed": changed, "rejected": rejected, "total": len(idx),
                 "provider": getattr(llm, "provider", None), "model": getattr(llm, "model", None)}
