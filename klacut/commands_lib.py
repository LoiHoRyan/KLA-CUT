"""Lệnh thư viện SFX / nhạc riêng của bạn (bộ sưu tập lớn trên máy)."""
from __future__ import annotations

from . import audiolib as AL
from .commands import A, B, I, N, S, Ctx, command


def _brief_item(it: dict, with_dur: bool) -> dict:
    d = {"id": "lib:" + it["id"], "name": it["name"], "category": it["cat"], "kind": it["kind"]}
    if it.get("sub"):
        d["sub"] = it["sub"]
    if it.get("moods"):
        d["moods"] = it["moods"]
    if it.get("risky"):
        d["warning"] = "dễ dính bản quyền khi đăng/quảng cáo"
    if with_dur:
        d["duration"] = AL.duration(it)
    return d


@command("audiolib_add", "Nối thư mục SFX / nhạc của bạn (vd. bộ 20GB SFX) vào KLACUT: lập chỉ mục để tìm & chèn, không chép file.",
         {"path": S("đường dẫn thư mục")}, ["path"], "action")
def audiolib_add(ctx: Ctx, path):
    return AL.add_library(path)


@command("audiolib_scan", "Quét lại thư viện SFX / nhạc (sau khi thêm/bớt file).", kind="action")
def audiolib_scan(ctx: Ctx):
    if not AL.libraries():
        raise RuntimeError("Chưa có thư viện nào. Dùng audiolib_add path=<thư mục>")
    return AL.scan()


@command("audiolib_categories", "Liệt kê các nhóm (thư mục) trong thư viện SFX / nhạc của bạn, số file, loại, cảnh báo bản quyền.",
         kind="query")
def audiolib_categories(ctx: Ctx):
    data = AL.load()
    risky = {it["cat"] for it in data["items"] if it.get("risky")}
    return {"libraries": data.get("roots", []), "total": len(data["items"]),
            "categories": [{"name": k, "count": v["count"], "kind": v["kind"], **({"warning": "bản quyền"} if k in risky else {})}
                           for k, v in sorted(data["categories"].items())]}


@command("sfx_search", "Tìm SFX / nhạc trong thư viện của bạn theo từ khóa (không dấu cũng được), nhóm, tâm trạng. "
         "Kết quả có id dạng lib:xxxx để dùng với sfx_add name=lib:xxxx hoặc music_add library=lib:xxxx.",
         {"query": S("từ khóa, vd. whoosh, ting, camera, mưa, xe máy, vỗ tay"), "kind": {"type": "string", "enum": ["sfx", "music"],
                                                                                            "description": "lọc loại"},
          "category": S("tên nhóm (thư mục)"), "mood": S("tâm trạng nhạc: lãng mạn, hồi hộp, sôi nổi, u ám, vinh quang, "
                                                         "tươi sáng, truyền cảm hứng, hài hước, chill..."),
          "limit": I("số kết quả, mặc định 15"), "safe_only": B("bỏ nhóm dễ dính bản quyền")}, [], "query")
def sfx_search(ctx: Ctx, query="", kind=None, category=None, mood=None, limit=15, safe_only=False):
    if not AL.load()["items"]:
        raise RuntimeError("Chưa nối thư viện. Dùng audiolib_add path=<thư mục SFX>")
    res = AL.search(query, kind, category, mood, int(limit), bool(safe_only))
    return {"results": [_brief_item(it, i < 15) for i, it in enumerate(res)]}
