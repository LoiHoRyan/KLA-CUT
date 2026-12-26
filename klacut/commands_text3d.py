"""Lệnh CHỮ 3D PREMIUM (kind text3d trên track TEXT). Mỗi lệnh = 1 bước Hoàn tác."""
from __future__ import annotations

from . import project as P
from . import text3d_clip as TC
from .commands import A, B, N, O, S, Ctx, _brief, command


def _text_track(ctx: Ctx, track: str | None = None) -> dict:
    from .commands import _text_track as tt
    return tt(ctx, track)


def _get(ctx: Ctx, clip: str) -> dict:
    _, c = P.find_clip(ctx.p, clip)
    if not TC.is_t3d(c):
        raise RuntimeError(f"{clip} không phải chữ 3D")
    return c


_TF = {"x": N("tâm ngang 0-1"), "y": N("tâm dọc 0-1"), "h": N("cỡ chữ = tỷ lệ chiều cao khung (0.09 = 9%)"),
       "sx": N("scale ngang"), "sy": N("scale dọc"), "rot": N("góc xoay (độ)"), "opacity": N("độ trong suốt 0-1")}


@command("text3d_add", "Thêm CHỮ 3D PREMIUM (30 mẫu: vàng, chrome, pha lê, neon...) lên track TEXT. Vẽ động từ nội "
         "dung (200K, 299.000Đ, GIẢM GIÁ 50%...), chỉnh được mọi thông số.",
         {"text": S("nội dung"), "preset": S("mã mẫu t01..t30 hoặc tên mẫu của tôi"), "start": N("giây bắt đầu"),
          "duration": N("thời lượng"), "params": O("ghi đè thông số chất liệu"), "track": S("track TEXT"), **_TF},
         ["text", "start"])
def text3d_add(ctx: Ctx, text, start, preset="t01", duration=3.0, params=None, track=None, **tf):
    from . import text3d_presets as PR
    tr = _text_track(ctx, track)
    if tr.get("locked"):
        raise RuntimeError(f"Track {tr['id']} đang khóa — mở khóa trước")
    mine = TC.load_my_presets()
    if preset in mine:
        from .text3d import DEFAULTS, merge
        prm = merge(DEFAULTS, mine[preset])
    else:
        prm = PR.resolve(preset)
    prm.update(params or {})
    prm["text"] = str(text)
    c = TC.new_clip(P.next_id(ctx.p, "t"), prm, start, duration, **tf)
    tr["clips"].append(c)
    P.sort_track(tr)
    ctx.label = f"Thêm chữ 3D '{c['text'][:20]}'"
    return {**_brief(c), "track": tr["id"], "preset": prm.get("preset")}


@command("text3d_set", "Sửa chữ 3D: nội dung, thời gian, vị trí / scale / xoay / trong suốt, hoặc bất kỳ thông số chất "
         "liệu nào (params). Ảnh tự vẽ lại từ thông số gốc.",
         {"clip": S("mã chữ 3D"), "text": S("nội dung"), "start": N("giây"), "duration": N("giây"), "anim": S("hiệu ứng"),
          "params": O("thông số chất liệu cần đổi"), "fx": A("hiệu ứng chuyển động bật: spin3d, sweep, neon_on, sparkle"),
          "at": N("giây tính từ đầu clip: thuộc tính ĐANG CÓ keyframe -> ghi keyframe tại đây thay vì giá trị gốc"),
          **_TF}, ["clip"])
def text3d_set(ctx: Ctx, clip, text=None, start=None, duration=None, anim=None, params=None, fx=None, at=None, **tf):
    from . import text3d_anim as TA
    c = _get(ctx, clip)
    if at is not None and c.get("kf"):                 # thuộc tính có keyframe: chỉnh = đặt keyframe tại đầu phát
        for prop in [p for p in list(tf) if tf.get(p) is not None and (c["kf"].get(p))]:
            TA.set_key(c, prop, float(at), float(tf.pop(prop)))
        if params:
            for prop, path in (("depth", "depth"), ("light_angle", "light_angle")):
                if params.get(path) is not None and c["kf"].get(prop):
                    TA.set_key(c, prop, float(at), float(params.pop(path)))
            g = params.get("glow")
            if isinstance(g, dict) and g.get("amount") is not None and c["kf"].get("glow"):
                TA.set_key(c, "glow", float(at), float(g.pop("amount")))
                if not g:
                    params.pop("glow")
    if fx is not None:
        bad = [f for f in fx if f not in TA.FX]
        if bad:
            raise RuntimeError(f"Hiệu ứng không hợp lệ: {bad}")
        if fx:
            c["fx"] = list(dict.fromkeys(fx))
        else:
            c.pop("fx", None)
    if text is not None:
        if not str(text).strip():
            raise RuntimeError("Chữ 3D không được để trống")
        c["t3d"]["text"] = str(text)
        c["text"] = str(text).strip()
        c["name"] = f"3D {c['text'][:24]}"
    if params:
        from .text3d import merge
        c["t3d"] = merge(c["t3d"], {k: v for k, v in params.items() if k != "text"})
    if start is not None:
        c["start"] = max(0.0, float(start))
    if duration is not None:
        c["duration"] = max(0.1, float(duration))
    if anim is not None:
        if anim not in TC.ANIMS:
            raise RuntimeError(f"Hiệu ứng không hợp lệ: {anim}")
        c["anim"] = anim
    t = c.setdefault("tf", {})
    for k, v in tf.items():
        if k in TC.TF_DEFAULT and v is not None:
            t[k] = float(v)
    if "h" in t:
        t["h"] = max(0.005, min(2.0, float(t["h"])))
    for k in ("sx", "sy"):
        if k in t:
            t[k] = max(0.05, min(20.0, float(t[k])))
    if "opacity" in t:
        t["opacity"] = max(0.0, min(1.0, float(t["opacity"])))
    ctx.label = f"Sửa chữ 3D {clip}"
    return _brief(c)


@command("text3d_preset", "Đổi MẪU chữ 3D mà GIỮ nội dung, vị trí, kích thước, góc xoay, thời lượng, keyframe — chỉ đổi "
         "chất liệu và phong cách.", {"clip": S("mã chữ 3D"), "preset": S("mã mẫu t01..t30 / mẫu của tôi")},
         ["clip", "preset"])
def text3d_preset(ctx: Ctx, clip, preset):
    from . import text3d_presets as PR
    from .text3d import DEFAULTS, merge
    c = _get(ctx, clip)
    mine = TC.load_my_presets()
    prm = merge(DEFAULTS, mine[preset]) if preset in mine else PR.resolve(preset)
    TC.change_preset(c, prm)
    ctx.label = f"Đổi mẫu chữ 3D {clip}"
    return {**_brief(c), "preset": c["t3d"].get("preset")}


@command("text3d_save_preset", "Lưu chữ 3D đang chỉnh vào 'Mẫu của tôi' (dùng lại ở dự án khác).",
         {"clip": S("mã chữ 3D"), "name": S("tên mẫu")}, ["clip", "name"], kind="read")
def text3d_save_preset(ctx: Ctx, clip, name):
    c = _get(ctx, clip)
    return {"saved": TC.save_my_preset(name, c["t3d"]), "file": str(TC.my_presets_file())}


@command("textart_upgrade", "Nâng cấp CHỮ 3D CŨ (5 mẫu cũ trên V3) sang chữ 3D Premium trên track TEXT — chỉ chạy khi "
         "người dùng chủ động chọn. Giữ nội dung, thời gian, vị trí.", {"clip": S("mã clip chữ 3D cũ")}, ["clip"])
def textart_upgrade(ctx: Ctx, clip):
    from . import text3d_presets as PR
    tr_old, c_old = P.find_clip(ctx.p, clip)
    ta = c_old.get("textart")
    if not ta:
        raise RuntimeError(f"{clip} không phải chữ 3D cũ")
    pid = PR.LEGACY_UPGRADE.get(ta.get("style"), "t01")
    prm = PR.resolve(pid, text=ta.get("text") or "200K")
    pip = c_old.get("pip") or {}
    W, H = int(ctx.p["settings"]["width"]), int(ctx.p["settings"]["height"])
    scale = float(pip.get("scale", 0.7))                         # cũ: bề rộng ảnh = scale * W
    new = TC.new_clip(P.next_id(ctx.p, "t"), prm, float(c_old["start"]), P.clip_duration(c_old),
                      x=float(pip.get("x", 0.5)), y=float(pip.get("y", 0.62)))
    try:
        w0 = TC.base_image(new, W, H).width
        new["tf"]["h"] = max(0.01, new["tf"]["h"] * (scale * W) / max(1, w0))
    except Exception:
        pass
    tr_old["clips"] = [x for x in tr_old["clips"] if x["id"] != clip]
    tr = _text_track(ctx)
    tr["clips"].append(new)
    P.sort_track(tr)
    ctx.label = f"Nâng cấp chữ 3D {clip}"
    return {**_brief(new), "preset": pid, "replaced": clip}


@command("text3d_kf", "Keyframe chữ 3D: đặt / cập nhật (value) hoặc xóa (remove) keyframe của 1 thuộc tính tại thời điểm "
         "at (giây tính từ đầu clip). Thuộc tính: x, y, sx, sy, rot, opacity, depth, glow, light_angle. "
         "prop = 'all' + remove = xóa mọi keyframe.",
         {"clip": S("mã chữ 3D"), "prop": S("thuộc tính hoặc all"), "at": N("giây tính từ đầu clip"),
          "value": N("giá trị (bỏ trống = giá trị hiện tại tại at)"), "remove": B("xóa keyframe"),
          "ease": {"type": "string", "enum": ["linear", "ease"]}}, ["clip", "prop"])
def text3d_kf(ctx: Ctx, clip, prop, at=None, value=None, remove=False, ease="linear"):
    from . import text3d_anim as TA
    c = _get(ctx, clip)
    if remove:
        n = TA.remove_key(c, None if prop == "all" else prop, None if at is None else float(at))
        ctx.label = f"Xóa {n} keyframe chữ 3D {clip}"
        return {**_brief(c), "removed": n}
    if prop not in TA.PROPS:
        raise RuntimeError(f"Thuộc tính không có keyframe: {prop}")
    if at is None:
        raise RuntimeError("Cần thời điểm at")
    at = max(0.0, min(float(at), P.clip_duration(c)))
    v = TA.value_at(c, prop, at) if value is None else float(value)
    TA.set_key(c, prop, at, v, ease)
    ctx.label = f"Keyframe {TA.PROP_LABELS[prop]} chữ 3D {clip}"
    return {**_brief(c), "prop": prop, "at": at, "value": v, "keys": len(c["kf"][prop])}


@command("sticker_place", "Đặt STICKER (bộ 50 sticker s01..s50: cười, wow, sale, -50%, đăng ký, mèo, chó...) lên track "
         "TEXT; kéo / co giãn / xoay được trực tiếp trên khung Chương trình như chữ 3D.",
         {"sticker": S("mã s01..s50"), "start": N("giây bắt đầu"), "duration": N("thời lượng, mặc định 2.5"),
          "track": S("track TEXT"), **_TF}, ["sticker", "start"])
def sticker_place(ctx: Ctx, sticker, start, duration=2.5, track=None, **tf):
    from . import stickers as SK
    if sticker not in SK.IDS:
        raise RuntimeError(f"Không có sticker {sticker} (s01..s50)")
    tr = _text_track(ctx, track)
    if tr.get("locked"):
        raise RuntimeError(f"Track {tr['id']} đang khóa — mở khóa trước")
    c = TC.new_sticker(P.next_id(ctx.p, "t"), sticker, start, duration, **tf)
    tr["clips"].append(c)
    P.sort_track(tr)
    ctx.label = f"Sticker {SK.name(sticker)}"
    return {**_brief(c), "track": tr["id"]}
