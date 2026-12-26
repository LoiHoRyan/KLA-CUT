"""Bộ câu KIỂM THỬ giọng AI — lời bán hàng KLACUT CHƯA TỪNG có trong kịch bản thu âm (không dùng để huấn luyện).

Mỗi câu: (mã, nhóm, lời, [thuật ngữ thương hiệu cần đọc đúng]). Thuật ngữ được kiểm bằng Whisper (có nghe thấy không)
và bằng tai bạn (phiếu nghe). Độ mới: mọi câu có độ giống < 0,75 với từng câu trong kịch bản đã thu (kiểm tự động).
Do KLACUT soạn cho thương hiệu của bạn; giá / mã giảm giá là VÍ DỤ để thử cách đọc số, không phải chính sách thật.
"""
from __future__ import annotations

from . import vi_text

NOVELTY_MAX = 0.75
BRAND_VARIANTS = {            # cách Whisper có thể viết đúng thuật ngữ (đã chuẩn hóa: chữ thường, bỏ dấu cách thừa)
    "KLACUT": ["kla", "za ta", "da ta"],
    "KLACUT Sport": ["kla sport", "kla spot", "za ta sport"],
    "klacutsport chấm com": ["klacutsport chấm com", "klacutsport.com", "kla sport chấm com", "kla sport.com"],
    "Shopee": ["shopee", "sốp pi", "shoppe", "sopi"],
    "TikTok Shop": ["tiktok shop", "tik tok shop", "tiktokshop"],
    "Zalo": ["zalo", "za lô", "da lô"],
    "pickleball": ["pickleball", "pickle ball", "pic ơ bon", "pick ball"],
    "livestream": ["livestream", "live stream", "lai trym", "lai sờ trym"],
    "mè kim cương": ["mè kim cương"],
    "fanpage": ["fanpage", "fan page", "phen pết"],
    "freeship": ["freeship", "free ship", "phi ship"],
    "size": ["size", "sai", "sài"],
}

SENTENCES: list[tuple[str, str, str, list[str]]] = [
    # --- kêu gọi mua
    ("E01", "keu_goi", "Cả nhà ơi, lô áo cầu lông mới của KLACUT vừa về sáng nay, ai nhắm mẫu nào thì chốt sớm giúp mình nha.", ["KLACUT"]),
    ("E02", "keu_goi", "Số lượng áo in sẵn đợt này có hạn, hết là phải chờ xưởng in thêm gần hai tuần mới có lại.", []),
    ("E03", "keu_goi", "Bạn nào đang tìm áo đấu cho cả đội thì nhắn ngay cho KLACUT để được báo giá trong vòng mười lăm phút.", ["KLACUT"]),
    ("E04", "keu_goi", "Đừng để tới sát ngày giải mới đặt nhé, vì mùa này xưởng nhận đơn đồng phục kín lịch rồi.", []),
    ("E05", "keu_goi", "Bấm vào giỏ hàng màu cam ở góc màn hình, chọn màu, chọn size là xong, cực kỳ đơn giản.", ["size"]),
    ("E06", "keu_goi", "Mình để link sản phẩm ngay dưới video, cả nhà vào xem bảng màu đầy đủ rồi đặt luôn cho tiện.", []),
    ("E07", "keu_goi", "Tối nay tám giờ KLACUT lên sóng livestream, mở bán riêng hai mẫu áo pickleball chưa từng công bố.", ["KLACUT", "livestream", "pickleball"]),
    ("E08", "keu_goi", "Ai mua đủ một bộ áo và quần trong hôm nay thì được tặng thêm đôi băng cổ tay cùng màu.", []),
    # --- giá / khuyến mãi (đọc số)
    ("E09", "gia", "Áo thi đấu tay ngắn hiện có giá một trăm tám mươi lăm nghìn, mua từ ba chiếc trở lên còn một trăm sáu mươi.", []),
    ("E10", "gia", "Đồng phục in tên và số áo cho đội mười hai người, trọn gói chỉ khoảng hai triệu bốn trăm nghìn đồng.", []),
    ("E11", "gia", "Từ nay tới hết chủ nhật, mọi đơn trên hai trăm nghìn đều được freeship toàn quốc.", ["freeship"]),
    ("E12", "gia", "Nhập mã KLACUT hai lăm khi thanh toán để giảm ngay hai mươi lăm nghìn cho đơn đầu tiên của bạn.", ["KLACUT"]),
    ("E13", "gia", "Quần short thể thao đang giảm ba mươi phần trăm, từ một trăm bốn mươi nghìn còn chưa tới một trăm nghìn.", []),
    ("E14", "gia", "Giá sỉ cho câu lạc bộ áp dụng từ hai mươi áo, càng đặt nhiều thì đơn giá mỗi áo càng mềm.", []),
    ("E15", "gia", "Khung giờ vàng mười hai giờ trưa, mười chiếc áo đầu tiên chỉ còn chín mươi chín nghìn thôi.", []),
    ("E16", "gia", "Phí in thêm logo câu lạc bộ ở tay áo là mười lăm nghìn mỗi chiếc, không tính thêm phí làm khuôn.", []),
    # --- giới thiệu sản phẩm
    ("E17", "san_pham", "Mẫu áo Tia Chớp dùng vải mè kim cương co giãn bốn chiều, vung vợt mạnh cũng không thấy bó vai.", ["mè kim cương"]),
    ("E18", "san_pham", "Phần nách được may lỗ thoáng siêu nhỏ, nên đánh liền hai tiếng đồng hồ lưng áo vẫn khô ráo.", []),
    ("E19", "san_pham", "Màu in được ép nhiệt ở một trăm chín mươi độ, giặt máy cả trăm lần vẫn giữ màu tươi như mới.", []),
    ("E20", "san_pham", "Cổ áo bo dệt mềm, ôm vừa vặn mà không cấn gáy, mặc đi chơi hay đi đánh giải đều hợp.", []),
    ("E21", "san_pham", "Dòng áo pickleball có túi nhỏ sau lưng để đựng bóng, chi tiết mà nhiều bạn chơi rất thích.", ["pickleball"]),
    ("E22", "san_pham", "Váy cầu lông cho chị em có đường xếp ly nhẹ, xoay người đỡ cầu trông vừa gọn vừa duyên.", []),
    ("E23", "san_pham", "Vải áo nhẹ chỉ khoảng một trăm ba mươi gam, cầm trên tay cảm giác như không có trọng lượng.", []),
    ("E24", "san_pham", "Bộ sưu tập Mùa Hè Rực Lửa gồm sáu tông màu, từ đỏ cam nổi bật tới xanh rêu trầm tính.", []),
    # --- hỏi đáp / tư vấn
    ("E25", "hoi_dap", "Bạn cao một mét bảy, nặng sáu mươi tám ký thì mình khuyên lấy size L để mặc thoải mái nhất.", ["size"]),
    ("E26", "hoi_dap", "Nhiều bạn hỏi áo có bị xù lông không, câu trả lời là không, vì sợi vải được xử lý chống xù từ đầu.", []),
    ("E27", "hoi_dap", "Lỡ chọn sai size cũng đừng lo, trong vòng một tuần KLACUT nhận đổi sang cỡ khác mà không tính phí.", ["KLACUT", "size"]),
    ("E28", "hoi_dap", "Đơn đồng phục thường mất khoảng năm tới bảy ngày, gấp thì xưởng có thể làm nhanh trong ba ngày.", []),
    ("E29", "hoi_dap", "Áo trắng có bị lộ không ạ? Dạ không đâu, vải dày vừa phải nên mặc ra nắng vẫn rất yên tâm.", []),
    ("E30", "hoi_dap", "Bạn muốn in tên riêng lên áo thì ghi chú khi đặt hàng, nhân viên sẽ gọi xác nhận lại font chữ.", []),
    ("E31", "hoi_dap", "Giặt áo bằng nước lạnh, lộn trái khi phơi và tránh ngâm thuốc tẩy, như vậy áo sẽ bền lâu hơn.", []),
    ("E32", "hoi_dap", "Ở tỉnh xa vẫn đặt được nhé, hàng gửi qua đơn vị vận chuyển và cho kiểm tra trước khi thanh toán.", []),
    # --- thương hiệu / kênh bán (phát âm thương hiệu)
    ("E33", "thuong_hieu", "Gian hàng KLACUT Sport trên Shopee vừa được gắn nhãn Mall, cả nhà mua yên tâm hàng chính hãng.", ["KLACUT Sport", "Shopee"]),
    ("E34", "thuong_hieu", "Bên TikTok Shop của KLACUT đang có chương trình mua một tặng một vào mỗi tối thứ sáu.", ["TikTok Shop", "KLACUT"]),
    ("E35", "thuong_hieu", "Muốn xem bảng size chi tiết, bạn truy cập klacutsport chấm com hoặc nhắn tin qua Zalo của shop.", ["klacutsport chấm com", "size", "Zalo"]),
    ("E36", "thuong_hieu", "Theo dõi fanpage KLACUT để không bỏ lỡ những mẫu thiết kế giới hạn ra mắt mỗi tháng.", ["fanpage", "KLACUT"]),
    ("E37", "thuong_hieu", "Mỗi chiếc áo rời xưởng KLACUT đều được kiểm tra đường may ba lần trước khi đóng gói gửi đi.", ["KLACUT"]),
    ("E38", "thuong_hieu", "KLACUT tự hào là xưởng gia đình, làm áo bằng cái tâm của người cũng mê cầu lông như các bạn.", ["KLACUT"]),
    # --- câu dài / câu ngắn (độ ổn định)
    ("E39", "dai", "Hôm trước có một đội phong trào ở Cần Thơ đặt bốn mươi bộ đồng phục, tới ngày khai mạc cả đội lên hình "
                   "đều tăm tắp, anh đội trưởng gọi điện cảm ơn mà mình vui suốt cả tuần.", []),
    ("E40", "ngan", "Chốt đơn thôi cả nhà ơi!", []),
]


def script_texts_from_repo() -> list[str]:
    """Các câu đã thu: kịch bản mặc định + kịch bản bổ sung (docs/ai-remake/voice-script-bo-sung/*.txt)."""
    from pathlib import Path
    from .corpus_vi import SENTENCES as BUILTIN
    out = [t for ts in BUILTIN.values() for t in ts]
    d = Path(__file__).resolve().parents[2] / "docs" / "ai-remake" / "voice-script-bo-sung"
    for f in sorted(d.glob("*.txt")):
        out += [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return out


def novelty(script_texts: list[str]) -> list[dict]:
    """Với mỗi câu kiểm thử: câu kịch bản giống nhất + độ giống (difflib trên lời đã chuẩn hóa) + chứa nhau hay không."""
    norm = [(t, vi_text.norm_text(t)) for t in script_texts]
    res = []
    for sid, cat, text, _ in SENTENCES:
        n = vi_text.norm_text(text)
        best, best_t = 0.0, ""
        for t, nt in norm:
            s = vi_text.similar(n, nt)
            if s > best:
                best, best_t = s, t
        contained = any(len(nt) > 20 and (nt in n or n in nt) for _, nt in norm)
        res.append({"id": sid, "max_similarity": round(best, 3), "closest": best_t, "contained": contained,
                    "ok": best < NOVELTY_MAX and not contained})
    return res


def brand_hits(transcript: str, terms: list[str]) -> dict:
    t = " ".join(vi_text.nfc(transcript).lower().split())
    return {term: any(v in t for v in BRAND_VARIANTS.get(term, [term.lower()])) for term in terms}


def syllables(text: str) -> int:
    return len(vi_text.norm_spoken(text).split())

# Bộ KIỂM THỬ PHÁT ÂM (Phase 3a.1-C): thương hiệu, Comfort, mã sản phẩm (giữ số 0 đầu), size, câu nhiều thuật ngữ.
# Giá / mã là VÍ DỤ để thử cách đọc, không phải hàng thật.
PRON: list[tuple[str, str, str]] = [
    ("P01", "thuong_hieu", "KLACUT vừa mở thêm kho hàng mới ở Bình Dương để giao đơn nhanh hơn."),
    ("P02", "thuong_hieu", "Tìm KLACUT Sport trên Shopee hoặc vào klacutsport.com để xem đủ mẫu."),
    ("P03", "thuong_hieu", "Nhập mã KLACUT05 trước tám giờ tối để được giảm thêm năm phần trăm."),
    ("P04", "comfort", "Dòng áo Comfort mặc ở nhà hay đi tập đều mềm và mát."),
    ("P05", "comfort", "Bộ Comfort màu xám tro đang bán chạy nhất tuần này."),
    ("P06", "comfort", "Ai thích chất vải mỏng nhẹ thì chọn Comfort, còn thích dày dặn thì lấy dòng thi đấu."),
    ("P07", "ma_sp", "Mẫu ZT012 còn đủ màu đen, trắng và xanh than."),
    ("P08", "ma_sp", "Mã ZCT005 là áo khoác gió, nhẹ và gấp gọn được."),
    ("P09", "ma_sp", "Bạn ghi giúp mình mã YN007 vào ghi chú đơn hàng nhé."),
    ("P10", "ma_sp", "Quần BS2-014 có túi khóa kéo hai bên, rất tiện khi chạy bộ."),
    ("P11", "ma_sp", "Váy CT09 chỉ còn ba chiếc cuối cùng trong kho."),
    ("P12", "ma_sp", "Mẫu ZT120 và ZT102 khác nhau ở phần cổ áo, bạn nhìn kỹ hình nhé."),
    ("P13", "ma_sp", "Đơn này gồm ZCT-105, YN-120 và CT-090, tổng cộng ba sản phẩm."),
    ("P14", "size", "Áo này có đủ size S, size M, size L và size XL."),
    ("P15", "size", "Anh nặng tám mươi ký thì lấy size XXL cho thoải mái."),
    ("P16", "size", "Mẫu đồ đôi này chỉ may từ size M đến XXXL, chưa có cỡ nhỏ hơn."),
    ("P17", "nhieu_tu", "Áo KLACUT Comfort mã ZT012 size L đang giảm còn một trăm năm mươi nghìn."),
    ("P18", "nhieu_tu", "Combo ZCT005 size XL và quần BS2-014 size L chỉ có trên TikTok Shop của KLACUT."),
    ("P19", "nhieu_tu", "Khách lấy hai áo YN007 size M, một áo Comfort size S, KLACUT gói chung một hộp."),
    ("P20", "nhieu_tu", "Nhắn Zalo cho KLACUT mã CT09 cùng size bạn mặc, shop kiểm kho ngay."),
    ("P21", "doi_chung", "BS khám xong dặn mình nghỉ ngơi, CT scan cũng bình thường."),
    ("P22", "doi_chung", "Đội mình có năm thành viên, ai cũng mặc vừa, chỉ một bạn cần cỡ lớn hơn."),
    ("P23", "doi_chung", "Gói cước 5M rất rẻ, còn chữ M trên logo là viết tắt của tên đội."),
    ("P24", "nhieu_tu", "KLACUT, KLACUT Sport và Comfort đều là thương hiệu của xưởng mình."),
    # Bổ sung theo quy tắc phát âm chốt 2026-10-26 (size nối chuỗi, size lớn, chữ S trong từ/mã, mã + size)
    ("P25", "size", "Áo này có đủ size S, M, L, XL, XXL và XXXL, bạn cứ chọn thoải mái."),
    ("P26", "size", "Ai mặc size 2XL hoặc 3XL thì nhắn riêng để xưởng may thêm."),
    ("P27", "doi_chung", "Đợt SALE này có thêm mẫu XS cho bé, còn bộ SS24 thì hết rồi."),
    ("P28", "nhieu_tu", "Mã BS2-014 size S và mã ZT012S size XL đều còn đủ hàng."),
    ("P29", "ma_sp", "Mẫu YN010 và CT-200 đang chạy khuyến mãi cuối tuần."),
    ("P30", "nhieu_tu", "KLACUT Comfort size XXL mã ZCT-020 vừa về thêm hai chục chiếc."),
]

TERM_VARIANTS = {   # cách Whisper có thể viết khi đọc ĐÚNG (đã chuẩn hóa chữ thường)
    "kla": ["kla", "za ta", "da ta", "gia ta", "gia-ta", "yata", "ya ta", "jata", "ja ta", "dkla", "giata", "dăta"],
    "klacutsport": ["klacutsport", "kla sport", "da ta sport", "gia ta sport", "yata sport", "kla spot", "yatasport",
                  "jatasport", "gia ta spot"],
    "comfort": ["comfort", "com fort", "comphot", "com phợt", "căm phợt", "cam phot", "com phot", "con phợt", "con pho",
                "căm fơ", "comfor", "cum fort", "cămphợt", "comforts"],
}


# Cách Whisper có thể ghi lại TÊN CHỮ CÁI khi nghe đọc mã (giọng Nam: d = gi = z). Chỉ dùng để CHẤM, không để đọc.
LETTER_HEARD = {"Z": ["z", "dét", "zét", "giét", "d", "g", "gi"], "T": ["t", "tê"], "C": ["c", "xê", "x"],
                "Y": ["y", "i", "j"], "N": ["n", "nờ", "en"], "B": ["b", "bê"], "S": ["s", "ét", "x"],
                "K": ["k", "ca"], "M": ["m", "mờ", "em"], "L": ["l", "lờ", "eo"], "X": ["x", "ích", "xích"]}
SIZE_EQUIV = {"XXL": ["2xl", "xxl"], "XXXL": ["3xl", "xxxl"], "2XL": ["2xl", "xxl"], "3XL": ["3xl", "xxxl"],
              "4XL": ["4xl"], "5XL": ["5xl"]}


def _code_forms(prefix: str, digits: str) -> list[str]:
    import itertools
    alts = [LETTER_HEARD.get(ch, [ch.lower()]) if ch.isalpha() else [vi_text.norm_spoken(ch)] for ch in prefix]
    dw = " ".join(vi_text.norm_spoken(d) for d in digits)          # TỪNG chữ số -> số 0 đầu phải có
    out = set()
    for combo in itertools.product(*alts):
        out.add(" ".join(combo) + " " + dw)
        if all(len(c) == 1 for c in combo):
            out.add("".join(combo) + " " + dw)                 # "zt không một hai" (Whisper viết liền chữ cái)
    return sorted(out)


def term_checks(text: str, lex: dict) -> list[dict]:
    """Các thuật ngữ cần đọc đúng trong câu + các dạng chấp nhận được khi Whisper nghe lại (so trên vi_text.norm_spoken).
    Thương hiệu (KLACUT / klacutsport / Comfort) được tìm cả khi Whisper viết DÍNH liền ("YataSport", "jatasport.com")."""
    from . import lexicon as LX
    out = []
    for h in LX.plan(text, lex):
        rule = h["rule"]
        brand = rule in TERM_VARIANTS
        if brand:
            forms = TERM_VARIANTS[rule]
        elif rule.startswith("mã "):
            src = h["src"].replace("-", "")
            pref = rule[3:]
            digits = "".join(d for d in src[len(pref):] if d.isdigit())
            forms = _code_forms(pref, digits) + [h["out"]]
        elif rule.startswith("size "):
            tok = rule[5:]
            eq = SIZE_EQUIV.get(tok, [])
            short = ([tok.lower()] + eq) if len(tok) > 1 else [f"{w} {tok.lower()}" for w in ("size", "sai", "cỡ", "từ", "đến", "và")]
            forms = short + [h["out"]]
        else:
            forms = [h["src"].lower()]
        out.append({"term": h["src"], "rule": rule, "brand": brand,
                    "accept": sorted({vi_text.norm_spoken(f) for f in forms} | ({f.replace(" ", "") for f in forms} if brand else set()))})
    return out


def term_hits(heard: str, checks: list[dict]) -> list[dict]:
    hn = " " + vi_text.norm_spoken(heard) + " "
    raw = " " + " ".join(vi_text.nfc(heard).lower().split()) + " "
    glued = raw.replace(" ", "")
    res = []
    for c in checks:
        ok = any(f" {a} " in hn or f" {a} " in raw for a in c["accept"])
        if not ok and c.get("brand"):
            ok = any(a.replace(" ", "") in glued for a in c["accept"] if len(a.replace(" ", "")) >= 4)
        res.append({**c, "ok": ok})
    return res



def term_ok_glued(rule: str, src: str, heard: str) -> bool:
    """Chấm NỚI (chỉ để tham khảo, báo cáo tách riêng): chấp nhận khi Whisper viết DÍNH mã / size đã đọc đúng,
    vd "ZCT005SXL" (mã ZCT005 + size XL), "BS 2014", "ZT012XL". Mã: tiền tố (chữ cái nghe được) + ĐÚNG dãy số (giữ số 0).
    Size: chữ size đứng ngay sau "size"/"cỡ" hoặc ngay sau chữ số của mã."""
    import itertools
    import re
    raw = vi_text.nfc(heard).lower().replace("-", "").replace(".", "")
    if rule.startswith("mã "):
        pref = rule[3:]
        digits = "".join(c for c in src.replace("-", "")[len(pref):] if c.isdigit())
        alts = [LETTER_HEARD.get(ch, [ch.lower()]) if ch.isalpha() else [ch] for ch in pref]
        for combo in itertools.product(*alts):
            if all(len(c) == 1 for c in combo) and re.search(
                    r"(?<![a-z0-9])" + re.escape("".join(combo)) + r"\s?" + digits + r"(?!\d)", raw):
                return True
        return False
    if rule.startswith("size "):
        tok = rule[5:]
        forms = [tok.lower()] + SIZE_EQUIV.get(tok, [])
        return any(re.search(r"(?:size|sai|cỡ|\d)\s?" + re.escape(f) + r"(?![a-z])", raw) for f in forms)
    return False
