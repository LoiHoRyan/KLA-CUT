"""Kịch bản cho Nhân bản video: AI (Codex / Claude Code / Antigravity / local) viết M kịch bản khác nhau cho 1 sản
phẩm; chat để sửa cả bảng; viết lại 1 dòng. Bảng lưu trong lô: b["scripts"] = [{hook, body, cta}], b["script_chat"]."""
from __future__ import annotations

import ast
import json
import re

from . import agent_text as AT
from . import nhanban as NB

WPS = 2.8


def words_for(seconds: float) -> int:
    return int(round(seconds * WPS))


def _product(b: dict) -> str:
    p = b.get("product") or {}
    return "\n".join(x for x in (f"Tên: {p.get('name') or '(chưa nhập)'}", f"Giá: {p.get('price')}" if p.get("price")
                                 else "", f"Điểm nổi bật:\n{p.get('points')}" if p.get("points") else "",
                                 f"Ghi chú: {p.get('notes')}" if p.get("notes") else "") if x)


RULES = ("- Viết tiếng Việt có dấu, giọng bán hàng tự nhiên kiểu TikTok Shop, xưng 'mình' gọi 'mọi người' / 'cả nhà'.\n"
         "- Mỗi kịch bản = hook (1 câu mở đầu gây chú ý, 3 giây đầu) + body (2–5 câu nói về sản phẩm) + cta (1 câu kêu "
         "gọi mua).\n- CÁC KỊCH BẢN PHẢI KHÁC NHAU THẬT: góc nhìn khác (nỗi đau, so sánh, trải nghiệm, khuyến mãi, quà "
         "tặng, độ bền, thẩm mỹ…), hook không trùng ý, câu chữ không lặp.\n- Không bịa thông số / giá / khuyến mãi không "
         "có trong thông tin sản phẩm; không nói xấu thương hiệu khác; không cam kết sai sự thật.\n"
         "- Mỗi câu kết thúc bằng dấu chấm / chấm than / chấm hỏi (app tách câu để đọc giọng và làm phụ đề).")


def prompt_all(b: dict, message: str = "") -> str:
    o = b["opts"]
    n = o["count"]
    wmin, wmax = words_for(o["dmin"] * 0.85), words_for(o["dmax"] * 0.85)
    cur = b.get("scripts") or []
    hist = "\n".join(f"- {m['role']}: {m['text']}" for m in (b.get("script_chat") or [])[-8:])
    src = source_speech(b)
    return (f"Bạn là người viết kịch bản video bán hàng ngắn. Viết {n} kịch bản cho sản phẩm dưới đây.\n\n"
            f"THÔNG TIN SẢN PHẨM\n{_product(b)}\n\nYÊU CẦU\n{RULES}\n- Mỗi kịch bản khoảng {wmin}–{wmax} chữ "
            f"(đọc {o['dmin']:.0f}–{o['dmax']:.0f} giây).\n"
            + (f"\nLỜI THOẠI GỐC TRONG CÁC VIDEO NGUỒN (tư liệu: lấy ý, thông tin thật, cách nói; VIẾT LẠI thành "
               f"các kịch bản khác nhau, không chép nguyên văn cả đoạn)\n{src}\n" if src else "")
            + refs_text(b)
            + (f"\nTRAO ĐỔI TRƯỚC\n{hist}\n" if hist else "")
            + (f"\nBẢNG HIỆN TẠI (sửa theo yêu cầu mới, giữ dòng không cần đổi)\n"
               f"{json.dumps({'scripts': cur}, ensure_ascii=False)}\n" if cur else "")
            + (f"\nYÊU CẦU MỚI CỦA TÔI: {message}\n" if message else "")
            + f'\nCHỈ TRẢ VỀ 1 OBJECT JSON: {{"scripts": [{{"hook": "...", "body": "...", "cta": "..."}}, ...]}} '
              f"đúng {n} phần tử.")


def refs_text(b: dict) -> str:
    """Mẫu video bán chạy trên TikTok (TikToday) người dùng chọn: học cách mở đầu, nhịp, góc bán — không chép."""
    refs = b.get("refs") or []
    if not refs:
        return ""
    from .tiktoday import fmt_num
    lines = [f"- [{fmt_num(r.get('plays'))} lượt xem, {fmt_num(r.get('likes'))} tim] {r.get('description', '').strip()}"
             + (f"  #{' #'.join(r['hashtags'])}" if r.get("hashtags") else "") for r in refs[:15]]
    return ("\nMẪU VIDEO BÁN CHẠY TRÊN TIKTOK (Dữ liệu: TikToday — học kiểu câu mở đầu, góc bán, cách kêu gọi; "
            "KHÔNG chép nguyên câu, không nhắc tên kênh khác)\n" + "\n".join(lines) + "\n")


def source_speech(b: dict) -> str:
    """Lời thoại gốc (Whisper) nếu người dùng bật 'Cho AI dùng lời thoại gốc'."""
    if not b.get("use_source_speech", True):
        return ""
    from .nhanban_scan import transcript
    return transcript(b, max_chars=6000)


def prompt_one(b: dict, i: int, note: str = "") -> str:
    o = b["opts"]
    others = [s["hook"] for k, s in enumerate(b.get("scripts") or []) if k != i]
    return (f"Viết LẠI kịch bản số {i + 1} cho sản phẩm dưới đây, khác hẳn các hook đã có.\n\nTHÔNG TIN SẢN PHẨM\n"
            f"{_product(b)}\n\nYÊU CẦU\n{RULES}\n- Khoảng {words_for(o['dmin'] * 0.85)}–{words_for(o['dmax'] * 0.85)} chữ.\n"
            f"- Hook đã có (KHÔNG lặp ý): {json.dumps(others, ensure_ascii=False)}\n"
            + (f"- Ghi chú: {note}\n" if note else "")
            + (f"\nLỜI THOẠI GỐC (tư liệu, viết lại không chép nguyên văn)\n{source_speech(b)}\n" if source_speech(b) else "")
            + '\nCHỈ TRẢ VỀ 1 OBJECT JSON: {"hook": "...", "body": "...", "cta": "..."}')


# ------------------------------------------------------------------ đọc kịch bản dán từ ChatGPT / AI (chịu được lỗi vặt)
_QUOTES = {"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2033": '"', "\uff02": '"',
           "\u2018": "'", "\u2019": "'", "\u201a": "'"}
_LABELS = {"hook": "hook", "mở đầu": "hook", "mo dau": "hook", "câu mở đầu": "hook",
           "body": "body", "thân": "body", "than": "body", "nội dung": "body", "thân bài": "body",
           "cta": "cta", "kêu gọi": "cta", "keu goi": "cta", "kêu gọi mua": "cta", "chốt": "cta"}


def parse_scripts(text: str):
    """JSON (kể cả dấu ngoặc kép cong, khóa không ngoặc, ngoặc đơn, dấu phẩy thừa, khối ```json```) hoặc văn bản
    dạng 'Hook: … / Thân: … / CTA: …'. Trả object JSON (dict / list). Lỗi -> AskError có hướng dẫn."""
    t = (text or "").strip()
    for k, v in _QUOTES.items():
        t = t.replace(k, v)
    m = re.search(r"```(?:json|JSON)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    cands = [t]
    m = re.search(r"[\[{].*[\]}]", t, re.S)
    if m and m.group(0) != t:
        cands.append(m.group(0))
    for c in cands:
        c2 = re.sub(r",\s*([}\]])", r"\1", c)
        tries = (c2, re.sub(r'([{,]\s*)([A-Za-z_][\w]*)\s*:', r'\1"\2":', c2))
        for attempt in tries:
            try:
                return json.loads(attempt)
            except ValueError:
                pass
        for attempt in tries:                       # ngoặc đơn kiểu Python (có thể kèm khóa không ngoặc)
            try:
                py = re.sub(r"\btrue\b", "True", re.sub(r"\bfalse\b", "False", re.sub(r"\bnull\b", "None", attempt)))
                v = ast.literal_eval(py)
                if isinstance(v, (dict, list)):
                    return v
            except (ValueError, SyntaxError):
                pass
    rows = _parse_labeled(t)
    if rows:
        return {"scripts": rows}
    raise AT.AskError("Không đọc được kịch bản đã dán. Trong ChatGPT, bấm nút Copy ở góc khối code JSON (đừng bôi đen "
                      "chữ), rồi bấm lại 'Dán JSON kịch bản…'.")


def _parse_labeled(t: str) -> list[dict]:
    """'Hook: … Thân: … CTA: …' (mỗi bản bắt đầu bằng Hook)."""
    rows, cur, key = [], {}, None
    pat = re.compile(r"^\s*(?:[-*•]|\d+[.)])?\s*\**\s*(" + "|".join(sorted(map(re.escape, _LABELS), key=len, reverse=True))
                     + r")\s*\**\s*[:：]\s*\**\s*(.*)$", re.I)
    for line in t.splitlines():
        m = pat.match(line)
        if m:
            key = _LABELS[m.group(1).lower()]
            if key == "hook" and cur.get("hook"):
                rows.append(cur)
                cur = {}
            cur[key] = (cur.get(key, "") + " " + m.group(2)).strip()
        elif key and line.strip() and not re.match(r"^\s*(?:#|bản\s*\d|kịch bản\s*\d)", line, re.I):
            cur[key] = (cur.get(key, "") + " " + line.strip()).strip()
    if cur.get("hook"):
        rows.append(cur)
    return [r for r in rows if r.get("hook") and r.get("body")]


def _clean(s: dict) -> dict:
    return {k: " ".join(str(s.get(k) or "").split()) for k in ("hook", "body", "cta")}


def generate(b: dict, engine: str, message: str = "", on_progress=None, runner=None) -> list[dict]:
    text = AT.ask(engine, prompt_all(b, message), NB.batch_dir(b["project_dir"], b["id"]) / "ai", on_progress, runner)
    data = AT.parse_json(text)
    rows = [_clean(x) for x in (data.get("scripts") if isinstance(data, dict) else data) or [] if isinstance(x, dict)]
    rows = [r for r in rows if r["hook"] and r["body"]]
    if not rows:
        raise AT.AskError("AI không trả kịch bản hợp lệ:\n" + text[:500])
    chat = b.setdefault("script_chat", [])
    if message:
        chat.append({"role": "tôi", "text": message})
    chat.append({"role": "AI", "text": f"Đã viết {len(rows)} kịch bản ({AT.ENGINES.get(engine, engine)})."})
    b["scripts"] = rows
    NB.save(b)
    return rows


def rewrite(b: dict, i: int, engine: str, note: str = "", on_progress=None, runner=None) -> dict:
    text = AT.ask(engine, prompt_one(b, i, note), NB.batch_dir(b["project_dir"], b["id"]) / "ai", on_progress, runner)
    row = _clean(AT.parse_json(text))
    if not row["hook"] or not row["body"]:
        raise AT.AskError("AI không trả kịch bản hợp lệ")
    b["scripts"][i] = row
    NB.save(b)
    return row


def text_of(s: dict) -> str:
    return "\n".join(x.strip() for x in (s.get("hook"), s.get("body"), s.get("cta")) if (x or "").strip())


def handoff(b: dict) -> str:
    """Prompt copy ra ChatGPT ngoài: trả JSON cùng khuôn để dán lại."""
    return prompt_all(b) + "\n\n(Tôi sẽ dán JSON bạn trả về vào KLACUT — nút 'Dán JSON kịch bản'.)"


def paste_one(b: dict, i: int, text: str) -> dict:
    """Dán kết quả 'viết lại 1 dòng' (JSON {hook, body, cta}) vào dòng i."""
    data = parse_scripts(text)
    if isinstance(data, dict) and isinstance(data.get("scripts"), list) and data["scripts"]:
        data = data["scripts"][0]
    row = _clean(data if isinstance(data, dict) else {})
    if not row["hook"] or not row["body"]:
        raise AT.AskError("Không thấy hook / body trong JSON đã dán")
    b["scripts"][i] = row
    NB.save(b)
    return row


def looks_like(text: str) -> str | None:
    """'all' nếu clipboard là bảng kịch bản, 'one' nếu là 1 kịch bản, None nếu không phải."""
    low = (text or "").lower()
    if "hook" not in low and "mở đầu" not in low:
        return None
    try:
        data = parse_scripts(text)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(data, dict) and isinstance(data.get("scripts"), list) or isinstance(data, list):
        return "all"
    return "one" if isinstance(data, dict) and data.get("hook") else None


def paste(b: dict, text: str) -> list[dict]:
    data = parse_scripts(text)
    rows = [_clean(x) for x in (data.get("scripts") if isinstance(data, dict) else data) or [] if isinstance(x, dict)]
    rows = [r for r in rows if r["hook"] and r["body"]]
    if not rows:
        raise AT.AskError("Không thấy kịch bản trong JSON đã dán")
    b["scripts"] = rows
    NB.save(b)
    return rows
