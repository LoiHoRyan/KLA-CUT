"""TikToday API (dữ liệu TikTok / TikTok Shop Việt Nam) — tài liệu: https://developers.tiktoday.vn

Chính sách dữ liệu TikToday: mọi chỗ hiện dữ liệu phải ghi "Dữ liệu: TikToday"; không giao key cho người khác;
không cho xuất hàng loạt dữ liệu thô. Mỗi request tốn 1 lượt (kể cả kết quả rỗng); /check không tính.
Key lưu mã hóa DPAPI qua ai_hub.keys (provider "tiktoday"), không ghi vào dự án.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://openapi.tiktoday.vn"
CREDIT = "Dữ liệu: TikToday"
CATEGORIES = {
    "": "Tất cả danh mục", "603014": "Thể thao & ngoài trời", "601739": "Điện thoại & đồ điện tử",
    "601152": "Trang phục nữ & đồ lót", "824328": "Trang phục nam & đồ lót", "601352": "Giày",
    "605248": "Phụ kiện thời trang", "953224": "Trang sức & phụ kiện", "824584": "Hành lý & túi xách",
    "601450": "Chăm sóc sắc đẹp & cá nhân", "700645": "Sức khoẻ", "700437": "Đồ ăn & đồ uống",
    "600001": "Đồ gia dụng", "600024": "Đồ dùng nhà bếp", "600942": "Thiết bị gia dụng",
    "604453": "Đồ nội thất", "604579": "Công cụ & phần cứng", "604968": "Sửa chữa nhà cửa",
    "605196": "Ô tô & xe máy", "601755": "Máy tính & thiết bị văn phòng", "602118": "Đồ dùng cho thú cưng",
    "602284": "Trẻ sơ sinh & thai sản", "802184": "Thời trang trẻ em", "604206": "Đồ chơi",
    "801928": "Sách, tạp chí & âm thanh", "951432": "Bộ sưu tập",
}
SORTS = {"revenue": "Doanh thu", "sold_count": "Số đã bán", "popular": "Phổ biến", "commission_rate": "Hoa hồng"}


RETRIES = 2                          # lỗi 500/503 tạm thời của TikToday: thử lại tối đa 2 lần
_sleep = time.sleep


class TTError(RuntimeError):
    pass


def get_key() -> str | None:
    from .ai_hub import keys
    return keys.get("tiktoday")


def set_key(key: str) -> dict:
    from .ai_hub import keys
    return keys.set_key("tiktoday", key)


def key_status() -> dict:
    from .ai_hub import keys
    return keys.status("tiktoday")


def _call(method: str, path: str, *, params: dict | None = None, body: dict | None = None,
          key: str | None = None, opener=None, timeout: float = 25.0):
    key = key or get_key()
    if not key:
        raise TTError("Chưa có API key TikToday — tạo key miễn phí ở tiktoday.vn › Tài khoản › API rồi dán vào ô key.")
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "KLACUT",
        **({"Content-Type": "application/json"} if data is not None else {})})
    for attempt in range(RETRIES + 1):
        try:
            with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
                js = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            try:
                js = json.loads(e.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                js = {"code": f"HTTP_{e.code}", "message": e.reason}
            # 500/503 tạm thời (không tính lượt): tự thử lại, chờ Retry-After nếu có; endpoint tạm ngừng thì thôi
            if e.code in (500, 503) and js.get("code") != "ENDPOINT_DISABLED" and attempt < RETRIES:
                try:
                    wait = float(e.headers.get("Retry-After") or 0)
                except (TypeError, ValueError, AttributeError):
                    wait = 0.0
                _sleep(min(10.0, max(wait, 1.5 * (attempt + 1))))
                continue
            raise TTError(_explain(e.code, js)) from None
        except urllib.error.URLError as e:
            raise TTError(f"Không kết nối được TikToday: {e.reason}") from None
    if js.get("code") != "OK":
        raise TTError(_explain(200, js))
    return js.get("data")


def _explain(status: int, js: dict) -> str:
    code, msg = js.get("code", ""), js.get("message", "")
    hint = {"UNAUTHENTICATED": "API key sai hoặc đã thu hồi.", "QUOTA_EXCEEDED": "Hết lượt gọi của gói (Free: 50 lượt/ngày, 500/30 ngày).",
            "RATE_LIMITED": "Gọi quá nhanh — đợi vài giây rồi thử lại.", "NOT_FOUND": "Không có dữ liệu.",
            "UPSTREAM_ERROR": "Máy chủ TikToday tạm thời chưa lấy được dữ liệu (đã tự thử lại). Bấm lại sau ít phút; "
                              "lỗi này không trừ lượt.",
            "UNAVAILABLE": "TikToday đang quá tải. Thử lại sau ít phút; không trừ lượt.",
            "DEADLINE_EXCEEDED": "TikToday xử lý quá lâu. Thử lại sau ít phút; không trừ lượt.",
            "ENDPOINT_DISABLED": "TikToday đang tạm ngừng chức năng này. Thử lại sau vài phút.",
            "INTERNAL": "Lỗi máy chủ TikToday. Thử lại sau; không trừ lượt."}.get(code, "")
    rid = js.get("request_id")
    return f"TikToday {status} {code}: {hint or msg}" + (f" (mã hỗ trợ {rid})" if rid else "")


def check(key: str | None = None, opener=None) -> dict:
    return _call("GET", "/health/v1/check", key=key, opener=opener) or {}


# ------------------------------------------------------------------ video
def video_url(v: dict) -> str:
    handle = ((v.get("author") or {}).get("handle") or "").lstrip("@")
    return f"https://www.tiktok.com/@{handle}/video/{v.get('id')}" if handle else f"https://www.tiktok.com/video/{v.get('id')}"


def _video_row(v: dict) -> dict:
    st = v.get("stats") or {}
    plays = int(st.get("play_count") or 0)
    likes = int(st.get("like_count") or 0)
    return {"id": str(v.get("id")), "description": v.get("description") or "", "hashtags": v.get("hashtags") or [],
            "create_time": v.get("create_time"), "is_ad": bool(v.get("is_ad")),
            "author": (v.get("author") or {}).get("handle") or "", "nickname": (v.get("author") or {}).get("nickname") or "",
            "followers": int((v.get("author_stats") or {}).get("follower_count") or 0),
            "plays": plays, "likes": likes, "comments": int(st.get("comment_count") or 0),
            "shares": int(st.get("share_count") or 0), "saves": int(st.get("save_count") or 0),
            "engagement": round(100.0 * likes / plays, 2) if plays else 0.0, "url": video_url(v)}


def search_videos(query: str, limit: int = 50, opener=None) -> list[dict]:
    query = (query or "").strip()
    if not query:
        raise TTError("Nhập từ khoá tìm video")
    data = _call("POST", "/video/v1/videos/search", body={"query": query[:200], "limit": max(1, min(50, int(limit)))},
                 opener=opener) or []
    rows = [_video_row(v) for v in data]
    rows.sort(key=lambda r: r["plays"], reverse=True)
    return rows


def video_id(text: str) -> str | None:
    """Id video từ link tiktok.com/@x/video/<id> hoặc chuỗi số. Link rút gọn vt/vm không có id."""
    t = (text or "").strip()
    if t.isdigit() and len(t) <= 20:
        return t
    try:
        parts = urllib.parse.urlparse(t).path.split("/")
    except ValueError:
        return None
    if "video" in parts:
        i = parts.index("video")
        if i + 1 < len(parts) and parts[i + 1].isdigit():
            return parts[i + 1][:20]
    return None


def video_info(vid: str, opener=None) -> dict:
    return _video_row(_call("GET", f"/video/v1/videos/{urllib.parse.quote(str(vid))}", opener=opener) or {})


# ------------------------------------------------------------------ sản phẩm
def hot_products(keyword: str = "", category_id: str = "", sort: str = "revenue", pages: int = 2,
                 opener=None) -> list[dict]:
    """Sản phẩm kèm doanh thu ước tính (TikToday), 10 sản phẩm/lượt gọi."""
    out = []
    for pg in range(max(1, min(5, pages))):
        d = _call("GET", "/product/v1/products/insights",
                  params={"keyword": keyword.strip()[:200], "category_id": category_id, "sort": sort,
                          "offset": pg * 10, "limit": 10}, opener=opener) or {}
        items = d.get("items") or []
        for it in items:
            out.append({"id": str(it.get("product_id")), "title": it.get("title") or "", "price": it.get("price"),
                        "sold": it.get("sold_count"), "revenue": it.get("revenue"),
                        "commission": it.get("commission_rate"), "rating": it.get("rating"),
                        "reviews": it.get("review_count"), "shop": (it.get("shop") or {}).get("name") or ""})
        if len(items) < 10 or (pg + 1) * 10 >= int(d.get("total") or 0):
            break
    return out


# ------------------------------------------------------------------ theo dõi video đã đăng
def track_path(project_dir) -> Path:
    if project_dir:
        return Path(project_dir) / "tiktoday" / "theo_doi.json"
    from .util import home_dir
    return home_dir() / "tiktoday" / "theo_doi.json"


def load_tracked(project_dir) -> list[dict]:
    p = track_path(project_dir)
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("videos") or []
    except (OSError, ValueError):
        return []


def save_tracked(project_dir, videos: list[dict]) -> None:
    p = track_path(project_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps({"source": CREDIT, "videos": videos}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def add_tracked(project_dir, link: str, label: str = "") -> dict:
    vid = video_id(link)
    if not vid:
        raise TTError("Dán link đầy đủ dạng tiktok.com/@kenh/video/123… (link rút gọn vt.tiktok.com: mở trên trình "
                      "duyệt rồi copy link đầy đủ).")
    vids = load_tracked(project_dir)
    for v in vids:
        if v["id"] == vid:
            if label:
                v["label"] = label
                save_tracked(project_dir, vids)
            return v
    v = {"id": vid, "url": link.strip(), "label": label.strip(), "added": int(time.time()), "history": []}
    vids.append(v)
    save_tracked(project_dir, vids)
    return v


def remove_tracked(project_dir, vid: str) -> None:
    save_tracked(project_dir, [v for v in load_tracked(project_dir) if v["id"] != vid])


def refresh_tracked(project_dir, opener=None, on_progress=None) -> tuple[list[dict], list[str]]:
    """Gọi 1 lượt/video, thêm 1 mốc số liệu vào lịch sử. Trả (danh sách, lỗi)."""
    vids, errs = load_tracked(project_dir), []
    for i, v in enumerate(vids):
        if on_progress:
            on_progress(f"Cập nhật {i + 1}/{len(vids)}: {v.get('label') or v['id']}")
        try:
            r = video_info(v["id"], opener=opener)
        except TTError as e:
            errs.append(f"{v.get('label') or v['id']}: {e}")
            continue
        v.setdefault("author", r["author"])
        v["description"] = r["description"]
        v["history"] = (v.get("history") or [])[-199:] + [{
            "t": int(time.time()), **{k: r[k] for k in ("plays", "likes", "comments", "shares", "saves")}}]
    save_tracked(project_dir, vids)
    return vids, errs


def delta(v: dict, field: str = "plays") -> tuple[int, int]:
    """(số hiện tại, tăng so với mốc trước)."""
    h = v.get("history") or []
    if not h:
        return 0, 0
    cur = int(h[-1].get(field) or 0)
    return cur, cur - int(h[-2].get(field) or 0) if len(h) > 1 else 0


# ------------------------------------------------------------------ mẫu tham khảo cho kịch bản Nhân bản
def as_reference(rows: list[dict]) -> list[dict]:
    return [{"description": r.get("description", "")[:400], "hashtags": (r.get("hashtags") or [])[:8],
             "author": r.get("author", ""), "plays": r.get("plays", 0), "likes": r.get("likes", 0),
             "url": r.get("url", "")} for r in rows]


def fmt_num(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    for div, suf in ((1e9, " tỷ"), (1e6, " tr"), (1e3, "k")):
        if abs(n) >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + suf
    return f"{n:.0f}"
