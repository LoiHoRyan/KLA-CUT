"""Lệnh AI MEDIA HUNTER (Phase A). Thư viện tư liệu nằm NGOÀI dự án (Documents\\KLACUT_MEDIA); chỉ lệnh
hunter_add_to_project sửa dự án (nhập media, hoàn tác được)."""
from __future__ import annotations

from pathlib import Path

from .commands import A, B, N, S, Ctx, command
from .hunter import library as L


def _p(code: str) -> L.Product:
    return L.Product.open(code)


def _short_err(e: Exception) -> str:
    """Lỗi nguồn ngắn gọn, dễ hiểu (mất mạng / video bị xóa / riêng tư) — giữ nguyên văn bản gốc phía sau."""
    m = str(e)
    low = m.lower()
    why = ("TikTok chặn bài này với IP của bạn hoặc bài không tồn tại" if "ip address is blocked" in low
           else "TikTok đổi cấu trúc trang, yt-dlp chưa đọc được video này (thử lại sau / cập nhật yt-dlp)"
           if "universal data" in low or "rehydration" in low
           else "mất mạng / không kết nối được" if any(k in low for k in ("getaddrinfo", "timed out", "connection", "network",
                                                                       "unreachable", "urlopen error"))
           else "video không còn / bị xóa / riêng tư" if any(k in low for k in ("not available", "unavailable", "removed",
                                                                                 "private", "404", "not found"))
           else "")
    return ((why + ": ") if why else "") + m[:280]


def _items(d: dict, flt: dict | None = None) -> list[dict]:
    flt = flt or {}
    out = []
    for it in d["items"].values():
        ck = it.get("check") or {}
        st = (it.get("rights") or {}).get("status", "chua_ro")
        if flt.get("rights_ok") and st not in L.DOWNLOADABLE:
            continue
        if st == "khong_dung" and not flt.get("show_rejected"):
            continue
        if flt.get("hd") and ck.get("height") and min(ck.get("height") or 0, ck.get("width") or 0) < 720:
            continue
        cls = (it.get("match") or {}).get("cls")
        if flt.get("only_correct") and cls != "dung":
            continue
        if flt.get("hide_unrelated") and cls == "khong":
            continue
        if it.get("duplicate_of_visual") and not flt.get("show_dups"):
            continue
        if flt.get("platforms") and it.get("platform") not in flt["platforms"]:
            continue
        if flt.get("kind") and (it.get("kind") or "video") != flt["kind"]:
            continue
        out.append(it)
    vert = bool(flt.get("vertical"))
    rank = {"dung": 0, "tuong_tu": 1, None: 2, "khong": 3}

    def brand(i):                     # cùng nhóm: đúng thương hiệu trước, nhắc hãng khác sau (Phase C)
        m = i.get("match") or {}
        return 0 if m.get("own") and not m.get("competitor") else (2 if m.get("competitor") and not m.get("own") else 1)
    # Phase B: ưu tiên ĐÚNG SẢN PHẨM rồi độ giống hình; quyền sử dụng KHÔNG dùng để xếp hạng (lọc riêng bằng rights_ok)
    out.sort(key=lambda i: (rank.get((i.get("match") or {}).get("cls"), 2), brand(i),
                            0 if (i.get("match") or {}).get("line") else 1,      # C2: nhắc đúng dòng sản phẩm -> lên trước
                            -(i.get("similarity") or 0),
                            -(1 if vert and ((i.get("check") or {}).get("vertical") or i.get("shorts")) else 0),
                            i.get("found_at") or ""))
    return out


@command("hunter_sources", "AI MEDIA HUNTER: danh sách nguồn tìm kiếm và trạng thái hỗ trợ (nguồn chưa hỗ trợ ghi rõ lý do).",
         {}, [], "query")
def hunter_sources(ctx: Ctx):
    from .hunter.sources import SOURCES
    return SOURCES


@command("hunter_product", "AI MEDIA HUNTER: sản phẩm trong thư viện tư liệu. action=new (code, name, topic "
         "auto|thoi_trang|gia_dung|the_thao, images=[ảnh]) | add_images | list | show (code, filter {rights_ok, hd, vertical}).",
         {"action": {"type": "string", "enum": ["new", "add_images", "list", "show"]}, "code": S("mã sản phẩm"),
          "name": S("tên"), "topic": S("chủ đề"), "images": A("đường dẫn ảnh"), "filter": {"type": "object"}},
         ["action"], "action")
def hunter_product(ctx: Ctx, action, code="", name="", topic="auto", images=None, filter=None):
    if action == "list":
        return {"root": str(L.root()), "products": L.Product.list_all()}
    if action == "new":
        if not (code or name):
            raise ValueError("Cần mã hoặc tên sản phẩm")
        p = L.Product.create(code, name, topic, images or [])
    else:
        p = _p(code)
        for img in images or []:
            p.add_reference(img)
    d = p.load()
    return {"dir": str(p.dir), "code": d["code"], "name": d.get("name"), "topic": d.get("topic"),
            "references": p.reference_paths(), "analysis": d.get("analysis"), "searches": d["searches"][-10:],
            "items": _items(d, filter)}


@command("hunter_analyze", "AI MEDIA HUNTER bước 1: Gemini nhận diện sản phẩm từ ảnh (loại, màu, kiểu dáng, logo, chữ, "
         "đặc điểm) + từ khóa vi/en/zh. Cùng bộ ảnh thì dùng lại kết quả (force=true để phân tích lại).",
         {"code": S("mã sản phẩm"), "force": B("phân tích lại")}, ["code"], "action")
def hunter_analyze(ctx: Ctx, code, force=False):
    from .hunter import analyze as AN
    p = _p(code)
    a = AN.analyze(p, force=force)
    d = p.load()
    return {"analysis": a, "queries": AN.queries(a, d.get("name") or "", d.get("code") or "")}


@command("hunter_search", "AI MEDIA HUNTER bước 2: tìm tư liệu theo từ khóa AI (hoặc queries tự nhập) trên các nguồn "
         "được hỗ trợ (Phase A: youtube). Kết quả gộp vào thư viện, loại trùng, mặc định 'chưa rõ quyền'.",
         {"code": S("mã"), "sources": A("nguồn"), "queries": A("cụm tìm"), "per_query": N("số kết quả mỗi cụm (≤30)"),
          "filter": {"type": "object"}, "cc_only": B("chỉ tìm video Creative Commons (bộ lọc của YouTube)")},
         ["code"], "action")
def hunter_search(ctx: Ctx, code, sources=None, queries=None, per_query=10, filter=None, cc_only=False):
    from .hunter import analyze as AN
    from .hunter import sources as SR
    p = _p(code)
    d = p.load()
    sources = sources or ["youtube"]
    bad = [s for s in sources if not SR.SOURCES.get(s, {}).get("supported")]
    no_kw = [s for s in sources if s not in bad and not SR.SOURCES[s].get("keyword")]   # vd. TikTok: chỉ kênh / link
    if not queries:
        if not d.get("analysis"):
            raise RuntimeError("Chưa nhận diện sản phẩm — chạy hunter_analyze hoặc tự nhập cụm tìm")
        queries = AN.queries(d["analysis"], d.get("name") or "", d.get("code") or "")
    n = max(1, min(30, int(per_query or 10)))
    log, errors = [], []
    for src in sources:
        if src in bad or src in no_kw:
            continue
        for q in queries:
            try:
                res = SR.youtube_search(q, n, cc_only=bool(cc_only))
                r = p.add_results(res, q, src + (":cc" if cc_only else ""))
                log.append({"source": src, "query": q, "found": r["found"], "new": len(r["new"])})
            except Exception as e:                        # 1 cụm lỗi không làm hỏng cả lượt tìm — ghi rõ
                errors.append({"source": src, "query": q, "error": str(e)[:300]})
    d = p.load()
    return {"queries": queries, "log": log, "errors": errors,
            "unsupported": {s: SR.SOURCES.get(s, {}).get("note", "không rõ nguồn") for s in bad + no_kw},
            "items": _items(d, filter), "total": len(d["items"])}


@command("hunter_check", "AI MEDIA HUNTER: mở từng kết quả (không tải) để lấy GIẤY PHÉP theo nguồn, độ phân giải, video dọc, "
         "tác giả. Video ghi Creative Commons -> quyền 'cc_by' (phải ghi công tác giả). keys rỗng = các kết quả chưa kiểm "
         "(tối đa limit).", {"code": S("mã"), "keys": A("khóa kết quả"), "limit": N("tối đa")}, ["code"], "action")
def hunter_check(ctx: Ctx, code, keys=None, limit=12):
    from .hunter import sources as SR
    p = _p(code)
    d = p.load()
    keys = keys or [k for k, it in d["items"].items() if not it.get("check")][:int(limit or 12)]
    done, errors = [], []
    for k in keys:
        it = p.load()["items"][k]
        try:
            ck = SR.check(it["platform"], it["url"])
        except Exception as e:
            errors.append({"key": k, "error": _short_err(e)})
            p.set_item(k, check={"error": _short_err(e)})
            continue
        fresh = ck.pop("item", None) or {}
        upd = {"check": ck, "width": ck["width"], "height": ck["height"], "vertical": ck["vertical"],
               "license": ck["license"]}
        for f in ("title", "thumbnail", "duration"):              # TikTok: ảnh bìa có hạn dùng -> lấy link mới
            if fresh.get(f) and (f != "title" or not it.get("title")):
                upd[f] = fresh[f]
        if ck["author"]:
            upd.update(author=ck["author"], author_url=ck["author_url"])
        p.set_item(k, **upd)
        st = (it.get("rights") or {}).get("status", "chua_ro")
        if ck["creative_commons"] and st == "chua_ro":
            p.set_rights(k, "cc_by", f"Nguồn ghi giấy phép: {ck['license']}", by="nguồn")
        done.append(k)
    d = p.load()
    return {"checked": done, "errors": errors, "items": [d["items"][k] for k in done]}


@command("hunter_rights", "AI MEDIA HUNTER: đặt quyền sử dụng 1 kết quả: cua_toi (nội dung của tôi) | da_xin_phep (note bắt "
         "buộc: ai cho phép, phạm vi) | khong_dung | chua_ro. cc_by chỉ do hunter_check gán theo nguồn.",
         {"code": S("mã"), "key": S("khóa kết quả"), "status": S("trạng thái"), "note": S("ghi chú")},
         ["code", "key", "status"], "action")
def hunter_rights(ctx: Ctx, code, key, status, note=""):
    return _p(code).set_rights(key, status, note)


@command("hunter_download", "AI MEDIA HUNTER: tải các kết quả ĐỦ QUYỀN về thư viện (videos/), bỏ qua file đã có / trùng nội "
         "dung. Kết quả chưa rõ quyền bị từ chối.", {"code": S("mã"), "keys": A("khóa kết quả")}, ["code", "keys"], "action")
def hunter_download(ctx: Ctx, code, keys):
    from .hunter import download as DL
    p = _p(code)
    done, refused, errors = [], [], []
    for k in keys:
        try:
            r = DL.download(p, k)
            done.append({"key": k, "file": r.get("file"), "skipped": r.get("skipped")})
        except PermissionError as e:
            refused.append({"key": k, "reason": str(e)})
        except Exception as e:
            errors.append({"key": k, "error": str(e)[:300]})
    return {"done": done, "refused": refused, "errors": errors}


@command("hunter_add_to_project", "AI MEDIA HUNTER: nhập tư liệu ĐÃ TẢI và ĐỦ QUYỀN vào thư viện media của dự án đang mở "
         "(không đặt lên timeline). Hoàn tác được.", {"code": S("mã"), "keys": A("khóa kết quả")}, ["code", "keys"])
def hunter_add_to_project(ctx: Ctx, code, keys):
    from .commands_vlog import _import_path
    p = _p(code)
    d = p.load()
    added, refused = [], []
    for k in keys:
        it = d["items"].get(k)
        st = ((it or {}).get("rights") or {}).get("status")
        f = p.dir / "videos" / it["file"] if it and it.get("file") else None
        if not it or st not in L.DOWNLOADABLE or not f or not f.exists():
            refused.append({"key": k, "reason": "chưa tải hoặc chưa đủ quyền"})
            continue
        mid = _import_path(ctx, f)
        m = ctx.p["media"][mid]
        m["hunter"] = {"product": d["code"], "key": k, "url": it["url"], "author": it.get("author"),
                       "rights": st, "attribution": it.get("attribution")}
        added.append({"key": k, "media": mid})
    ctx.label = f"Thêm {len(added)} tư liệu ({d['code']}) vào dự án"
    return {"added": added, "refused": refused}


@command("hunter_match", "AI MEDIA HUNTER Phase B: so khớp ảnh mẫu với ảnh xem trước + khung hình đại diện (CLIP trên máy, "
         "GPU, tự chuyển CPU) + thương hiệu/chữ + màu -> Đúng sản phẩm / Tương tự / Không liên quan, lọc trùng hình. "
         "Điểm % là độ giống hình ảnh, KHÔNG phải xác suất đúng sản phẩm. Kết quả lưu cache (force=true chấm lại).",
         {"code": S("mã"), "keys": A("khóa kết quả (rỗng = tất cả)"), "force": B("chấm lại")}, ["code"], "action")
def hunter_match(ctx: Ctx, code, keys=None, force=False):
    from .hunter import match as M
    return M.match(_p(code), keys or None, force=bool(force))


@command("hunter_similar", "AI MEDIA HUNTER Phase B: TÌM LẠI kết quả tương tự từ các kết quả đã chọn (mặc định: các mục "
         "'Đúng sản phẩm') — lấy tiêu đề làm cụm tìm, tìm YouTube rồi so khớp mục mới.",
         {"code": S("mã"), "keys": A("khóa kết quả mẫu"), "per_query": N("số kết quả mỗi cụm"),
          "cc_only": B("chỉ Creative Commons")}, ["code"], "action")
def hunter_similar(ctx: Ctx, code, keys=None, per_query=8, cc_only=False):
    import re as _re
    from .hunter import match as M
    p = _p(code)
    d = p.load()
    keys = keys or [k for k, it in d["items"].items() if (it.get("match") or {}).get("cls") == "dung"][:4]
    if not keys:
        raise RuntimeError("Chưa có kết quả 'Đúng sản phẩm' để làm mẫu — chạy so khớp hoặc chọn kết quả")
    tt = [d["items"][k] for k in keys if d["items"][k]["platform"] == "tiktok"]
    if tt and len(tt) == len(keys):                 # TikTok không tìm theo từ khóa -> lấy thêm video cùng kênh
        before = set(d["items"])
        r = hunter_channel(ctx, code, list(dict.fromkeys(i["author"] for i in tt if i.get("author")))[:4], "tiktok", 30)
        new = [k for k in p.load()["items"] if k not in before]
        m = M.match(p, new) if new else {"counts": M._counts(p.load()), "stats": {}}
        return {"queries": [f"@{i['author']}" for i in tt], "new": new, "search_errors": r["errors"], "match": m}
    keys = [k for k in keys if d["items"][k]["platform"] == "youtube"]
    qs = []
    for k in keys[:4]:
        t = _re.sub(r"[#@|\[\]()【】]+", " ", d["items"][k].get("title") or "")
        t = " ".join(t.split()[:8])
        if t and t.lower() not in {q.lower() for q in qs}:
            qs.append(t)
    before = set(d["items"])
    r = hunter_search(ctx, code, ["youtube"], qs, per_query, None, cc_only)
    new = [k for k in p.load()["items"] if k not in before]
    m = M.match(p, new) if new else {"counts": M._counts(p.load()), "stats": {}}
    return {"queries": qs, "new": new, "search_errors": r["errors"], "match": m}



@command("hunter_channel", "AI MEDIA HUNTER Phase C: lấy video mới nhất theo KÊNH (TikTok @kênh; không đăng nhập), mở từng "
         "video lấy thông tin (tác giả, mô tả, thời lượng, độ phân giải, ảnh bìa), gộp vào thư viện (loại trùng), quyền "
         "'chưa rõ'. TikTok KHÔNG tìm theo từ khóa được — đây là cách thay thế.",
         {"code": S("mã"), "channels": A("@kênh hoặc link kênh"), "platform": S("tiktok"), "per_channel": N("số video mỗi kênh (≤60)")},
         ["code", "channels"], "action")
def hunter_channel(ctx: Ctx, code, channels, platform="tiktok", per_channel=20, on_progress=None, cancel=None):
    from .hunter import sources as SR
    if platform != "tiktok":
        raise ValueError("Phase C hiện chỉ hỗ trợ kênh TikTok")
    p = _p(code)
    n = max(1, min(60, int(per_channel or 20)))
    log, errors = [], []
    items = p.load()["items"]
    for ch in channels:
        try:
            h = SR._handle(ch)
            cid = next(((it.get("check") or {}).get("channel_id") for it in items.values() if it["platform"] == "tiktok"
                        and (it.get("author") or "").lower() == h.lower() and (it.get("check") or {}).get("channel_id")), None)
            res = SR.tiktok_channel(ch, n, channel_id=cid)
            r = p.add_results(res, f"@{SR._handle(ch)}", "tiktok:kenh")
            log.append({"channel": ch, "found": r["found"], "new": len(r["new"])})
        except Exception as e:
            errors.append({"channel": ch, "error": _short_err(e)})
    keys = [k for k, it in p.load()["items"].items() if it["platform"] == "tiktok" and not (it.get("check") or {}).get("checked_at")]
    ck = _check_keys(p, keys, on_progress, cancel)
    d = p.load()
    return {"log": log, "errors": errors + ck["errors"], "checked": ck["checked"], "total": len(d["items"])}


@command("hunter_links", "AI MEDIA HUNTER Phase C: DÁN LINK video (YouTube, TikTok). Mở từng link (không tải) lấy thông tin, "
         "gộp vào thư viện, loại trùng. Link nền tảng chưa hỗ trợ được báo rõ, không thêm.",
         {"code": S("mã"), "urls": A("link video")}, ["code", "urls"], "action")
def hunter_links(ctx: Ctx, code, urls, on_progress=None, cancel=None):
    from .hunter import sources as SR
    p = _p(code)
    added, errors, unsupported = [], [], []
    urls = [u.strip() for u in urls if u and u.strip()]
    for i, u in enumerate(dict.fromkeys(urls)):
        if cancel is not None and cancel.is_set():
            break
        if on_progress:
            on_progress(i / max(1, len(urls)), f"Mở link {i + 1}/{len(urls)}")
        plat = SR.platform_of(u)
        if not plat or not SR.SOURCES.get(plat, {}).get("supported"):
            unsupported.append({"url": u, "platform": plat, "note": SR.SOURCES.get(plat, {}).get("note", "không nhận ra link")})
            continue
        try:
            ck = SR.check(plat, u)
        except Exception as e:
            errors.append({"url": u, "error": _short_err(e)})
            continue
        if plat == "youtube":
            vid = SR.YT_LINK.match(u).group(1)
            item = {"platform": "youtube", "source_id": vid, "url": f"https://www.youtube.com/watch?v={vid}",
                    "title": ck["title"], "author": ck["author"], "author_url": ck["author_url"], "duration": ck["duration"],
                    "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "shorts": "/shorts/" in u, "kind": "video"}
        else:
            item = ck.pop("item")
        r = p.add_results([item], "link", f"{plat}:link")
        key = f"{plat}:{item['source_id']}"
        _apply_check(p, key, ck)
        added.append({"key": key, "new": bool(r["new"])})
    return {"added": added, "errors": errors, "unsupported": unsupported, "total": len(p.load()["items"])}


def _apply_check(p: L.Product, k: str, ck: dict) -> None:
    ck = {kk: v for kk, v in ck.items() if kk != "item"}
    upd = {"check": ck, "width": ck["width"], "height": ck["height"], "vertical": ck["vertical"], "license": ck["license"]}
    if ck.get("author"):
        upd.update(author=ck["author"], author_url=ck["author_url"])
    it = p.set_item(k, **upd)
    if ck.get("creative_commons") and (it.get("rights") or {}).get("status", "chua_ro") == "chua_ro":
        p.set_rights(k, "cc_by", f"Nguồn ghi giấy phép: {ck['license']}", by="nguồn")


def _check_keys(p: L.Product, keys: list[str], on_progress=None, cancel=None) -> dict:
    from .hunter import sources as SR
    done, errors = [], []
    for i, k in enumerate(keys):
        if cancel is not None and cancel.is_set():
            break
        if on_progress:
            on_progress(i / max(1, len(keys)), f"Mở video {i + 1}/{len(keys)}")
        it = p.load()["items"][k]
        try:
            ck = SR.check(it["platform"], it["url"])
        except Exception as e:
            errors.append({"key": k, "error": _short_err(e)})
            p.set_item(k, check={"error": _short_err(e)})
            continue
        fresh = ck.pop("item", None) or {}
        for f in ("thumbnail", "duration", "url", "title"):     # tiêu đề thật thay chữ đọc từ trang tìm kiếm
            if fresh.get(f):
                p.set_item(k, **{f: fresh[f]})
        _apply_check(p, k, ck)
        done.append(k)
    return {"checked": done, "errors": errors}


def _browser_item(pl: str, x: dict, rank: int) -> dict:
    it = {"platform": pl, "source_id": x["source_id"], "url": x["url"], "title": x.get("text") or "",
          "kind": x.get("kind") or "video", "search_rank": rank}
    if pl == "tiktok":
        it.update(author=x["author"], author_url=f"https://www.tiktok.com/@{x['author']}", shorts=True)
    else:                                       # Instagram / Facebook: ảnh bìa đọc từ trang (link có hạn -> tải ngay khi so khớp)
        it.update(thumbnail=x.get("thumb") or None, author=x.get("author") or "", shorts=x.get("kind") == "video")
    return it


@command("hunter_deep", "AI MEDIA HUNTER Phase C2: XEM THÊM KHUNG HÌNH cho video dễ nhầm (YouTube: khung hình storyboard rải "
         "đều cả video, không tải video) rồi phân loại lại theo cùng quy tắc. keys rỗng = tự chọn ≤10 video dễ nhầm.",
         {"code": S("mã"), "keys": A("khóa kết quả")}, ["code"], "action")
def hunter_deep(ctx: Ctx, code, keys=None, on_progress=None, cancel=None):
    from .hunter import match as M
    return M.deep_check(_p(code), keys or None, on_progress=on_progress, cancel=cancel)


@command("hunter_auto", "AI MEDIA HUNTER Phase C2: AI TÌM TẤT CẢ NGUỒN từ ảnh sản phẩm — nhận diện (Gemini, dùng lại nếu có) "
         "-> YouTube (từ khóa) -> TikTok (trình duyệt Edge, trang tìm kiếm công khai, dừng khi gặp CAPTCHA) -> mở từng video "
         "-> so khớp CLIP -> xem thêm khung hình video dễ nhầm. Báo trạng thái từng nguồn (ok / captcha / cần đăng nhập / "
         "chưa hỗ trợ).",
         {"code": S("mã"), "sources": A("nguồn (mặc định: youtube, tiktok)"), "per_query": N("kết quả mỗi cụm"),
          "max_queries": N("số cụm tìm mỗi nguồn (≤6)"), "deep": B("xem thêm khung hình video dễ nhầm (mặc định có)")},
         ["code"], "action")
def hunter_auto(ctx: Ctx, code, sources=None, per_query=10, max_queries=4, deep=True, on_progress=None, cancel=None,
                browser_factory=None):
    from .hunter import analyze as AN
    from .hunter import browser as BR
    from .hunter import clip as C
    from .hunter import match as M
    from .hunter import sources as SR
    say = on_progress or (lambda f, m: None)
    p = _p(code)
    sources = sources or ["youtube", "tiktok", "instagram", "facebook"]
    nq = max(1, min(6, int(max_queries or 4)))
    say(0.02, "AI nhận diện sản phẩm")
    a = AN.analyze(p)
    d = p.load()
    report = {}
    before = set(d["items"])
    if "youtube" in sources:
        qs = AN.queries(a, d.get("name") or "", d.get("code") or "")[:nq]
        say(0.1, "Tìm YouTube")
        r = hunter_search(ctx, code, ["youtube"], qs, per_query)
        report["youtube"] = {"status": "ok" if not r["errors"] or r["log"] else "loi", "queries": qs,
                             "found": sum(x["found"] for x in r["log"]), "new": sum(x["new"] for x in r["log"]),
                             "errors": r["errors"]}
    plats = [x for x in ("tiktok", "instagram", "facebook") if x in sources and SR.SOURCES.get(x, {}).get("supported")]
    if plats and not (cancel is not None and cancel.is_set()):
        qs = AN.brand_queries(a, d.get("name") or "", d.get("code") or "", nq)
        for pl in plats:
            report[pl] = {"status": "ok", "queries": qs, "found": 0, "new": 0, "per_query": [], "errors": []}
        ok, why = BR.available()
        if not ok:
            for pl in plats:
                report[pl].update(status="thieu_playwright", note=why)
        else:
            try:
                with (browser_factory or BR.Browser)() as b:     # 1 cửa sổ cho mọi nguồn trình duyệt
                    for pi, pl in enumerate(plats):
                        rep = report[pl]
                        pqs = qs if pl != "instagram" else list(dict.fromkeys(
                            qs[:2] + list((a.get("tu_khoa") or {}).get("en", []))[:1]))   # IG: tiếng Anh nhiều kết quả hơn
                        rep["queries"] = pqs
                        fn = {"tiktok": b.tiktok_search, "instagram": getattr(b, "instagram_search", None),
                              "facebook": getattr(b, "facebook_search", None)}[pl]
                        if fn is None:
                            rep.update(status="chua_ho_tro", note="trình duyệt không có chức năng tìm nguồn này")
                            continue
                        for i, q in enumerate(pqs):
                            if cancel is not None and cancel.is_set():
                                break
                            say(0.2 + 0.3 * (pi + i / len(pqs)) / len(plats), f"Tìm {SR.SOURCES[pl]['label']}: {q}")
                            try:
                                res = fn(q, int(per_query or 10))
                            except BR.Blocked as e:
                                rep["per_query"].append({"query": q, "status": e.kind, "note": str(e)})
                                if e.kind in ("captcha", "can_dang_nhap", "khong_doc_duoc"):   # dừng nguồn này, không cố
                                    rep["status"] = e.kind
                                    break
                                continue
                            items = [_browser_item(pl, x, j) for j, x in enumerate(res)]
                            rr = p.add_results(items, q, f"{pl}:tim")
                            rep["per_query"].append({"query": q, "status": "ok", "found": rr["found"], "new": len(rr["new"])})
                            rep["found"] += rr["found"]
                            rep["new"] += len(rr["new"])
            except Exception as e:                                   # Edge không mở được... -> báo, không làm hỏng lượt
                for pl in plats:
                    if report[pl]["status"] == "ok" and not report[pl]["per_query"]:
                        report[pl].update(status="loi", note=_short_err(e))
            for pl in plats:
                rep = report[pl]
                if rep["status"] == "ok" and rep["per_query"] and not any(x["status"] == "ok" for x in rep["per_query"]):
                    rep["status"] = rep["per_query"][0]["status"]
        for pl in ("tiktok", "facebook"):                          # mở từng video lấy thông tin thật (yt-dlp, không cookie)
            if pl not in plats:
                continue
            new_k = [k for k, it in p.load()["items"].items() if it["platform"] == pl and k not in before]
            ck = _check_keys(p, new_k, lambda f, m: say(0.5 + 0.1 * f, m), cancel)
            report[pl]["checked"] = len(ck["checked"])
            report[pl]["errors"] += ck["errors"]
    for s in sources:
        if s not in report:
            report[s] = {"status": "chua_ho_tro", "note": SR.SOURCES.get(s, {}).get("note", "")}
    for s, v in SR.SOURCES.items():
        if s not in report and not v.get("supported"):
            report[s] = {"status": "chua_ho_tro", "note": v["note"]}
    out = {"report": report, "total": len(p.load()["items"])}
    if C.installed() and not (cancel is not None and cancel.is_set()):
        say(0.62, "So khớp CLIP")
        out["match"] = M.match(p, on_progress=lambda f, m: say(0.62 + 0.2 * f, m), cancel=cancel)
        if deep:
            out["deep"] = M.deep_check(p, on_progress=lambda f, m: say(0.82 + 0.17 * f, m), cancel=cancel)
    out["counts"] = M._counts(p.load())
    say(1.0, "Xong")
    return out
