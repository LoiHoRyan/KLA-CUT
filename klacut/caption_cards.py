"""Phụ đề "chữ 2 tầng" (kiểu Text Master): mỗi cụm lời = 1 THẺ gồm chữ phụ nhỏ (đúng lời nói) ở trên và chữ chính
IN HOA to, có màu + phát sáng ở dưới (cụm từ khóa). Chữ phụ hiện khi bắt đầu nói, chữ chính bật ra đúng lúc đọc tới.

Tùy chọn trong captions.style (ngoài các khóa cũ):
  effect="card", anim (xem ANIMS), font / sub_font (tên logic trong fonts.FONT_CHOICES), size (cỡ chữ chính, px trên
  cạnh ngắn 1080), sub_ratio, highlight (màu chữ chính), color (màu chữ phụ), glow_color, glow (độ tỏa), outline,
  outline_color, pos_x / pos_y (tâm chữ chính, 0–1 theo khung), max_words (số từ / thẻ), main_words (số từ tối đa của
  chữ chính), main_upper, emphasis_color (tô riêng từ khóa mạnh nhất), box / box_color (nền khối sau chữ chính)."""
from __future__ import annotations

import random

from . import fonts as F

ANIMS = {
    "pop": "Bật (Pop)", "bounce": "Nảy rơi", "slide_up": "Trượt lên", "slide_down": "Trượt xuống",
    "slide_left": "Lướt từ phải", "slide_right": "Lướt từ trái", "zoom_in": "Phóng to dần", "zoom_out": "Thu vào",
    "blur_in": "Hiện từ nhòe", "rotate_in": "Xoay vào", "flip": "Lật 3D", "stretch": "Co giãn", "spacing": "Thu khoảng",
    "typewriter": "Đánh chữ", "char_pop": "Bật từng chữ", "char_flip": "Lật từng chữ", "wave": "Gợn sóng",
    "neon": "Neon nhấp nháy", "glitch": "Glitch", "shine": "Thanh sáng quét",
}
PER_CHAR = {"typewriter", "char_pop", "char_flip", "wave"}
OUT_MS = 120


def _score(w: str, emph: set, nums: bool) -> int:
    from .subtitles import _STOP, _norm
    n = _norm(w)
    return (n in emph) * 100 + (nums and any(c.isdigit() for c in n)) * 50 + (bool(n) and n not in _STOP) * 10 + len(n)


# Từ hay đứng ĐẦU một ý (ngắt thẻ trước các từ này để không cắt đôi từ ghép như "lo | lắng")
BREAK_BEFORE = set("là của và nhưng thì mà để cho với khi nếu vì nên rằng chính đã đang sẽ các những một rất cũng được "
                   "không có giá chỉ từ đến trên dưới trong ngoài bởi hay hoặc lại vẫn còn đều luôn bạn mình chúng tôi "
                   "em anh chị hãy thật quá nữa ngay sau trước nhé".split())
LEAD_STOP = set("là của và nhưng thì mà để cho với khi nếu vì nên rằng chính đã đang sẽ các những một rất cũng được "
                "có từ đến trên dưới trong bởi hay hoặc lại vẫn còn đều luôn".split())


# Từ ghép 2 tiếng hay gặp trong video bán hàng / review / thể thao: KHÔNG cắt đôi khi chia thẻ hoặc tách chữ chính
COMPOUNDS = set("""tư vấn|khuyến mãi|giảm giá|chất lượng|sản phẩm|cầu lông|bóng chuyền|bóng đá|thể thao|quần áo|áo thun|
thoáng mát|thấm hút|mồ hôi|giao hàng|miễn phí|đặt hàng|liên hệ|cửa hàng|khách hàng|thời gian|lo lắng|khởi động|bụi bẩn|
chúng ta|chúng tôi|mọi người|hôm nay|ngày mai|thật sự|tuyệt vời|cực kỳ|siêu phẩm|mẫu mã|màu sắc|kích thước|đơn giản|
chuyên nghiệp|nhanh chóng|dễ dàng|thoải mái|bền bỉ|vải dệt|co giãn|đường may|in ấn|thiết kế|hình ảnh|video|giá cả|
hợp lý|ưu đãi|số lượng|có hạn|duy nhất|đặc biệt|mới nhất|nổi bật|phong cách|cá tính|năng động|trẻ trung|sang trọng|
hoàn hảo|tự tin|vận động|tập luyện|thi đấu|đồng phục|đội nhóm|câu lạc bộ|vợt cầu|giày cầu|sân cầu|người chơi|
bạn bè|gia đình|công ty|doanh nghiệp|đơn hàng|bảo hành|đổi trả|thanh toán|chuyển khoản|vận chuyển|toàn quốc|
nhận hàng|kiểm tra|trải nghiệm|đánh giá|chia sẻ|theo dõi|đăng ký|bình luận|yêu thích|lựa chọn|phù hợp|
quan trọng|cần thiết|hiệu quả|an toàn|sức khỏe|thời tiết|mùa hè|mùa đông|buổi sáng|buổi tối|cuối tuần|
điều khiến|điều này|vấn đề|giải pháp|ví dụ|tất cả|hầu hết|nhiều người|bao nhiêu|như thế|thế nào|tại sao|
bởi vì|cho nên|tuy nhiên|ngoài ra|bên cạnh|đầu tiên|cuối cùng|tiếp theo|sau đó|trước khi|sau khi|
size|chính hãng|giá rẻ|giá tốt|chỉ còn|còn lại|xem thêm|xem mẫu|nhắn tin|gọi điện|số điện thoại|
cảm giác|cảm thấy|hài lòng|tin tưởng|ủng hộ|cảm ơn|xin chào|hẹn gặp|lần sau|nhé bạn""".replace("\n", "").split("|"))
COMPOUNDS = {c.strip() for c in COMPOUNDS if " " in c.strip()}


def _pair(a: dict, b: dict) -> bool:
    from .subtitles import _norm
    return f"{_norm(a['w'])} {_norm(b['w'])}" in COMPOUNDS


def smart_chunks(words: list[dict], max_words: int) -> list[list[dict]]:
    """Chia cụm 3..max_words từ: ưu tiên ngắt ở dấu câu, khoảng nghỉ, trước hư từ; tránh cắt giữa từ ghép."""
    from .subtitles import PUNCT_END, _norm
    out, i, n = [], 0, len(words)
    lo = min(3, max_words)
    while i < n:
        if n - i <= max_words:
            out.append(words[i:])
            break
        best = None
        for j in range(i + lo, min(n, i + max_words) + 1):     # cụm = words[i:j]
            if j >= n:
                break
            prev, nxt = words[j - 1], words[j]
            sc = 0.0
            if prev["w"].endswith(PUNCT_END) or prev["w"].endswith((",", ";", ":")):
                sc += 6
            sc += min(3.0, max(0.0, nxt["s"] - prev["e"]) * 8)
            if _norm(nxt["w"]) in BREAK_BEFORE:
                sc += 3
            if _norm(prev["w"]) in LEAD_STOP:
                sc -= 3                                     # đừng kết thúc cụm bằng hư từ
            if _pair(prev, nxt):
                sc -= 12                                    # đừng cắt đôi từ ghép
            sc -= abs((j - i) - (max_words - 1)) * 0.4
            if n - j < lo:
                sc -= 4                                     # đừng để cụm cuối quá ngắn
            if best is None or sc > best[0]:
                best = (sc, j)
        j = best[1] if best else min(n, i + max_words)
        out.append(words[i:j])
        i = j
    return out


def _auto_split(ch: list[dict], sc: list[int], kmax: int) -> tuple[int, int]:
    """Tự chọn chữ chính = đoạn CUỐI của cụm (giữ thứ tự đọc), dài tối đa kmax+1 từ, "nặng" nhất, không bắt đầu bằng
    hư từ, không tách đôi từ ghép; luôn chừa ít nhất 1 từ cho chữ phụ. Trả (a, b) = khoảng chữ chính."""
    from .subtitles import _STOP, _norm
    n = len(ch)
    if n <= 2:
        return 0, n
    best = None
    for a0 in range(max(1, n - kmax - 1), n):
        seg = sc[a0:]
        s_ = sum(seg) / len(seg) ** 0.35 - (n - a0 > kmax) * 4 - (_norm(ch[a0]["w"]) in _STOP
                                                                  or _norm(ch[a0]["w"]) in LEAD_STOP) * 12
        s_ -= _pair(ch[a0 - 1], ch[a0]) * 30
        if ch[a0 - 1]["w"].endswith((",", ".", "!", "?", ";", ":")):
            s_ += 6
        if best is None or s_ > best[0]:
            best = (s_, a0)
    return best[1], n


def valid_spec(spec, n_words: int) -> bool:
    """item["cards"] = [{"n": số từ của thẻ, "main": [a, b]}] (a..b-1 là chữ chính, chỉ số trong thẻ).
    Bổ sung 30/11/2026 (phân tầng theo từ khóa): "main": [0, 0] = thẻ CHỈ có tầng 1 (không chữ to);
    "mains": [[a1, b1], [a2, b2]...] = nhiều cụm chữ to rời nhau trong 1 thẻ (main = [a1, b_cuối] bao ngoài)."""
    if not isinstance(spec, list) or not spec:
        return False
    tot = 0
    for c in spec:
        if not isinstance(c, dict) or int(c.get("n", 0)) <= 0:
            return False
        a, b = (c.get("main") or [0, c["n"]])[:2]
        if is_tier1_only(c):
            tot += int(c["n"])
            continue
        if not (0 <= int(a) < int(b) <= int(c["n"])):
            return False
        ms = c.get("mains")
        if ms is not None:
            if not isinstance(ms, list) or not ms:
                return False
            last = -1
            for r in ms:
                if not isinstance(r, (list, tuple)) or len(r) < 2 or not (last <= int(r[0]) < int(r[1])):
                    return False
                last = int(r[1])
            if int(ms[0][0]) != int(a) or int(ms[-1][1]) != int(b):
                return False
        tot += int(c["n"])
    return tot == n_words


def is_tier1_only(c: dict) -> bool:
    """Thẻ không có chữ to (phân tầng theo từ khóa: thẻ không chứa từ khóa nào)."""
    m = c.get("main")
    return isinstance(m, (list, tuple)) and len(m) >= 2 and int(m[0]) == 0 and int(m[1]) == 0


def card_mains(c: dict) -> list[tuple[int, int]]:
    """Các cụm chữ to của 1 thẻ (theo spec). Không có "mains" -> 1 cụm = main."""
    if is_tier1_only(c):
        return []
    n = int(c["n"])
    a, b = (c.get("main") or [0, n])[:2]
    ms = c.get("mains")
    if ms:
        return [(int(x), int(y)) for x, y, *_ in ms]
    return [(int(a), int(b))]


def _parts(items: list[dict], cs: dict) -> list[tuple[int, list[dict], int, int]]:
    """Các thẻ theo đúng thứ tự hiển thị: (chỉ số mục phụ đề gốc, từ của thẻ, a, b) — chữ chính = từ[a:b]."""
    return [(i, ch, a, b) for i, ch, a, b, _m in _parts_full(items, cs)]


def _parts_full(items: list[dict], cs: dict) -> list[tuple[int, list[dict], int, int, list]]:
    """Như _parts, thêm danh sách cụm chữ to [(x, y)] trong thẻ (rỗng = thẻ chỉ tầng 1)."""
    from .subtitles import _norm, split_words
    emph = {_norm(w) for w in (cs.get("emphasis") or [])}
    nums = cs.get("emphasis_numbers", True)
    kmax = max(1, int(cs.get("main_words", 3)))
    mw = max(3, int(cs.get("max_words", 6)))
    out = []
    for idx, it in sorted(enumerate(items), key=lambda x: x[1]["start"]):
        if not (it.get("text") or "").strip():
            continue
        ws = split_words(it)
        spec = it.get("cards")
        if valid_spec(spec, len(ws)):
            k = 0
            for c in spec:
                n = int(c["n"])
                a, b = (c.get("main") or [0, n])[:2]
                out.append((idx, ws[k:k + n], int(a), int(b), card_mains(c)))
                k += n
            continue
        for ch in smart_chunks(ws, mw):
            a, b = _auto_split(ch, [_score(w["w"], emph, nums) for w in ch], kmax)
            out.append((idx, ch, a, b, [(a, b)]))
    return out


def make_cards(items: list[dict], cs: dict) -> list[dict]:
    """Cắt lời thành thẻ: {start, end, t_main, t_after, sub:[từ trước], main:[từ], after:[từ sau], key}.
    Mục phụ đề có "cards" (do AI chia hoặc người dùng đánh dấu) thì theo đúng cách chia đó, không thì tự chia."""
    from .subtitles import _norm, split_words
    emph = {_norm(w) for w in (cs.get("emphasis") or [])}
    nums = cs.get("emphasis_numbers", True)
    kmax = max(1, int(cs.get("main_words", 3)))
    mw = max(3, int(cs.get("max_words", 6)))
    parts = [(ch, a, b, ms) for _i, ch, a, b, ms in _parts_full(items, cs)]  # (từ của thẻ, a, b, cụm chữ to)
    cards = []
    for ci, (ch, a, b, ms) in enumerate(parts):
        sc = [_score(w["w"], emph, nums) for w in ch]
        nxt = parts[ci + 1][0][0]["s"] if ci + 1 < len(parts) else ch[-1]["e"] + 0.5
        end = max(ch[-1]["e"] + 0.15, min(nxt, ch[-1]["e"] + 1.2))
        if ci + 1 < len(parts):
            end = min(end, nxt)
        if not ms:                                  # thẻ chỉ tầng 1 (phân tầng theo từ khóa: thẻ không có từ khóa)
            cards.append({"start": ch[0]["s"], "end": end, "t_main": ch[0]["s"], "sub": ch, "main": [],
                          "after": [], "t_after": None, "key": 0, "small": set(), "tier1_only": True})
            continue
        main = ch[a:b]
        big = {i - a for x, y in ms for i in range(x, y)}
        small = {i for i in range(len(main)) if i not in big} if len(ms) > 1 else set()
        key = max((i for i in range(len(main)) if i not in small), key=lambda i: sc[a + i])
        cards.append({"start": ch[0]["s"], "end": end, "t_main": main[0]["s"], "sub": ch[:a], "main": main,
                      "after": ch[b:], "t_after": ch[b]["s"] if b < len(ch) else None, "key": key, "small": small})
    return cards


# ------------------------------------------------------------------ đánh dấu tay: " / " ngắt thẻ, *chữ chính*
def parse_markup(text: str) -> tuple[str, list[dict] | None]:
    """'Nhưng *điều khiến* / chúng ta *lo lắng nhất*' -> ('Nhưng điều khiến chúng ta lo lắng nhất', spec).
    Không có dấu nào -> (text, None). Thẻ không đánh * -> cả thẻ là chữ chính."""
    import re
    t = " " + " ".join((text or "").replace("*", " * ").split()) + " "
    segs = re.split(r"\s/\s", t)                               # chỉ " / " có dấu cách 2 bên (giữ 24/7, 12/11)
    if "*" not in t and len(segs) < 2:
        return " ".join((text or "").split()), None
    words, spec = [], []
    for seg in [x.strip() for x in segs]:
        toks = seg.split()
        cw, a, b, inside = [], None, None, False
        ranges, o, empty_pair = [], 0, False
        for tok in toks:
            if tok == "*":
                if not inside:
                    if a is None:
                        a = len(cw)
                    inside = True
                    o = len(cw)
                else:
                    b = len(cw)
                    inside = False
                    if b > o:
                        ranges.append([o, b])
                    else:
                        empty_pair = True
                continue
            cw.append(tok)
        if not cw:
            continue
        if inside and a is not None:
            b = len(cw)
            if b > o:
                ranges.append([o, b])
        if not ranges and empty_pair:                          # "**" -> thẻ chỉ có tầng 1 (không chữ to)
            spec.append({"n": len(cw), "main": [0, 0]})
            words += cw
            continue
        if a is None or b is None or b <= a:
            a, b = 0, len(cw)
        c = {"n": len(cw), "main": [a, b]}
        if len(ranges) > 1:                                    # nhiều cụm *...* trong 1 thẻ: chỉ các cụm đó to
            c["main"] = [ranges[0][0], ranges[-1][1]]
            c["mains"] = ranges
        spec.append(c)
        words += cw
    return " ".join(words), spec


def to_markup(item: dict) -> str:
    """Ngược lại parse_markup (để hiện trong ô SRT)."""
    from .subtitles import split_words
    ws = [w["w"] for w in split_words(item)] if item.get("text") else []
    spec = item.get("cards")
    if not valid_spec(spec, len(ws)):
        return item.get("text", "")
    out, k = [], 0
    for c in spec:
        n = int(c["n"])
        a, b = (c.get("main") or [0, n])[:2]
        cw = ws[k:k + n]
        k += n
        if is_tier1_only(c):
            out.append(" ".join(cw + ["**"]))
            continue
        seg, last = [], 0
        for x, y in card_mains(c):
            seg += cw[last:x] + ["*" + " ".join(cw[x:y]) + "*"]
            last = y
        seg += cw[last:]
        out.append(" ".join(seg))
    return " / ".join(out)


def _alpha(kind: str, v: str) -> str:
    """Tag độ trong suốt đúng thành phần: lớp chữ (fill + viền) hay lớp tỏa sáng (chỉ viền + bóng)."""
    return f"\\1a{v}\\3a{v}" if kind == "fill" else f"\\3a{v}"


def _base_alpha(kind: str, glow_a: str) -> str:
    return "&H00&" if kind == "fill" else glow_a


def _anim_tags(anim: str, x: float, y: float, W: int, H: int, s: float, kind: str, glow_a: str, blur0: float) -> tuple[str, int]:
    """(tag mở đầu, thời gian hiện vào ms) cho cả dòng chữ chính."""
    pos = f"\\pos({x:.0f},{y:.0f})"
    a_on = _alpha(kind, _base_alpha(kind, glow_a))
    if anim == "pop":
        return pos + "\\fscx55\\fscy55\\t(0,120,\\fscx112\\fscy112)\\t(120,220,\\fscx100\\fscy100)", 0
    if anim == "bounce":
        return (f"\\move({x:.0f},{y - H * 0.07:.0f},{x:.0f},{y:.0f},0,170)\\t(170,240,\\fscx108\\fscy88)"
                "\\t(240,330,\\fscx100\\fscy100)"), 80
    if anim in ("slide_up", "slide_down"):
        d = 70 * s * (1 if anim == "slide_up" else -1)
        return f"\\move({x:.0f},{y + d:.0f},{x:.0f},{y:.0f},0,220)", 150
    if anim in ("slide_left", "slide_right"):
        d = W * 0.28 * (1 if anim == "slide_left" else -1)
        return f"\\move({x + d:.0f},{y:.0f},{x:.0f},{y:.0f},0,230)", 150
    if anim == "zoom_in":
        return pos + "\\fscx35\\fscy35\\t(0,280,0.7,\\fscx100\\fscy100)", 160
    if anim == "zoom_out":
        return pos + "\\fscx175\\fscy175\\t(0,260,0.6,\\fscx100\\fscy100)", 160
    if anim == "blur_in":
        return pos + f"\\blur{blur0 + 22 * s:.1f}\\t(0,320,\\blur{blur0:.1f})", 220
    if anim == "rotate_in":
        return pos + "\\frz-16\\fscx70\\fscy70\\t(0,260,\\frz0\\fscx100\\fscy100)", 140
    if anim == "flip":
        return pos + "\\frx-65\\fscy35\\t(0,280,\\frx0\\fscy100)", 60
    if anim == "stretch":
        return pos + "\\fscx175\\fscy50\\t(0,160,\\fscx92\\fscy114)\\t(160,270,\\fscx100\\fscy100)", 60
    if anim == "spacing":
        return pos + f"\\fsp{40 * s:.0f}\\t(0,340,\\fsp0)", 200
    if anim == "neon":
        off = _alpha(kind, "&HFF&")
        mid = _alpha(kind, "&HA0&")
        return (pos + off + f"\\t(0,30,{a_on})\\t(90,110,{mid})\\t(150,170,{a_on})\\t(260,280,{off})"
                f"\\t(310,330,{a_on})"), 0
    return pos, 0                                            # glitch / shine / per-char: vị trí tĩnh


def _per_char_body(anim: str, text: str, kind: str, glow_a: str, color_tags: list[str]) -> str:
    """Thân chữ có hiệu ứng theo từng ký tự (inline \\t). color_tags[i] = tag màu đặt trước ký tự i (hoặc '')."""
    from .subtitles import _esc
    chars = list(text)
    n = max(1, len([c for c in chars if not c.isspace()]))
    dt = max(18, min(55, int(650 / n)))
    on = _alpha(kind, _base_alpha(kind, glow_a))
    off = _alpha(kind, "&HFF&")
    out, k = [], 0
    for i, c in enumerate(chars):
        pre = color_tags[i] if i < len(color_tags) else ""
        if c == "\n":
            out.append("\\N")
            continue
        if c.isspace():
            out.append("{" + pre + "}" + c if pre else c)
            continue
        a = k * dt
        k += 1
        if anim == "typewriter":
            tag = f"{off}\\t({a},{a + 1},{on})"
        elif anim == "char_pop":
            tag = f"\\fscx0\\fscy0\\t({a},{a + 130},\\fscx118\\fscy118)\\t({a + 130},{a + 220},\\fscx100\\fscy100)"
        elif anim == "char_flip":
            tag = f"{off}\\frx-80\\t({a},{a + 200},{on}\\frx0)"
        else:                                                   # wave
            tag = f"\\fscy0\\t({a},{a + 160},\\fscy135)\\t({a + 160},{a + 260},\\fscy100)"
        out.append("{" + pre + tag + "}" + _esc(c))
    return "".join(out)


def build_events(items: list[dict], cs: dict, W: int, H: int, up) -> list[str]:
    from .subtitles import _esc, _t, ass_color
    s = min(W, H) / 1080.0
    anim = cs.get("anim") if cs.get("anim") in ANIMS else "pop"
    font, sub_font = cs.get("font") or MAIN_FONT, cs.get("sub_font") or SUB_FONT
    fn_main, fn_sub = F.ass_name(font), F.ass_name(sub_font)
    main_upper = cs.get("main_upper", True)
    fs_main = float(cs.get("size", 118)) * s
    ratio = float(cs.get("sub_ratio", SUB_RATIO))
    if abs(ratio - _OLD_RATIO) < 1e-6:              # dự án đã áp mẫu bản 1/3 -> theo tỉ lệ mới
        ratio = SUB_RATIO
    fs_sub = fs_main * ratio
    col_main, col_sub = cs.get("highlight") or "#3FD0FF", cs.get("color") or "#FFFFFF"
    glow_col = cs.get("glow_color") or col_main
    glow = float(cs.get("glow", 1.0))
    outline = float(cs.get("outline", 0)) * s
    out_col = cs.get("outline_color") or "#0A0A0A"
    emph_col = cs.get("emphasis_color")
    box = bool(cs.get("box"))
    box_col = cs.get("box_color") or "#FFD400"
    shadow = float(cs.get("shadow", 0)) * s
    x = float(cs.get("pos_x", 0.5)) * W
    y = float(cs.get("pos_y", 0.70)) * H
    maxw = W * float(cs.get("max_width", 0.86))
    glow_a = "&H40&"
    blur_g = 0.0
    # Kiểu chữ riêng từng tầng (30/11/2026, giao diện chỉnh phụ đề): đậm / nghiêng / viền / bóng tầng 1, đậm / nghiêng tầng 2.
    # Không đặt khóa -> đúng như trước đây (không đổi video đã xuất).
    sub_bi = ("\\b1" if cs.get("sub_bold") else "\\b0") + ("\\i1" if cs.get("sub_italic") else "")
    main_bi = ("\\b1" if cs.get("main_bold") else "\\b0") + ("\\i1" if cs.get("main_italic") else "")
    sub_bord = max(2.0, 2.5 * s) if cs.get("sub_outline") is None else max(0.0, float(cs["sub_outline"])) * s
    sub_shad = 2 * s if cs.get("sub_shadow") is None else (2 * s if cs.get("sub_shadow") else 0.0)
    lines: list[str] = []

    def ev(layer, a, b, tags, body):
        if b - a >= 0.03:
            lines.append(f"Dialogue: {layer},{_t(a)},{_t(b)},Card,,0,0,0,,{{{tags}}}{body}")

    rnd = random.Random(7)
    for c in make_cards(items, cs):
        if c.get("tier1_only"):                     # thẻ không có chữ to: chỉ dòng chữ nhỏ (tầng 1), đúng vị trí cũ
            t1_txt = " ".join(w["w"] for w in c["sub"]).strip(" ,.;:")
            t1_txt = t1_txt.upper() if cs.get("sub_upper", True) else up(t1_txt)
            if t1_txt:
                fs_s = fs_sub
                sw = F.measure(sub_font, t1_txt, fs_s)
                if sw > maxw:
                    fs_s = fs_s * maxw / sw
                sy = y - fs_main / 2 - fs_s * 0.62 - 6 * s
                ev(2, float(c["start"]), float(c["end"]),
                   f"\\an5\\fn{fn_sub}\\fs{fs_s:.0f}{sub_bi}\\c{ass_color(col_sub)}\\bord{sub_bord:.1f}"
                   f"\\3c&H101010&\\3a&H60&\\shad{sub_shad:.1f}\\4a&H90&"
                   f"\\move({x:.0f},{sy + 18 * s:.0f},{x:.0f},{sy:.0f},0,160)\\fad(120,{OUT_MS})", _esc(t1_txt))
            continue
        small = c.get("small") or set()
        small_spans: list[tuple[int, int]] = []
        if small:                                   # nhiều cụm chữ to rời nhau: từ xen giữa giữ cỡ/màu tầng 1
            toks = []
            for i, w in enumerate(c["main"]):
                t = w["w"]
                if i in small:
                    toks.append(t.upper() if cs.get("sub_upper", True) else up(t))
                else:
                    toks.append(up(t) if not main_upper else t.upper())
            joined = " ".join(toks)
            main_txt = joined.strip(" ,.;:…")
            off = len(joined) - len(joined.lstrip(" ,.;:…"))
            pos = 0
            for i, t in enumerate(toks):
                if i in small:
                    a0, b0 = max(0, pos - off), min(len(main_txt), pos + len(t) - off)
                    if b0 > a0:
                        small_spans.append((a0, b0))
                pos += len(t) + 1
        else:
            main_txt = " ".join(w["w"] for w in c["main"]).strip(" ,.;:…")
            main_txt = up(main_txt) if not main_upper else main_txt.upper()
        sub_words = c["sub"]
        sub_txt = " ".join(w["w"] for w in sub_words).strip(" ,.;:")
        sub_txt = sub_txt.upper() if cs.get("sub_upper", True) else up(sub_txt)   # dòng trên IN HOA như mẫu
        if not main_txt:
            continue
        # vừa khung: thu nhỏ tới 72 %, dài hơn nữa thì xuống 2 dòng
        fm = fs_main
        tw = F.measure(font, main_txt, fm)
        body_lines = [main_txt]
        if tw > maxw:
            if tw * 0.72 <= maxw:
                fm = fm * maxw / tw
            else:
                ws = main_txt.split()
                best = min(range(1, len(ws)), key=lambda i: abs(F.measure(font, " ".join(ws[:i]), fm)
                                                               - F.measure(font, " ".join(ws[i:]), fm))) if len(ws) > 1 else 1
                body_lines = [" ".join(ws[:best]), " ".join(ws[best:])] if len(ws) > 1 else [main_txt]
                widest = max(F.measure(font, L, fm) for L in body_lines)
                if widest > maxw:
                    fm = fm * maxw / widest
        n_lines = len(body_lines)
        main_h = fm * 1.0 * n_lines
        my = y + (main_h - fm) / 2 if n_lines > 1 else y
        t0, t1, tm = float(c["start"]), float(c["end"]), max(float(c["t_main"]), float(c["start"]))
        if t1 - tm < 0.25:
            tm = max(t0, t1 - 0.25)
        # ---- chữ phụ: hiện từ đầu thẻ, trượt nhẹ lên
        if sub_txt:
            fs_s = fs_sub
            sw = F.measure(sub_font, sub_txt, fs_s)
            if sw > maxw:
                fs_s = fs_s * maxw / sw
            sy = my - main_h / 2 - fs_s * 0.62 - 6 * s
            ev(2, t0, t1, f"\\an5\\fn{fn_sub}\\fs{fs_s:.0f}{sub_bi}\\c{ass_color(col_sub)}\\bord{sub_bord:.1f}"
                          f"\\3c&H101010&\\3a&H60&\\shad{sub_shad:.1f}\\4a&H90&"
                          f"\\move({x:.0f},{sy + 18 * s:.0f},{x:.0f},{sy:.0f},0,160)\\fad(120,{OUT_MS})",
               _esc(sub_txt))
        # ---- phần lời SAU chữ chính (khi AI / người dùng đặt chữ chính ở giữa thẻ): dòng nhỏ bên dưới
        after_txt = " ".join(w["w"] for w in c.get("after") or []).strip(" ,.;:")
        if after_txt and c.get("t_after") is not None:
            after_txt = after_txt.upper() if cs.get("sub_upper", True) else up(after_txt)
            fs_a = fs_sub
            aw = F.measure(sub_font, after_txt, fs_a)
            if aw > maxw:
                fs_a = fs_a * maxw / aw
            ay = my + main_h / 2 + fs_a * 0.62 + 10 * s
            ta = min(max(float(c["t_after"]), t0), t1 - 0.05)
            ev(2, ta, t1, f"\\an5\\fn{fn_sub}\\fs{fs_a:.0f}{sub_bi}\\c{ass_color(col_sub)}\\bord{sub_bord:.1f}"
                          f"\\3c&H101010&\\3a&H60&\\shad{sub_shad:.1f}\\4a&H90&"
                          f"\\move({x:.0f},{ay - 14 * s:.0f},{x:.0f},{ay:.0f},0,160)\\fad(120,{OUT_MS})",
               _esc(after_txt))
        # ---- chữ chính
        kw = c["main"][c["key"]]["w"].strip(" ,.;:…")
        key_word = kw.upper() if main_upper else up(kw)
        text = "\n".join(body_lines)
        color_tags = [""] * len(text)
        if emph_col and key_word and len(c["main"]) > 1:
            pos_k = text.find(key_word)
            if pos_k >= 0:
                color_tags[pos_k] = f"\\c{ass_color(emph_col)}"
                if pos_k + len(key_word) < len(text):
                    color_tags[pos_k + len(key_word)] = f"\\c{ass_color(col_main)}"

        size_tags = {"fill": [""] * len(text), "glow": [""] * len(text)}
        if small_spans:
            fs_small = fm * ratio
            for a0, b0 in small_spans:
                size_tags["fill"][a0] += f"\\fs{fs_small:.0f}\\c{ass_color(col_sub)}"
                size_tags["glow"][a0] += f"\\fs{fs_small:.0f}"
                r0 = b0
                while r0 < len(text) and text[r0].isspace():
                    r0 += 1                         # trả lại cỡ chữ to ở ký tự đầu của từ to kế tiếp
                if r0 < len(text):
                    size_tags["fill"][r0] += f"\\fs{fm:.0f}\\c{ass_color(col_main)}"
                    size_tags["glow"][r0] += f"\\fs{fm:.0f}"

        def body_for(kind):
            tags = [color_tags[i] + size_tags[kind][i] for i in range(len(text))] if small_spans else color_tags
            if anim in PER_CHAR:
                return _per_char_body(anim, text, kind, glow_a, tags)
            out, buf = [], ""
            for i, ch in enumerate(text):
                if tags[i]:
                    out.append(_esc(buf))
                    out.append("{" + tags[i] + "}")
                    buf = ""
                buf += ch
            out.append(_esc(buf))
            return "".join(out)

        base = f"\\an5\\fn{fn_main}\\fs{fm:.0f}{main_bi}\\q2"
        intro_fill, fin = _anim_tags(anim, x, my, W, H, s, "fill", glow_a, 0.0)
        fad = f"\\fad({fin},{OUT_MS})" if anim != "neon" else f"\\fad(0,{OUT_MS})"
        if box:                                                 # khối nền sau chữ chính (kiểu bút dạ)
            from .motion import p_rrect
            bw = max(F.measure(font, L, fm) for L in body_lines) + 46 * s
            bh = main_h + 26 * s
            ev(0, tm, t1, f"\\an5\\pos({x:.0f},{my:.0f})\\p1\\bord0\\shad0\\c{ass_color(box_col)}"
                          f"\\fscx0\\t(0,200,\\fscx100)\\fad(0,{OUT_MS})", p_rrect(bw, bh, 14 * s))
        if glow > 0 and not box:
            intro_g, _ = _anim_tags(anim, x, my, W, H, s, "glow", glow_a, fm * 0.14 * glow)
            gtags = (base + f"\\1a&HFF&\\c{ass_color(glow_col)}\\3c{ass_color(glow_col)}\\3a{glow_a}"
                     f"\\bord{fm * 0.10 * glow:.1f}\\shad0" + ("" if anim == "blur_in" else f"\\blur{fm * 0.14 * glow:.1f}")
                     + intro_g + fad)
            ev(1, tm, t1, gtags, body_for("glow"))
        ftags = (base + f"\\c{ass_color(col_main)}\\3c{ass_color(out_col)}\\bord{outline:.1f}\\shad{shadow:.1f}"
                 f"\\4c&H000000&\\4a&H70&" + intro_fill + fad)
        ev(3, tm, t1, ftags, body_for("fill"))
        if anim == "glitch":                                    # 2 bản lệch đỏ / xanh rung trong 0,35 s đầu
            for k in range(5):
                a, b = tm + k * 0.07, tm + (k + 1) * 0.07
                for col, sgn in (("#FF2D55", 1), ("#00E5FF", -1)):
                    dx, dy = sgn * rnd.uniform(6, 16) * s, rnd.uniform(-6, 6) * s
                    ev(2, a, b, base + f"\\pos({x + dx:.0f},{my + dy:.0f})\\c{ass_color(col)}\\1a&H40&\\bord0\\shad0",
                       _esc(text))
        if anim == "shine":                                     # dải sáng quét qua chữ
            w_txt = max(F.measure(font, L, fm) for L in body_lines)
            band = max(30 * s, w_txt * 0.12)
            x0, x1 = x - w_txt / 2 - band, x + w_txt / 2 + band
            ytop, ybot = my - main_h / 2 - 10 * s, my + main_h / 2 + 10 * s
            ev(4, tm, t1, base + f"\\pos({x:.0f},{my:.0f})\\c&HFFFFFF&\\1a&H30&\\bord0\\shad0"
                                 f"\\clip({x0:.0f},{ytop:.0f},{x0 + band:.0f},{ybot:.0f})"
                                 f"\\t(250,750,\\clip({x1 - band:.0f},{ytop:.0f},{x1:.0f},{ybot:.0f}))\\fad(0,{OUT_MS})",
               _esc(text))
    return lines


# ------------------------------------------------------------------ các mẫu
# 16/11/2026 — theo mẫu "BÂY GIỜ CHỈ CÒN / 600 NGHÌN" của người dùng: MỌI mẫu chữ 2 tầng dùng chung font
# chữ to SVN-Gilroy Black + chữ nhỏ Montserrat ExtraBold, chữ nhỏ (dòng trên) = 2/3 cỡ chữ to, cả 2 dòng IN HOA. Màu / hiệu ứng giữ theo mẫu.
# 16/11/2026 (lần 2): người dùng yêu cầu dòng trên GẤP ĐÔI -> 2/3 cỡ chữ to.
MAIN_FONT, SUB_FONT, SUB_RATIO = "gilroy_black", "montserrat_xbold", 2 / 3
_OLD_RATIO = 1 / 3                               # tỉ lệ bản trước (cùng ngày) — dự án đã áp mẫu tự lên tỉ lệ mới


def _p(label, anim, highlight, font=MAIN_FONT, sub_font=SUB_FONT, **kw):
    kw.pop("sub_ratio", None)
    kw.setdefault("sub_upper", True)                             # dòng trên (chữ nhỏ) IN HOA như mẫu
    font, sub_font = MAIN_FONT, SUB_FONT                         # một bộ font cho cả 22 mẫu (theo mẫu người dùng)
    d = {"mode": "word", "effect": "card", "label": label, "anim": anim, "font": font, "sub_font": sub_font,
         "size": 118, "sub_ratio": SUB_RATIO, "color": "#FFFFFF", "highlight": highlight, "glow_color": highlight,
         "glow": 1.0, "outline": 0, "outline_color": "#0A0A0A", "max_words": 6, "main_words": 3, "uppercase": False,
         "main_upper": True, "emphasis_numbers": True, "box": False, "pos_x": 0.5, "pos_y": 0.70, "shadow": 0,
         "emphasis_color": None}
    d.update(kw)
    return d


CARD_PRESETS = {
    "tm_xanh_phat_sang": _p("Xanh phát sáng (như mẫu)", "pop", "#3FD0FF", glow_color="#1E8CFF"),
    "tm_hong_neon": _p("Hồng neon nhấp nháy", "neon", "#FF5FB0", glow_color="#FF2D95"),
    "tm_vang_nay": _p("Vàng nảy rơi", "bounce", "#FFD23F", glow_color="#FF9F1C"),
    "tm_chanh_truot": _p("Xanh chanh trượt lên", "slide_up", "#C8FF3D", glow_color="#5CFF2B"),
    "tm_trang_nhoe": _p("Trắng hiện từ nhòe", "blur_in", "#FFFFFF", glow_color="#9AD8FF", glow=0.7),
    "tm_do_sale": _p("Đỏ SALE co giãn", "stretch", "#FF3B30", font="montserrat_black", sub_font="montserrat_medium",
                     glow_color="#FF0000", emphasis_color="#FFD400"),
    "tm_danh_chu": _p("Đánh chữ trắng", "typewriter", "#FFFFFF", font="inter_black", sub_font="inter_semibold",
                      glow_color="#00E5FF", glow=0.6),
    "tm_truyen_tranh": _p("Truyện tranh bật từng chữ", "char_pop", "#FFE14D", font="bangers", sub_font="gilroy_bold",
                          glow=0, outline=7, outline_color="#111111", shadow=5, size=132),
    "tm_glitch": _p("Glitch công nghệ", "glitch", "#E8FFFF", font="oswald_bold", sub_font="inter_semibold",
                    glow_color="#00E5FF", glow=0.6, size=128),
    "tm_vang_anh_kim": _p("Vàng ánh kim quét sáng", "shine", "#FFC83D", font="panton_black",
                          glow_color="#FF8A00", glow=0.6),
    "tm_trang_phong": _p("Trắng thu vào", "zoom_out", "#FFFFFF", font="montserrat_black",
                         sub_font="montserrat_medium", glow_color="#FFB800", glow=0.5),
    "tm_cam_lat": _p("Cam lật 3D", "flip", "#FF8A1F", glow_color="#FF5A00"),
    "tm_tim_xoay": _p("Tím xoay vào", "rotate_in", "#C69CFF", glow_color="#8A4DFF"),
    "tm_cao_thu_khoang": _p("Chữ cao thu khoảng", "spacing", "#FFFFFF", font="bebas", sub_font="gilroy_medium",
                            glow_color="#3FD0FF", glow=0.6, size=150, sub_ratio=0.4, color="#7FE3FF"),
    "tm_ngoc_luot": _p("Xanh ngọc lướt ngang", "slide_left", "#2EF2C4", glow_color="#00B894"),
    "tm_but_da": _p("Bút dạ vàng (nền khối)", "pop", "#111111", box=True, box_color="#FFD400", glow=0,
                    emphasis_color="#D62828"),
    "tm_khoi_do": _p("Khối đỏ chữ trắng", "slide_up", "#FFFFFF", font="montserrat_black",
                     sub_font="montserrat_medium", box=True, box_color="#E11D48", glow=0),
    "tm_viet_tay": _p("Viết tay hồng phấn", "blur_in", "#FFB3D1", font="lobster", sub_font="quicksand_bold",
                      glow_color="#FF6FA8", glow=0.6, main_upper=False, size=128),
    "tm_song_xanh": _p("Gợn sóng xanh biển", "wave", "#5AB8FF", glow_color="#1E6BFF"),
    "tm_lat_tung_chu": _p("Lật từng chữ trắng-vàng", "char_flip", "#FFFFFF", font="gotham_ultra",
                          glow_color="#FFD400", glow=0.5, emphasis_color="#FFD400"),
    "tm_phong_to": _p("Phóng to dần xanh lá", "zoom_in", "#7CFF6B", glow_color="#00C853"),
    "tm_tu_duoi_len": _p("Trượt xuống trắng gọn", "slide_down", "#FFFFFF", font="inter_black",
                         sub_font="inter_semibold", glow=0, outline=4, shadow=3, pos_y=0.78),
}


# ------------------------------------------------------------------ sửa phụ đề theo 2 DÒNG (bảng: dòng trên / dòng to)
def card_rows(items: list[dict], cs: dict) -> list[dict]:
    """Từng thẻ đang hiển thị -> 1 hàng: dòng trên (chữ nhỏ), dòng dưới (chữ TO), dòng nhỏ dưới (nếu có)."""
    rows = []
    for idx, ch, a, b, ms in _parts_full(items, cs):
        if not ms:                                   # thẻ chỉ tầng 1 (phân tầng theo từ khóa)
            rows.append({"item": idx, "start": round(float(ch[0]["s"]), 3), "end": round(float(ch[-1]["e"]), 3),
                         "top": " ".join(w["w"] for w in ch), "main": "", "below": "",
                         "words": [dict(w) for w in ch], "tier1_only": True})
            continue
        r = {"item": idx, "start": round(float(ch[0]["s"]), 3), "end": round(float(ch[-1]["e"]), 3),
             "top": " ".join(w["w"] for w in ch[:a]), "main": " ".join(w["w"] for w in ch[a:b]),
             "below": " ".join(w["w"] for w in ch[b:]), "words": [dict(w) for w in ch]}
        if len(ms) > 1:                              # nhiều cụm chữ to: giữ lại nếu người dùng không sửa dòng TO
            r["mains"] = [[x - a, y - a] for x, y in ms]
            r["orig_main"] = r["main"]
        rows.append(r)
    return rows


def _retime(words: list[dict], tokens: list[str]) -> list[dict]:
    """Giữ mốc thời gian khi số từ không đổi (chỉ sửa chữ); đổi số từ -> chia lại trong đúng khoảng thời gian thẻ."""
    if len(tokens) == len(words):
        return [{**w, "w": t} for w, t in zip(words, tokens)]
    a, b = float(words[0]["s"]), float(words[-1]["e"])
    tot = sum(len(t) for t in tokens) or 1
    out, t0 = [], a
    for t in tokens:
        d = (b - a) * len(t) / tot
        out.append({"w": t, "s": round(t0, 3), "e": round(t0 + d, 3)})
        t0 += d
    return out


def apply_rows(items: list[dict], rows: list[dict]) -> list[dict]:
    """Ghi bảng 2 dòng về các mục phụ đề (thẻ = spec 'cards' rõ ràng; giữ mốc từ khi chỉ sửa chữ).
    Lỗi -> ValueError (dòng TO trống...). Không sửa `items` gốc."""
    out = [dict(it) for it in items]
    by: dict[int, list[dict]] = {}
    for r in rows:
        by.setdefault(int(r["item"]), []).append(r)
    for idx, rs in by.items():
        words, spec = [], []
        for k, r in enumerate(rs):
            top, main, below = (str(r.get(x) or "").split() for x in ("top", "main", "below"))
            if not main and r.get("tier1_only") and (top or below):
                toks = top + below                   # thẻ chỉ tầng 1 (phân tầng theo từ khóa) — giữ nguyên
                words += _retime(r["words"], toks)
                spec.append({"n": len(toks), "main": [0, 0]})
                continue
            if not main:
                raise ValueError(f"Thẻ {k + 1} của câu lúc {r['start']:.2f}s: dòng dưới (chữ TO) không được trống")
            toks = top + main + below
            words += _retime(r["words"], toks)
            c = {"n": len(toks), "main": [len(top), len(top) + len(main)]}
            if r.get("mains") and " ".join(main) == " ".join(str(r.get("orig_main") or "").split()):
                c["mains"] = [[x + len(top), y + len(top)] for x, y in r["mains"]]
                c["main"] = [c["mains"][0][0], c["mains"][-1][1]]
            spec.append(c)
        it = out[idx]
        it["text"] = " ".join(w["w"] for w in words)
        it["words"] = words
        it["cards"] = spec
    return out


def move_word(row: dict, direction: str) -> dict:
    """'down': từ CUỐI dòng trên xuống ĐẦU dòng to; 'up': từ ĐẦU dòng to lên CUỐI dòng trên (giữ ít nhất 1 từ to);
    'below_up': từ đầu dòng nhỏ dưới lên cuối dòng to; 'main_below': từ cuối dòng to xuống dòng nhỏ dưới."""
    top, main, below = (str(row.get(x) or "").split() for x in ("top", "main", "below"))
    if direction == "down" and top:
        main.insert(0, top.pop())
    elif direction == "up" and len(main) > 1:
        top.append(main.pop(0))
    elif direction == "below_up" and below:
        main.append(below.pop(0))
    elif direction == "main_below" and len(main) > 1:
        below.insert(0, main.pop())
    return {**row, "top": " ".join(top), "main": " ".join(main), "below": " ".join(below)}


def merge_rows(rows: list[dict], i: int) -> list[dict]:
    """Gộp thẻ i với thẻ i+1 (chỉ khi cùng câu): dòng trên giữ của thẻ i, phần còn lại vào dòng to."""
    if i + 1 >= len(rows) or rows[i]["item"] != rows[i + 1]["item"]:
        raise ValueError("Chỉ gộp được 2 thẻ liền nhau của CÙNG một câu phụ đề")
    a, b = rows[i], rows[i + 1]
    main = " ".join(x for x in (a["main"], a.get("below"), b.get("top"), b["main"]) if x)
    m = {**a, "main": main, "below": b.get("below") or "", "end": b["end"], "words": a["words"] + b["words"]}
    return rows[:i] + [m] + rows[i + 2:]


def split_row(rows: list[dict], i: int) -> list[dict]:
    """Tách thẻ i làm đôi theo số từ (mốc thời gian theo từ); mỗi nửa: dòng to = phần cuối (tự chọn lại)."""
    r = rows[i]
    toks = (r.get("top") or "").split() + r["main"].split() + (r.get("below") or "").split()
    if len(toks) < 2:
        raise ValueError("Thẻ chỉ có 1 từ — không tách được")
    words = _retime(r["words"], toks)
    k = len(toks) // 2
    halves = []
    for part in (words[:k], words[k:]):
        n = len(part)
        a = 0 if n <= 2 else max(1, n - 3)
        halves.append({"item": r["item"], "start": part[0]["s"], "end": part[-1]["e"],
                       "top": " ".join(w["w"] for w in part[:a]), "main": " ".join(w["w"] for w in part[a:]),
                       "below": "", "words": part})
    return rows[:i] + halves + rows[i + 1:]
