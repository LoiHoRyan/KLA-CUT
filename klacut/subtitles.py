"""Tao file ASS (caption + chu tren hinh) va doc/ghi SRT. Dung chung cho render."""
from __future__ import annotations

import re

PUNCT_END = (".", "?", "!", "…")


def _norm(w: str) -> str:
    return re.sub(r"[^\w%]", "", w.lower())


def _cap_style(cs: dict, sc) -> str:
    box = bool(cs.get("box"))
    outc = ass_color(cs.get("box_color") or "#000000", int((1 - float(cs.get("box_opacity", 0.6))) * 255)) if box \
        else ass_color(cs["outline_color"])
    from .fonts import ass_name
    return (f"Style: Cap,{ass_name(cs.get('font'))},{sc(cs['size'])},{ass_color(cs['color'])},{ass_color(cs['highlight'])},"
            f"{outc},&H64000000,{-1 if cs['bold'] else 0},0,0,0,100,100,0,0,{3 if box else 1},"
            f"{sc(14) if box else sc(cs['outline'])},{sc(cs['shadow'])},{_align(cs['position'])},{sc(60)},{sc(60)},"
            f"{sc(cs['margin_v'])},1)")


_STOP = set("và là của thì mà này kia đó cái những các một có cho với để được không rất cũng nhé nha ạ à ơi ở trong "
            "mình bạn mọi người tôi em anh chị nó họ ta chúng thế vậy nào gì luôn rồi đã đang sẽ vì nên khi lại ra vào lên "
            "từng làm biết thấy nói đi hãy "
            "the a an to of and is it i in on for you my me so this that be are was".split())


def _scatter_events(motion, items: list[dict], cs: dict, W: int, H: int, up) -> list[str]:
    """Kiểu 'rải chữ': từ khóa to, phát sáng, đổi màu; chữ phụ nhỏ xếp lệch quanh; hiện đúng lúc nói."""
    from .fonts import ass_name
    m = motion.Ctx(W, H, 0.0, 1e6, {"font": ass_name(cs.get("font")) if cs.get("font") else "Arial"})
    pal = cs.get("palette") or [cs.get("highlight") or "#FFE14D", "#FF7AD9", "#7DF9FF", "#B6FF5C"]
    base = float(cs.get("size", 64))
    big, small = base * 1.75, base * 0.72
    fk, fs = m.px(big), m.px(small)
    slots = cs.get("slots") or [(0.5, 0.70), (0.40, 0.63), (0.60, 0.67), (0.5, 0.60), (0.42, 0.73), (0.58, 0.58)]
    emph = {_norm(w) for w in (cs.get("emphasis") or [])}
    nums = bool(cs.get("emphasis_numbers"))
    doodle = bool(cs.get("doodle"))
    behind = bool(cs.get("behind"))
    lay = (lambda L: L) if not behind else (lambda L: L)
    ci = 0
    for it in sorted(items, key=lambda i: i["start"]):
        words = split_words(it)
        chunks = chunk_words(words, int(cs.get("max_words", 4)))
        for chi, ch in enumerate(chunks):
            nxt = chunks[chi + 1][0]["s"] if chi + 1 < len(chunks) else float(it["end"]) + 0.15
            end = max(nxt, ch[-1]["e"])

            def score(w):
                n = _norm(w["w"])
                return (n in emph) * 100 + (nums and any(c.isdigit() for c in n)) * 50 + (n not in _STOP) * 10 + len(n)
            ki = max(range(len(ch)), key=lambda i: score(ch[i]))
            col = pal[ci % len(pal)]
            sx, sy = slots[ci % len(slots)]
            kw = up(ch[ki]["w"]).strip(",.;:…")
            wk = motion.tw(kw, fk)
            cx = min(max(W * sx, W * 0.06 + wk / 2), W * 0.94 - wk / 2)
            cy = H * sy
            t0 = ch[ki]["s"]
            pop = "\\fscx55\\fscy55\\t(0,110,\\fscx112\\fscy112)\\t(110,200,\\fscx100\\fscy100)"
            m.text(lay(1), t0, end, kw, f"\\an5\\pos({cx:.0f},{cy:.0f}){pop}\\1a&HFF&\\3c{ass_color(col)}\\3a&H50&"
                                        f"\\bord{fk * 0.1:.1f}\\blur{fk * 0.14:.1f}", big, col)
            m.text(lay(2), t0, end, kw, f"\\an5\\pos({cx:.0f},{cy:.0f}){pop}", big, col, border=3, bcolor="#141414")
            sp = motion.tw(" ", fs)
            for grp, y, x0 in ((ch[:ki], cy - fk * 0.66, cx - wk / 2 + m.px(6)),
                               (ch[ki + 1:], cy + fk * 0.74, cx - wk / 2 + wk * 0.28)):
                if not grp:
                    continue
                tot = sum(motion.tw(up(w["w"]), fs) for w in grp) + sp * (len(grp) - 1)
                x = min(max(x0, W * 0.05), W * 0.95 - tot)
                for j, w in enumerate(grp):
                    ww = motion.tw(up(w["w"]), fs)
                    dy = (j % 2) * m.px(10) - m.px(5)
                    m.text(lay(2), w["s"], end, up(w["w"]),
                           f"\\an4\\move({x:.0f},{y + dy + m.px(12):.0f},{x:.0f},{y + dy:.0f},0,120)\\fad(80,0)",
                           small, cs.get("color") or "#FFFFFF", bold=False, border=2.5, bcolor="#141414")
                    x += ww + sp
            if doodle and chi % 3 == 1:
                motion.draw_scribble(m, lay(0), t0 + 0.12, "underline", cx, cy + fk * 0.46, wk * 1.05, fk * 0.5, col,
                                     m.px(7), 280, seed=ci, end=end)
            elif doodle and chi % 3 == 2:
                motion.draw_scribble(m, lay(0), t0 + 0.12, "circle", cx, cy - fk * 0.04, wk * 1.28, fk * 1.2, col,
                                     m.px(6), 380, seed=ci, end=end)
            ci += 1
    return m.lines


CAPTION_PRESETS = {
    "tiktok_pop": {"mode": "word", "effect": "pop", "font": "Arial", "size": 72, "bold": True, "color": "#FFFFFF",
                   "highlight": "#FFD400", "outline_color": "#000000", "outline": 7, "box": False, "max_words": 3,
                   "uppercase": False, "emphasis_numbers": True, "emphasis_color": "#FF4D4D"},
    "karaoke": {"mode": "word", "effect": "highlight", "size": 66, "color": "#FFFFFF", "highlight": "#00E5FF",
                "outline_color": "#000000", "outline": 6, "box": False, "max_words": 4, "uppercase": False},
    "boxed": {"mode": "word", "effect": "highlight", "size": 60, "color": "#FFFFFF", "highlight": "#FFD400",
              "box": True, "box_color": "#000000", "box_opacity": 0.6, "max_words": 5, "uppercase": False,
              "emphasis_numbers": True, "emphasis_color": "#FF6B6B"},
    "review_bold": {"mode": "word", "effect": "pop", "size": 76, "color": "#FFFFFF", "highlight": "#00F5A0",
                    "outline_color": "#101820", "outline": 8, "box": False, "max_words": 3, "uppercase": True,
                    "emphasis_numbers": True, "emphasis_color": "#FFD400", "emphasis_scale": 130},
    "typewriter": {"mode": "word", "effect": "reveal", "size": 62, "color": "#FFFFFF", "highlight": "#FFD400",
                   "outline_color": "#000000", "outline": 5, "box": False, "max_words": 5, "uppercase": False},
    "clean": {"mode": "plain", "effect": "fade", "size": 58, "bold": False, "color": "#FFFFFF",
              "outline_color": "#000000", "outline": 4, "box": False, "max_words": 6, "uppercase": False},
    "slide_up": {"mode": "word", "effect": "slide", "size": 64, "color": "#FFFFFF", "highlight": "#FF9F1C",
                 "outline_color": "#000000", "outline": 6, "box": False, "max_words": 4, "uppercase": False},
    "scatter": {"mode": "word", "effect": "scatter", "size": 66, "color": "#FFFFFF", "highlight": "#FFE14D",
                "max_words": 4, "uppercase": False, "doodle": True, "emphasis_numbers": True},
    "scatter_clean": {"mode": "word", "effect": "scatter", "size": 62, "color": "#FFFFFF", "highlight": "#FFFFFF",
                      "palette": ["#FFFFFF", "#FFE14D"], "max_words": 4, "uppercase": False, "doodle": False},
    "editorial": {"mode": "plain", "effect": "fade", "size": 58, "bold": True, "color": "#FFFFFF", "highlight": "#D4FF3A",
                  "outline": 0, "box": True, "box_color": "#0A0A0A", "box_opacity": 0.55, "max_words": 5,
                  "uppercase": False, "emphasis_color": "#D4FF3A", "emphasis_scale": 100},
    "neon": {"mode": "word", "effect": "pop", "size": 70, "color": "#FFFFFF", "highlight": "#FF2D95",
             "outline_color": "#00B7FF", "outline": 7, "shadow": 3, "box": False, "max_words": 3, "uppercase": False},
}


# Tên hiển thị (tiếng Việt) cho các kiểu cũ; kiểu mới (chữ 2 tầng) mang nhãn riêng trong khóa "label"
_OLD_LABELS = {"tiktok_pop": "TikTok – từ đang đọc nảy to", "karaoke": "Karaoke đổi màu", "boxed": "Nền hộp đen",
               "review_bold": "Review chữ HOA đậm", "typewriter": "Hiện dần từng từ", "clean": "Gọn nhẹ",
               "slide_up": "Trượt lên", "scatter": "Rải chữ + nét vẽ tay", "scatter_clean": "Rải chữ gọn",
               "editorial": "Biên tập (nền mờ)", "neon": "Neon viền màu"}


# 23/11/2026 (người dùng yêu cầu): 11 kiểu cũ dùng CÙNG font với các mẫu chữ 2 tầng — SVN-Gilroy Black (nét Black thật,
# không làm đậm giả). Hiệu ứng riêng từng kiểu (nảy, karaoke, trượt, rải chữ…) giữ nguyên.
OLD_PRESET_FONT = "gilroy_black"
for _k in _OLD_LABELS:
    CAPTION_PRESETS[_k]["font"] = OLD_PRESET_FONT
    CAPTION_PRESETS[_k]["bold"] = False


def caption_label(key: str) -> str:
    p = CAPTION_PRESETS.get(key) or {}
    return p.get("label") or _OLD_LABELS.get(key) or key


def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper().replace("&H", "&H", 1)


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\r", "").replace("\n", "\\N")


def _align(position: str) -> int:
    return {"bottom": 2, "center": 5, "top": 8}.get(position, 2)


def split_words(item: dict) -> list[dict]:
    """Tra ve danh sach tu co moc thoi gian; neu khong co thi chia deu theo so ky tu."""
    if item.get("words"):
        return [dict(w) for w in item["words"]]
    words = item["text"].split()
    if not words:
        return []
    total = sum(len(w) for w in words) or 1
    t, out = float(item["start"]), []
    span = float(item["end"]) - float(item["start"])
    for w in words:
        d = span * len(w) / total
        out.append({"w": w, "s": t, "e": t + d})
        t += d
    return out


def chunk_words(words: list[dict], max_words: int) -> list[list[dict]]:
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or w["s"] - cur[-1]["e"] > 0.7):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if w["w"].endswith(PUNCT_END) and len(cur) >= 2:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(proj: dict) -> str:
    from . import motion
    from . import textbox as TB
    st = proj["settings"]
    W, H = int(st["width"]), int(st["height"])
    cs = proj["captions"]["style"]
    sc = lambda v: int(round(v * min(W, H) / 1080))  # theo canh ngan (1080)
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        _cap_style(cs, sc),
        f"Style: Txt,Arial,{sc(72)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
        f"{sc(5)},0,2,{sc(60)},{sc(60)},{sc(200)},1",
        motion.style_line(W, H),
        TB.box_style_line(W, H),
        # kiểu "chữ 2 tầng": mọi thông số đặt bằng tag trong từng dòng; luôn viền thường (không hộp)
        f"Style: Card,Arial,{sc(72)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    ev: list[str] = []
    # 24/11: con mắt track Phụ đề tắt -> không vẽ phụ đề (xem trước và xuất dùng chung hàm này -> luôn khớp)
    items = [] if proj["captions"].get("hidden") else sorted(proj["captions"]["items"], key=lambda i: i["start"])
    up = (lambda s: s.upper()) if cs.get("uppercase") else (lambda s: s)
    effect = cs.get("effect") or "highlight"
    if cs.get("pos_y") is not None and effect != "card":
        # vị trí dọc tự chọn (0 = mép trên, 1 = mép dưới) cho các kiểu cũ: đổi thành lề dưới tương ứng
        cs = dict(cs, position="bottom",
                  margin_v=max(0.0, H * (1.0 - float(cs["pos_y"]))) * 1080.0 / min(W, H))
        head[head.index(next(h for h in head if h.startswith("Style: Cap,")))] = _cap_style(cs, sc)
    base_c, hl_c = ass_color(cs["color"]), ass_color(cs["highlight"])
    emph = {_norm(w) for w in (cs.get("emphasis") or [])}
    emph_c = ass_color(cs.get("emphasis_color") or "#FF4D4D")
    emph_s = int(cs.get("emphasis_scale", 125))
    emph_nums = bool(cs.get("emphasis_numbers"))
    pos = cs["position"]
    px_ = W // 2
    py_ = {"bottom": H - sc(cs["margin_v"]), "center": H // 2, "top": sc(cs["margin_v"])}.get(pos, H - sc(cs["margin_v"]))

    def is_emph(w: str) -> bool:
        n = _norm(w)
        return bool(n) and (n in emph or (emph_nums and any(ch.isdigit() for ch in n)))

    def word_txt(w: str, active: bool, visible: bool = True) -> str:
        t = _esc(up(w))
        if not visible:
            return "{\\alpha&HFF&}" + t + "{\\alpha&H00&}"
        tag, reset = "", ""
        if is_emph(w):
            tag += f"\\c{emph_c}\\fscx{emph_s}\\fscy{emph_s}"
            reset = f"\\c{base_c}\\fscx100\\fscy100"
        if active and effect in ("highlight", "pop", "reveal"):
            if not is_emph(w):
                tag += f"\\c{hl_c}"
            if effect == "pop":
                tag += "\\fscx82\\fscy82\\t(0,90,\\fscx122\\fscy122)\\t(90,190,\\fscx106\\fscy106)"
            reset = f"\\c{base_c}\\fscx100\\fscy100"
        return ("{" + tag + "}" + t + "{" + reset + "}") if tag else t

    def chunk_tags(first: bool) -> str:
        if not first:
            return ""
        if effect == "fade":
            return "\\fad(120,0)"
        if effect == "slide":
            return f"\\an{_align(pos)}\\move({px_},{py_ + sc(46)},{px_},{py_},0,140)\\fad(100,0)"
        return ""

    if effect == "scatter":
        ev.extend(_scatter_events(motion, items, cs, W, H, up))
        items = []
    elif effect == "card":
        from .caption_cards import build_events
        ev.extend(build_events(items, cs, W, H, up))
        items = []
    for it in items:
        if cs["mode"] == "plain" or not it.get("text", "").strip():
            tags = chunk_tags(True)
            body = " ".join(word_txt(w, False) for w in it["text"].split())
            ev.append(f"Dialogue: 0,{_t(it['start'])},{_t(it['end'])},Cap,,0,0,0,,{{{tags}}}{body}")
            continue
        words = split_words(it)
        chunks = chunk_words(words, int(cs.get("max_words", 4)))
        for ci, ch in enumerate(chunks):
            nxt_start = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else float(it["end"])
            for wi, w in enumerate(ch):
                s0 = ch[0]["s"] if wi == 0 else w["s"]
                e0 = ch[wi + 1]["s"] if wi + 1 < len(ch) else min(max(w["e"] + 0.25, w["e"]), nxt_start)
                if e0 <= s0:
                    e0 = s0 + 0.05
                parts = [word_txt(ww["w"], j == wi, visible=(effect != "reveal" or j <= wi)) for j, ww in enumerate(ch)]
                tags = chunk_tags(wi == 0)
                ev.append(f"Dialogue: 0,{_t(s0)},{_t(e0)},Cap,,0,0,0,,{{{tags}}}{' '.join(parts)}")
    # chu tren hinh (track text) — 24/11: hộp chữ tự do (vị trí / khung / xoay / scale…) xem textbox.py
    for t in proj["tracks"]:
        if t["kind"] != "text":
            continue
        for c in t["clips"]:
            if c.get("kind") in ("mg", "text3d", "stk"):   # chữ 3D / sticker: vẽ bằng ảnh (render.text3d_overlays), không qua ASS
                continue
            ev.append(TB.ass_event(c, W, H, _t, _esc, ass_color))
    for t in proj["tracks"]:
        if t["kind"] == "text":
            for c in t["clips"]:
                if c.get("kind") == "mg":
                    ev.extend(motion.mg_events(c, W, H, proj.get("theme")))
    return "\n".join(head + ev) + "\n"


# ------------------------------------------------------------------ SRT
_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(text: str) -> list[dict]:
    items = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip().lstrip("﻿")):
        lines = [l for l in block.splitlines() if l.strip()]
        for i, l in enumerate(lines):
            m = _SRT_TIME.search(l)
            if m:
                g = [int(x) for x in m.groups()]
                s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                txt = " ".join(lines[i + 1:]).strip()
                if txt:
                    items.append({"start": round(s, 3), "end": round(e, 3), "text": re.sub(r"<[^>]+>", "", txt)})
                break
    return items


def to_srt(items: list[dict]) -> str:
    def f(t):
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    return "\n".join(f"{i}\n{f(it['start'])} --> {f(it['end'])}\n{it['text']}\n"
                     for i, it in enumerate(sorted(items, key=lambda x: x["start"]), 1))


def words_to_items(words: list[dict], max_words: int = 10, pause: float = 0.8) -> list[dict]:
    """Gom tu (co moc thoi gian) thanh cac cau/cum de lam caption item."""
    items, cur = [], []

    def flush():
        if cur:
            items.append({"start": round(cur[0]["s"], 3), "end": round(cur[-1]["e"], 3),
                          "text": " ".join(w["w"] for w in cur),
                          "words": [{"w": w["w"], "s": round(w["s"], 3), "e": round(w["e"], 3)} for w in cur]})
            cur.clear()

    for w in words:
        if cur and (w["s"] - cur[-1]["e"] > pause or len(cur) >= max_words):
            flush()
        cur.append(w)
        if w["w"].endswith(PUNCT_END):
            flush()
    flush()
    return items


# Kiểu "chữ 2 tầng" (chữ phụ nhỏ + chữ chính IN HOA phát sáng) — định nghĩa trong caption_cards
from .caption_cards import CARD_PRESETS as _CARD_PRESETS  # noqa: E402

CAPTION_PRESETS.update(_CARD_PRESETS)
