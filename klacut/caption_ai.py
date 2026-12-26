"""AI chia thẻ phụ đề "chữ 2 tầng": hiểu nghĩa câu để ngắt thẻ đúng chỗ và chọn đúng cụm trọng tâm làm chữ chính.

Dùng API key đã cài trong KLACUT (Claude / GPT / Gemini qua llm.LLM). AI chỉ ĐÁNH DẤU, không được sửa chữ:
kết quả của từng dòng phải giữ nguyên đúng từng chữ, nếu khác thì bỏ dòng đó (giữ cách chia tự động).
Kết quả lưu vào mục phụ đề dạng item["cards"] (xem caption_cards.valid_spec) — sửa tay được trong ô SRT."""
from __future__ import annotations

import json
import os
import re
import sys

from .caption_cards import parse_markup

BATCH = 60

SYSTEM = """Bạn là biên tập viên phụ đề video ngắn tiếng Việt (TikTok/Reels) kiểu "chữ 2 tầng": mỗi THẺ hiện 1 cụm
ý; trong thẻ có CHỮ CHÍNH in hoa thật to (trọng tâm) và phần còn lại là chữ phụ nhỏ.
Nhiệm vụ: với mỗi dòng lời thoại, đánh dấu cách chia thẻ và chữ chính.
QUY TẮC BẮT BUỘC:
1. Giữ NGUYÊN từng chữ, đúng thứ tự, đúng dấu câu, đúng hoa/thường. Không thêm, bớt, sửa, gộp hay tách chữ.
2. Ngắt thẻ bằng " / " (dấu gạch chéo có dấu cách hai bên). Mỗi thẻ 2–7 chữ (tiếng), là MỘT cụm ý trọn vẹn đọc liền
   một hơi. Ngắt ở chỗ người nói tự nhiên ngừng: sau dấu câu, giữa hai vế, trước liên từ (nhưng, và, để, vì, nên...).
3. KHÔNG BAO GIỜ tách đôi: từ ghép (tư vấn, cầu lông, lo lắng, khởi động...), cụm danh từ (áo cầu lông, bụi bẩn),
   số điện thoại, giá tiền (299k, 1 triệu 2), tên riêng / thương hiệu / tên miền, cụm động từ + bổ ngữ ngắn.
4. Trong MỖI thẻ bọc đúng 1 cụm chữ chính bằng dấu sao: *...*. Chữ chính = 1–4 chữ LIỀN NHAU mang ý quan trọng
   nhất của thẻ: điều người xem cần nhớ (sản phẩm, đặc điểm, lợi ích, con số, giá, cảm xúc mạnh, lời kêu gọi).
   Không chọn hư từ (là, thì, mà, của, và, nhé...) làm chữ chính. Ưu tiên chữ chính ở CUỐI thẻ (phần trước là chữ
   phụ dẫn vào); chỉ đặt ở giữa khi thật cần.
5. Chữ chính KHÔNG là động từ dẫn chuyện (bảo, nói, kể, là, có) hay đại từ; phần lớn thẻ nên có 1–3 chữ phụ dẫn
   vào trước chữ chính.
6. Trả kết quả bằng công cụ tra_ket_qua, đủ mọi dòng, giữ đúng số thứ tự i.
VÍ DỤ:
- "Nhưng điều khiến chúng ta lo lắng nhất chính là bụi bẩn bám trên áo cầu lông." ->
  "Nhưng điều khiến chúng ta *lo lắng nhất* / chính là *bụi bẩn* / bám trên *áo cầu lông.*"
- "Vào example.com xem mẫu, hoặc gọi 090 000 0000 để shop tư vấn size nhé!" ->
  "Vào example.com *xem mẫu,* / hoặc gọi *090 000 0000* / để shop *tư vấn size* nhé!"
- "Mới khởi động còn bảo đánh nhẹ thôi nha." -> "Mới *khởi động* / còn bảo *đánh nhẹ thôi* nha."
"""

TOOL = {"name": "tra_ket_qua", "description": "Trả kết quả chia thẻ cho mọi dòng",
        "parameters": {"type": "object", "properties": {"lines": {"type": "array", "items": {
            "type": "object", "properties": {"i": {"type": "integer"}, "markup": {"type": "string"}},
            "required": ["i", "markup"]}}}, "required": ["lines"]}}


def enabled() -> bool:
    return os.environ.get("KLACUT_CAPTION_AI", "1") not in ("0", "false", "no")


def _same_words(a: str, b: str) -> bool:
    return a.split() == b.split()


def _ask(llm, texts: list[str]) -> dict[int, str]:
    body = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    r = llm.chat(SYSTEM, [{"role": "user", "text": "Các dòng lời thoại:\n" + body}], [TOOL], max_tokens=8000)
    lines = None
    for c in r.get("tool_calls") or []:
        if c.get("name") == "tra_ket_qua":
            lines = (c.get("args") or {}).get("lines")
    if lines is None:                                       # một số model trả JSON trong text
        m = re.search(r"\{.*\}", r.get("text") or "", re.S)
        if m:
            try:
                lines = json.loads(m.group(0)).get("lines")
            except ValueError as e:
                print(f"[caption_ai] AI trả JSON hỏng: {e}", file=sys.stderr)
    out = {}
    for x in lines or []:
        try:
            out[int(x["i"]) - 1] = str(x["markup"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _groups(items: list[dict], idx: list[int], max_words: int = 30) -> list[list[int]]:
    """Gộp các mục phụ đề liền nhau thành CÂU (Whisper / bộ chia cũ hay cắt giữa câu, kể cả giữa từ ghép):
    nối khi mục trước chưa hết câu (. ? ! …) và khoảng nghỉ ≤ 0,8 s, tối đa ~30 chữ."""
    out, cur = [], []
    sset = set(idx)
    for i in sorted(idx):
        if cur:
            prev = items[cur[-1]]
            gap = float(items[i]["start"]) - float(prev["end"])
            n = sum(len(items[j]["text"].split()) for j in cur) + len(items[i]["text"].split())
            if (i - 1 in sset and cur[-1] == i - 1 and not prev["text"].rstrip().endswith((".", "?", "!", "…"))
                    and gap <= 0.8 and n <= max_words):
                cur.append(i)
                continue
            out.append(cur)
        cur = [i]
    if cur:
        out.append(cur)
    return out


def make_llm():
    """Nhà cung cấp AI cho việc chia thẻ: cấu hình riêng "caption_ai": {"provider", "model"} trong config.json
    (vd. OpenAI gpt-5-mini cho nhanh) — không có thì dùng nhà cung cấp chung của KLACUT (Mốc 5: không tự chuyển)."""
    from .llm import LLM
    from .util import api_key, load_config
    cfg = load_config()
    c = cfg.get("caption_ai") or {}
    if c.get("provider"):
        if not api_key(c["provider"], cfg):            # Mốc 5: không tự chuyển sang nhà cung cấp khác
            raise RuntimeError(f"Thẻ chữ AI đang chọn {c['provider']} nhưng chưa có API key — nhập key hoặc chọn nguồn "
                               "khác ở Công cụ › AI & Chi phí")
        return LLM(c["provider"], c.get("model") or cfg["models"][c["provider"]], api_key(c["provider"], cfg))
    return LLM.from_config()


def compute(items: list[dict], only: list[int] | None = None, llm=None) -> tuple[list[dict], dict]:
    """Chạy AI trên BẢN SAO (không giữ dự án trong lúc chờ mạng). Trả (danh sách mục mới, thống kê)."""
    import copy
    new = copy.deepcopy(items)
    r = ai_cards(new, llm=llm, only=only)
    return new, r


def ai_cards(items: list[dict], llm=None, only: list[int] | None = None) -> dict:
    """Chia thẻ bằng AI (sửa danh sách items tại chỗ). only = chỉ số các mục cần làm.
    Các mục bị cắt giữa câu được gộp lại thành 1 câu trước khi gửi AI (giữ mốc từng từ)."""
    from .subtitles import split_words
    idx = [i for i in (only if only is not None else range(len(items))) if (items[i].get("text") or "").strip()]
    if not idx:
        return {"ok": 0, "rejected": 0, "total": 0}
    if llm is None:
        llm = make_llm()
    groups = _groups(items, idx)
    from .ai_hub import cost
    task = cost.llm_task(getattr(llm, "provider", "?"), getattr(llm, "model", "?"),
                         f"Chia thẻ chữ phụ đề bằng AI ({len(idx)} dòng)", "nội dung chữ của các dòng phụ đề",
                         chars=sum(len(items[i].get("text") or "") for i in idx) + 1500 * len(groups),
                         max_requests=max(1, -(-len(groups) // BATCH)))
    with cost.ensure(task):
        return _ai_cards_groups(items, groups, llm, idx)


def _ai_cards_groups(items, groups, llm, idx):
    from .subtitles import split_words
    merged = []
    for g in groups:
        ws = [w for i in g for w in split_words(items[i])]
        merged.append({"start": items[g[0]]["start"], "end": items[g[-1]]["end"],
                       "text": " ".join(items[i]["text"].strip() for i in g), "words": ws})
    ok = bad = 0
    result: dict[int, dict] = {}
    for k in range(0, len(groups), BATCH):
        part = list(range(k, min(len(groups), k + BATCH)))
        got = _ask(llm, [" ".join(merged[gi]["text"].split()) for gi in part])
        for j, gi in enumerate(part):
            mk = got.get(j)
            clean, spec = parse_markup(mk) if mk else ("", None)
            if spec is None or not _same_words(clean, merged[gi]["text"]):
                bad += 1                                    # AI sửa chữ / thiếu dòng -> bỏ, giữ cách chia tự động
                continue
            result[gi] = dict(merged[gi], cards=spec)
            ok += 1
    if result:
        first = {groups[gi][0]: gi for gi in result}
        drop = {i for gi in result for i in groups[gi]}
        new = []
        for i, it in enumerate(items):
            if i in first:
                new.append(result[first[i]])
            elif i not in drop:
                new.append(it)
        items[:] = new
    return {"ok": ok, "rejected": bad, "total": len(groups), "merged_from": len(idx),
            "provider": getattr(llm, "provider", None), "model": getattr(llm, "model", None)}


def pending(p: dict) -> list[int]:
    """Các câu cần AI chia (kiểu đang dùng là chữ 2 tầng, AI bật, câu chưa có cách chia)."""
    if (p["captions"].get("style") or {}).get("effect") != "card" or not enabled():
        return []
    return [i for i, it in enumerate(p["captions"]["items"]) if (it.get("text") or "").strip() and not it.get("cards")]
