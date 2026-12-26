"""Bước 2 — nguồn tìm kiếm. Phase A chỉ bật YouTube / Shorts (kết quả tìm kiếm công khai qua yt-dlp, không đăng nhập).
Các nền tảng khác: không có cách tìm kiếm công khai hợp lệ cho phần mềm cá nhân -> hiển thị 'chưa hỗ trợ', không giả lập."""
from __future__ import annotations

SOURCES = {
    "youtube": {"label": "YouTube / Shorts", "supported": True, "keyword": True, "modes": ["keyword", "link"],
                "note": "Tìm theo từ khóa (kết quả công khai, yt-dlp). Chỉ tải video giấy phép Creative Commons hoặc bạn xác "
                        "nhận có quyền."},
    "tiktok": {"label": "TikTok", "supported": True, "keyword": False, "browser": True, "modes": ["browser", "channel", "link"],
               "note": "Tìm theo từ khóa bằng TRÌNH DUYỆT (nút 'AI TÌM TẤT CẢ NGUỒN': Edge, tab 'Top' công khai, không đăng "
                       "nhập). Gặp CAPTCHA -> dừng, không giải hộ; khi đó dùng @kênh hoặc dán link. Không ổn định 100% (TikTok "
                       "có thể hiện CAPTCHA bất cứ lúc nào). Chỉ tải video của bạn hoặc đã được phép."},
    "douyin": {"label": "Douyin", "supported": False, "note": "Chế độ chờ: yt-dlp cần cookie douyin.com; KLACUT không tự lấy "
               "cookie (bạn chọn 03/11/2026)."},
    "facebook": {"label": "Facebook / Reels", "supported": True, "keyword": False, "browser": True, "login": True,
                 "modes": ["browser"],
                 "note": "THỬ NGHIỆM — cần bạn tự đăng nhập Facebook trong cửa sổ KLACUT ('Đăng nhập nguồn…'). Thăm dò "
                         "04/11/2026: đã đăng nhập thì trang tìm video hiện kết quả nhưng KHÔNG đưa link video vào trang -> "
                         "nhiều lần đọc được 0 video; khi đó báo 'không đọc được'. Gặp xác minh / tạm chặn -> dừng."},
    "instagram": {"label": "Instagram", "supported": True, "keyword": False, "browser": True, "login": True,
                  "modes": ["browser"],
                  "note": "Cần bạn tự đăng nhập Instagram trong cửa sổ KLACUT ('Đăng nhập nguồn…'). Tìm theo từ khóa / hashtag "
                          "-> lưới bài (ảnh + reel) kèm ảnh bìa. Từ khóa tiếng Anh / tên thương hiệu cho nhiều kết quả hơn "
                          "tiếng Việt. Gặp xác minh / tạm chặn -> dừng, không xử lý hộ."},
    "pinterest": {"label": "Pinterest", "supported": False, "note": "Chưa làm. Thăm dò 04/11/2026: chưa đăng nhập thì tìm "
                  "kiếm trả 0 ghim."},
    "shopee": {"label": "Shopee", "supported": False, "note": "Chưa làm. Thăm dò 04/11/2026: chuyển sang trang 'Cần đăng nhập' "
               "(kiểm tra lưu lượng)."},
    "taobao": {"label": "Taobao / 1688", "supported": False, "note": "Chưa làm. Thăm dò 04/11/2026: Taobao đòi đăng nhập; "
               "1688 trả ~45 sản phẩm công khai."},
    "xiaohongshu": {"label": "Xiaohongshu", "supported": False, "note": "Chưa làm. Thăm dò 04/11/2026: 'đăng nhập để xem kết "
                    "quả tìm kiếm'."},
}


def _ydl(opts: dict):
    import yt_dlp
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, **opts})


def _thumb(e: dict) -> str | None:
    th = e.get("thumbnails") or []
    if th:
        best = max(th, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        return best.get("url")
    return e.get("thumbnail") or (f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg" if e.get("id") else None)


CC_FILTER = "EgIwAQ%253D%253D"         # bộ lọc 'Creative Commons' của trang tìm kiếm YouTube


def youtube_search(query: str, n: int = 15, ydl_factory=None, cc_only: bool = False) -> list[dict]:
    """Tìm nhanh (không mở từng video): id, tiêu đề, kênh, thời lượng, ảnh xem trước. Quyền / độ phân giải: check().
    cc_only: dùng bộ lọc Creative Commons của chính YouTube (vẫn phải check() để xác nhận giấy phép từng video)."""
    if cc_only:
        from urllib.parse import quote_plus
        target = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={CC_FILTER}"
        opts = {"extract_flat": "in_playlist", "playlistend": int(n)}
    else:
        target, opts = f"ytsearch{int(n)}:{query}", {"extract_flat": "in_playlist"}
    with (ydl_factory or _ydl)(opts) as ydl:
        info = ydl.extract_info(target, download=False)
    out = []
    for e in ((info or {}).get("entries") or [])[:int(n)]:
        if not e or not e.get("id"):
            continue
        url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={e['id']}"
        out.append({"platform": "youtube", "source_id": e["id"], "url": url, "title": e.get("title") or "",
                    "author": e.get("channel") or e.get("uploader") or "", "author_url": e.get("channel_url") or "",
                    "duration": e.get("duration"), "thumbnail": _thumb(e), "view_count": e.get("view_count"),
                    "shorts": "/shorts/" in url, "kind": "video"})
    return out


def youtube_check(url: str, ydl_factory=None) -> dict:
    """Mở 1 video (không tải): giấy phép theo nguồn, độ phân giải, tỉ lệ dọc, tác giả. Không vượt đăng nhập."""
    with (ydl_factory or _ydl)({}) as ydl:
        e = ydl.extract_info(url, download=False)
    w, h = e.get("width"), e.get("height")
    if not (w and h):
        fm = [f for f in e.get("formats") or [] if f.get("width") and f.get("height") and f.get("vcodec") not in (None, "none")]
        if fm:
            best = max(fm, key=lambda f: f["width"] * f["height"])
            w, h = best["width"], best["height"]
    lic = e.get("license") or ""
    return {"license": lic, "creative_commons": "creative commons" in lic.lower(),
            "width": w, "height": h, "vertical": bool(w and h and h > w), "duration": e.get("duration"),
            "author": e.get("channel") or e.get("uploader") or "", "author_url": e.get("channel_url") or e.get("uploader_url") or "",
            "title": e.get("title") or "", "description": (e.get("description") or "")[:1000],
            "tags": [str(t) for t in (e.get("tags") or [])][:25], "upload_date": e.get("upload_date"), "availability": e.get("availability"),
            "live": bool(e.get("is_live")), "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S")}


# ------------------------------------------------------------------ TikTok (Phase C) — theo kênh / link, không đăng nhập
import re as _re

TT_VIDEO = _re.compile(r"https?://(?:www\.|m\.)?tiktok\.com/@([^/?#]+)/video/(\d+)")
TT_SHORT = _re.compile(r"https?://(?:vt|vm)\.tiktok\.com/[A-Za-z0-9]+/?")
YT_LINK = _re.compile(r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def platform_of(url: str) -> str | None:
    u = (url or "").strip()
    if TT_VIDEO.match(u) or TT_SHORT.match(u):
        return "tiktok"
    if YT_LINK.match(u):
        return "youtube"
    if _re.match(r"https?://(?:www\.|v\.|m\.)?(?:ies)?douyin\.com/", u):
        return "douyin"
    for k, pat in (("facebook", r"facebook\.com|fb\.watch"), ("instagram", r"instagram\.com"),
                   ("pinterest", r"pinterest\.|pin\.it"), ("shopee", r"shopee\."), ("taobao", r"taobao\.com|1688\.com"),
                   ("xiaohongshu", r"xiaohongshu\.com|xhslink\.com")):
        if _re.search(pat, u):
            return k
    return None


def _handle(h: str) -> str:
    h = (h or "").strip()
    m = _re.search(r"tiktok\.com/@([^/?#]+)", h)
    h = m.group(1) if m else h.lstrip("@")
    if not _re.fullmatch(r"[A-Za-z0-9._]{2,40}", h):
        raise ValueError(f"Tên kênh TikTok không hợp lệ: {h!r} (dạng @ten.kenh)")
    return h


def _tt_thumbs(e: dict) -> list[str]:
    """Ảnh bìa TĨNH của video TikTok (bỏ ảnh động), ảnh lớn trước — dùng cho lưới + so khớp CLIP."""
    th = [t for t in e.get("thumbnails") or [] if t.get("url") and "dynamic" not in str(t.get("id", "")).lower()]
    th.sort(key=lambda t: -((t.get("width") or 0) * (t.get("height") or 0) or (t.get("preference") or 0)))
    out = [t["url"] for t in th]
    if e.get("thumbnail") and e["thumbnail"] not in out:
        out.insert(0, e["thumbnail"])
    return out[:4]


def tiktok_item(e: dict) -> dict:
    vid = str(e.get("id"))
    author = e.get("uploader") or e.get("channel") or ""
    url = e.get("webpage_url") or (f"https://www.tiktok.com/@{author}/video/{vid}" if author else e.get("url"))
    thumbs = _tt_thumbs(e)
    return {"platform": "tiktok", "source_id": vid, "url": url, "title": (e.get("title") or e.get("description") or "")[:300],
            "author": author, "author_url": e.get("uploader_url") or (f"https://www.tiktok.com/@{author}" if author else ""),
            "duration": e.get("duration"), "thumbnail": thumbs[0] if thumbs else None, "view_count": e.get("view_count"),
            "shorts": True, "kind": "video"}


def tiktok_channel(handle: str, n: int = 20, ydl_factory=None, channel_id: str | None = None) -> list[dict]:
    """Danh sách video mới nhất của 1 kênh công khai (không đăng nhập). Thông tin chi tiết: tiktok_check().
    TikTok đôi khi không trả mã kênh từ trang @kênh ('Unable to extract secondary user ID') -> thử lại 1 lần, rồi dùng mã
    kênh (channel_id) lấy từ 1 video của chính kênh đó (cách yt-dlp hướng dẫn) nếu có."""
    h = _handle(handle)
    targets = [f"https://www.tiktok.com/@{h}", f"https://www.tiktok.com/@{h}"] + ([f"tiktokuser:{channel_id}"] if channel_id else [])
    last = None
    info = None
    for t in targets:
        try:
            with (ydl_factory or _ydl)({"extract_flat": True, "playlistend": int(n)}) as ydl:
                info = ydl.extract_info(t, download=False)
            break
        except Exception as e:
            last = e
    if info is None:
        hint = "" if channel_id else " — dán 1 link video của kênh này (nút 'Thêm link') rồi lấy lại kênh"
        raise RuntimeError(f"{str(last)[:240]}{hint}")
    out = []
    for e in ((info or {}).get("entries") or [])[:int(n)]:
        if not e or not e.get("id"):
            continue
        e = {**e, "uploader": e.get("uploader") or h}
        if not e.get("webpage_url"):
            e["webpage_url"] = e.get("url") if str(e.get("url", "")).startswith("http") else None
        out.append(tiktok_item(e))
    return out


def tiktok_check(url: str, ydl_factory=None) -> dict:
    """Mở 1 video TikTok (không tải): tác giả, mô tả, hashtag, thời lượng, độ phân giải, ảnh bìa. TikTok không có giấy phép
    Creative Commons -> quyền luôn 'chưa rõ' cho tới khi bạn xác nhận (của tôi / đã được phép)."""
    with (ydl_factory or _ydl)({}) as ydl:
        e = ydl.extract_info(url, download=False)
    w, h = e.get("width"), e.get("height")
    if not (w and h):
        fm = [f for f in e.get("formats") or [] if f.get("width") and f.get("height")]
        if fm:
            best = max(fm, key=lambda f: f["width"] * f["height"])
            w, h = best["width"], best["height"]
    desc = e.get("description") or e.get("title") or ""
    return {"item": tiktok_item(e), "license": "", "creative_commons": False, "width": w, "height": h,
            "vertical": bool(w and h and h > w), "duration": e.get("duration"),
            "author": e.get("uploader") or "", "author_url": e.get("uploader_url") or "", "title": (e.get("title") or "")[:300],
            "description": desc[:1000], "tags": _re.findall(r"#(\w+)", desc)[:25], "upload_date": e.get("upload_date"),
            "availability": e.get("availability"), "live": False, "thumbs": _tt_thumbs(e), "channel_id": e.get("channel_id"),
            "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S")}


def facebook_check(url: str, ydl_factory=None) -> dict:
    """Mở 1 video Facebook công khai bằng yt-dlp (không cookie): tiêu đề, mô tả, tác giả, thời lượng, độ phân giải, ảnh bìa."""
    with (ydl_factory or _ydl)({}) as ydl:
        e = ydl.extract_info(url, download=False)
    w, h = e.get("width"), e.get("height")
    if not (w and h):
        fm = [f for f in e.get("formats") or [] if f.get("width") and f.get("height")]
        if fm:
            best = max(fm, key=lambda f: f["width"] * f["height"])
            w, h = best["width"], best["height"]
    desc = e.get("description") or ""
    item = {"platform": "facebook", "source_id": str(e.get("id") or ""), "url": e.get("webpage_url") or url,
            "title": (e.get("title") or desc or "")[:300], "author": e.get("uploader") or "", "duration": e.get("duration"),
            "thumbnail": e.get("thumbnail"), "kind": "video"}
    return {"item": item, "license": "", "creative_commons": False, "width": w, "height": h,
            "vertical": bool(w and h and h > w), "duration": e.get("duration"), "author": e.get("uploader") or "",
            "author_url": e.get("uploader_url") or "", "title": (e.get("title") or "")[:300], "description": desc[:1000],
            "tags": _re.findall(r"#(\w+)", desc)[:25], "upload_date": e.get("upload_date"),
            "availability": e.get("availability"), "live": bool(e.get("is_live")),
            "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S")}


def check(platform: str, url: str, ydl_factory=None) -> dict:
    if platform == "facebook":
        return facebook_check(url, ydl_factory)
    if platform == "youtube":
        return youtube_check(url, ydl_factory)
    if platform == "tiktok":
        return tiktok_check(url, ydl_factory)
    raise RuntimeError(f"Nền tảng {SOURCES.get(platform, {}).get('label', platform)} chưa hỗ trợ: "
                       f"{SOURCES.get(platform, {}).get('note', '')}")
