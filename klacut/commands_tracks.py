"""Lệnh timeline nhiều track: trạng thái track (ẩn / khóa / tắt tiếng / solo / tên), sắp xếp track,
đặt nhiều media một lần (kéo thả từ thư viện / Explorer), thao tác nhóm clip (di chuyển, xóa, dán).
Mọi lệnh sửa dự án đi qua Session.execute → 1 lần Hoàn tác cho cả thao tác; Session vẫn kiểm chồng clip và khóa track.
Không đổi cấu trúc dự án cũ: chỉ dùng các trường đã có (track.hidden/locked/mute/solo/name)."""
from __future__ import annotations

from .commands import A, B, N, S, Ctx, _add_clip, _brief, _r, command, sync_shift_gaps, sync_shift_insert, sync_shift_ripple
from . import project as P

TRACK_FLAGS = ("hidden", "locked", "mute", "solo")


def _base_video(p: dict) -> dict | None:
    return next((t for t in p["tracks"] if t["kind"] == "video"), None)


# =================================================================== TRACK
@command("track_set", "Đổi trạng thái track: hidden (ẩn hình — con mắt), locked (khóa), mute (tắt tiếng), solo, name. "
         "track='CAP' = track PHỤ ĐỀ (chỉ hidden / locked): ẩn phụ đề nhưng vẫn giữ mốc lời nói để căn chữ.",
         {"track": S("mã track (vd. V2, A1; CAP = phụ đề)"), "hidden": B("ẩn track"), "locked": B("khóa track"),
          "mute": B("tắt tiếng track"), "solo": B("chỉ nghe track này"), "name": S("tên hiển thị"),
          "volume": N("âm lượng cả track 0–2 (1 = giữ nguyên)"),
          "sync": B("khóa đồng bộ (Sync Lock): track dịch theo khi chèn / xóa kéo liền trên track hình")}, ["track"])
def track_set(ctx: Ctx, track, hidden=None, locked=None, mute=None, solo=None, name=None, volume=None, sync=None):
    if track == "CAP":                          # 24/11: track Phụ đề — khóa + con mắt (lưu trong dự án)
        cap = ctx.p["captions"]
        changed = []
        for k, v in (("hidden", hidden), ("locked", locked)):
            if v is None:
                continue
            if bool(v):
                cap[k] = True
            else:
                cap.pop(k, None)
            changed.append(f"{k}={'bật' if v else 'tắt'}")
        if mute is not None or solo is not None or volume is not None or sync is not None:
            raise RuntimeError("Track Phụ đề chỉ có Khóa và Con mắt")
        ctx.label = f"Phụ đề: {', '.join(changed) or 'không đổi'}"
        return {"track": "CAP", "hidden": bool(cap.get("hidden")), "locked": bool(cap.get("locked"))}
    tr = P.get_track(ctx.p, track)
    changed = []
    for k, v in (("hidden", hidden), ("locked", locked), ("mute", mute), ("solo", solo)):
        if v is None:
            continue
        if k == "hidden" and tr["kind"] == "audio":
            raise RuntimeError("Track âm thanh không có con mắt — dùng Tắt tiếng (M)")
        if bool(v):
            tr[k] = True
        else:
            tr.pop(k, None)                    # giữ project gọn như cũ khi tắt
        changed.append(f"{k}={'bật' if v else 'tắt'}")
    if name is not None:
        name = " ".join(str(name).split())
        if not name:
            raise RuntimeError("Tên track không được để trống")
        tr["name"] = name[:40]
        changed.append(f"tên '{tr['name']}'")
    if volume is not None:
        if tr["kind"] == "text":
            raise RuntimeError("Track chữ không có âm lượng")
        v = max(0.0, min(2.0, float(volume)))
        if abs(v - 1.0) < 1e-4:
            tr.pop("volume", None)
        else:
            tr["volume"] = round(v, 3)
        changed.append(f"âm lượng {int(round(v * 100))}%")
    if sync is not None:
        if tr["kind"] not in ("video", "audio"):
            raise RuntimeError("Track chữ không có khóa đồng bộ")
        if sync:
            tr["sync"] = True
        else:
            tr.pop("sync", None)                 # mặc định tắt: giữ dự án gọn như cũ
        changed.append(f"sync={'bật' if sync else 'tắt'}")
    if not changed:
        raise RuntimeError("Chưa chọn thuộc tính nào để đổi (hidden/locked/mute/solo/name/volume/sync)")
    labels = {"sync=bật": "Bật khóa đồng bộ", "sync=tắt": "Tắt khóa đồng bộ", "hidden=bật": "Ẩn", "hidden=tắt": "Hiện", "locked=bật": "Khóa", "locked=tắt": "Mở khóa",
              "mute=bật": "Tắt tiếng", "mute=tắt": "Bật tiếng", "solo=bật": "Solo", "solo=tắt": "Bỏ solo"}
    ctx.label = f"{', '.join(labels.get(c, c) for c in changed)} {track}"
    return {"track": track, **{k: bool(tr.get(k)) for k in TRACK_FLAGS}, "name": tr.get("name", track),
            "volume": float(tr.get("volume", 1.0)), "sync": P.sync_lock(tr)}


@command("track_target", "Chọn TRACK ĐÍCH (ô mã track nền xanh) cho khung Nguồn: nút Chèn / Ghi đè đặt hình vào "
         "track hình đích, tiếng vào track âm thanh đích. Mỗi loại (hình / tiếng) có 1 track đích.",
         {"track": S("mã track hình hoặc âm thanh (vd. V2, A1)")}, ["track"])
def track_target(ctx: Ctx, track):
    tr = P.get_track(ctx.p, track)
    if tr["kind"] not in ("video", "audio"):
        raise RuntimeError("Chỉ track hình (V) hoặc âm thanh (A) mới làm track đích được")
    tg = dict(P.source_targets(ctx.p))
    tg[tr["kind"]] = tr["id"]
    ctx.p["targets"] = tg
    ctx.label = f"Track đích {'hình' if tr['kind'] == 'video' else 'tiếng'}: {track}"
    return {"targets": tg}


@command("track_move", "Đổi thứ tự track trong cùng loại (video: track dưới là nền, track trên đè lên; "
         "audio/text: chỉ đổi chỗ hiển thị). direction=up (lên trên = đè lên) | down.",
         {"track": S("mã track"), "direction": {"type": "string", "enum": ["up", "down"],
                                                "description": "up = lên lớp trên, down = xuống lớp dưới"}},
         ["track", "direction"])
def track_move(ctx: Ctx, track, direction):
    tr = P.get_track(ctx.p, track)
    same = [t for t in ctx.p["tracks"] if t["kind"] == tr["kind"]]
    i = same.index(tr)
    # thứ tự trong danh sách: phần tử đầu = lớp dưới cùng (nền); "lên" = về cuối danh sách
    j = i + 1 if direction == "up" else i - 1
    if not 0 <= j < len(same):
        raise RuntimeError(f"{track} đã ở {'trên cùng' if direction == 'up' else 'dưới cùng'}")
    other = same[j]
    tracks = ctx.p["tracks"]
    a, b = tracks.index(tr), tracks.index(other)
    tracks[a], tracks[b] = tracks[b], tracks[a]
    ctx.label = f"Đưa {track} {'lên' if direction == 'up' else 'xuống'}"
    return {"order": [t["id"] for t in tracks if t["kind"] == tr["kind"]]}


# =================================================================== ĐẶT NHIỀU MEDIA
def _free(tr: dict, a: float, b: float, ignore: set | None = None) -> dict | None:
    """Clip đang chiếm khoảng [a, b) trên track (None nếu trống)."""
    for c in tr["clips"]:
        if ignore and c["id"] in ignore:
            continue
        if float(c["start"]) < b - 1e-3 and P.clip_end(c) > a + 1e-3:
            return c
    return None


def _auto_track(ctx: Ctx, kind: str, a: float, b: float, exclude: dict | None = None) -> dict:
    for t in ctx.p["tracks"]:
        if t["kind"] == kind and t is not exclude and not t.get("locked") and _free(t, a, b) is None:
            return t
    pre = "V" if kind == "video" else "A"
    i = 1
    while any(t["id"] == f"{pre}{i}" for t in ctx.p["tracks"]):
        i += 1
    t = {"id": f"{pre}{i}", "kind": kind, "name": f"{pre}{i}", "clips": []}
    ctx.p["tracks"].append(t)
    return t


EPS = 0.02          # 2 điểm cách nhau dưới 20 ms coi là trùng (tránh mẩu clip vụn khi cắt)


def _is_media_clip(c: dict) -> bool:
    return c.get("kind") not in ("text", "mg") and "src_in" in c


def _trim_end(c: dict, t: float) -> None:
    """Cắt bỏ phần clip từ giây t (timeline) trở về sau."""
    s = float(c["start"])
    if _is_media_clip(c):
        c["src_out"] = float(c["src_in"]) + (t - s) * float(c.get("speed", 1.0))
        c["fade_out"] = 0.0
    else:
        c["duration"] = t - s


def _trim_start(c: dict, t: float) -> None:
    """Cắt bỏ phần clip trước giây t; clip bắt đầu tại t, nội dung còn lại giữ nguyên vị trí."""
    s = float(c["start"])
    if _is_media_clip(c):
        c["src_in"] = float(c["src_in"]) + (t - s) * float(c.get("speed", 1.0))
        c["fade_in"] = 0.0
    else:
        c["duration"] = float(c["duration"]) - (t - s)
    c["start"] = t


def _split(ctx: Ctx, tr: dict, c: dict, t: float) -> dict:
    """Chia clip tại t: c giữ phần trước, trả về clip mới (phần sau, id mới)."""
    n = P.deep(c)
    n["id"] = P.next_id(ctx.p, "c" if _is_media_clip(c) else "t")
    n.pop("trans_in", None)                      # chuyển cảnh chỉ ở đầu clip gốc, phần sau không lặp lại
    _trim_start(n, t)
    _trim_end(c, t)
    tr["clips"].append(n)
    return n


def _overwrite(ctx: Ctx, tr: dict, a: float, b: float) -> dict:
    """GHI ĐÈ [a, b) trên MỘT track: clip nằm gọn bị xóa, clip chồng một phần bị cắt bớt, clip bao trùm bị chia 2
    (giữ phần trước a và phần sau b, đúng nội dung tại chỗ cũ). Track khác không bị đụng."""
    removed, trimmed, split = [], [], []
    for c in sorted(list(tr["clips"]), key=lambda c: float(c["start"])):
        s, e = float(c["start"]), P.clip_end(c)
        if e <= a + EPS or s >= b - EPS:
            continue
        if s >= a - EPS and e <= b + EPS:
            tr["clips"].remove(c)
            removed.append(c["id"])
        elif s < a and e > b:
            n = _split(ctx, tr, c, b)
            _trim_end(c, a)
            split.append([c["id"], n["id"]])
        elif s < a:
            _trim_end(c, a)
            trimmed.append(c["id"])
        else:
            _trim_start(c, b)
            trimmed.append(c["id"])
    P.sort_track(tr)
    return {"removed": removed, "trimmed": trimmed, "split": split}


def _snap_edge(tr: dict, t: float) -> float:
    """Điểm chèn sát mép clip (< 20 ms) -> lấy đúng mép, không tạo mẩu clip vụn."""
    for c in tr["clips"]:
        for edge in (float(c["start"]), P.clip_end(c)):
            if abs(edge - t) < EPS:
                return edge
    return t


def _make_room(ctx: Ctx, tr: dict, a: float, b: float) -> dict:
    """RIPPLE INSERT trên MỘT track: nếu [a, b) đang có clip thì chia clip vắt qua a và đẩy mọi clip từ a trở đi
    sang phải đúng (b - a) giây. Track khác (giọng đọc A1, nhạc, phụ đề) KHÔNG bị đụng. Không mất clip, không đổi
    nội dung nguồn, không đổi thời lượng clip (chỉ chia đôi clip bị chèn vào giữa)."""
    if b - a <= 1e-6 or _free(tr, a, b) is None:
        return {"split": [], "shifted": []}
    t = _snap_edge(tr, a)
    hit = _linked_in_way(ctx.p, tr, t, None)
    if hit is not None:
        raise RuntimeError(f"Track {tr['id']} có tiếng gốc đang LIÊN KẾT với hình ({hit['id']}) từ {_r(t)} s — chèn "
                           f"đẩy sẽ làm lệch hình và tiếng. Thả vào chỗ trống hoặc track âm thanh khác")
    return _insert_gap(ctx, [tr], t, b - a, False)


def _linked_in_way(p: dict, tr: dict, a: float, b: float | None):
    """Clip tiếng LIÊN KẾT (đi theo clip hình) trên track âm thanh `tr` sẽ bị đụng: b=None -> chèn đẩy tại a
    (clip kết thúc sau a); có b -> ghi đè [a, b). Clip tiếng liên kết chỉ được dời qua clip hình của nó."""
    if tr["kind"] != "audio":
        return None
    vids = {c["id"] for t in p["tracks"] if t["kind"] == "video" for c in t["clips"]}
    for c in tr["clips"]:
        if not c.get("linked") or c["linked"] not in vids:
            continue
        if (P.clip_end(c) > a + EPS) if b is None else (float(c["start"]) < b - EPS and P.clip_end(c) > a + EPS):
            return c
    return None


def _insert_gap(ctx: Ctx, targets: list[dict], t: float, length: float, sync: bool) -> dict:
    """CHÈN khoảng trống dài `length` tại t.
    - Track đích: clip nằm vắt qua t bị chia đôi tại t; phần sau và mọi clip bắt đầu từ t trở đi dời sang phải.
    - sync=True: mọi track KHÔNG khóa khác (và phụ đề, mốc) có clip bắt đầu từ t trở đi cũng dời theo để giữ đồng bộ;
      clip vắt qua t trên track khác (vd. nhạc nền) giữ nguyên, không bị chia. Track khóa không bị đụng."""
    split, shifted = [], []
    for tr in targets:
        for c in list(tr["clips"]):
            if float(c["start"]) < t - EPS and P.clip_end(c) > t + EPS:
                n = _split(ctx, tr, c, t)
                split.append([c["id"], n["id"]])
    tracks = [tr for tr in ctx.p["tracks"] if not tr.get("locked")] if sync else targets
    for tr in tracks:
        for c in tr["clips"]:
            if float(c["start"]) >= t - EPS:
                c["start"] = float(c["start"]) + length
                shifted.append(c["id"])
        P.sort_track(tr)
    if not sync:                                  # 24/11: track bật Sync Lock dịch theo khi chèn trên track hình
        shifted += sync_shift_insert(ctx, targets, t, length)
    if sync:
        for it in ctx.p["captions"]["items"]:
            if float(it["start"]) >= t - EPS:
                it["start"], it["end"] = float(it["start"]) + length, float(it["end"]) + length
                for w in it.get("words") or []:
                    for k in ("s", "e", "start", "end"):
                        if k in w:
                            w[k] = float(w[k]) + length
        for m in ctx.p.get("markers", []):
            if float(m["time"]) >= t - EPS:
                m["time"] = float(m["time"]) + length
    return {"split": split, "shifted": shifted}


@command("media_place",
         "Đặt NHIỀU media lên timeline trong 1 thao tác (1 lần Hoàn tác), nối tiếp nhau từ 'start' trên 'track'. "
         "Video/ảnh vào track video, âm thanh vào track audio. paths = file từ Explorer (tự nhập trước). "
         "mode: '' = chỉ đặt vào chỗ trống (chồng thì báo lỗi); 'overwrite' = ghi đè phần bị chồng trên track đích; "
         "'insert' = chèn: chia clip tại điểm chèn, đẩy các clip phía sau sang phải (sync=true: đẩy cả track khác "
         "không khóa, phụ đề, mốc để giữ đồng bộ).",
         {"medias": A("mã media theo thứ tự", {"type": "string"}), "paths": A("đường dẫn file", {"type": "string"}),
          "track": S("track đích (mặc định V1 / A1 theo loại)"), "start": N("giây trên timeline, mặc định cuối track"),
          "image_duration": N("thời lượng ảnh (giây), mặc định 3"), "gap": N("khoảng nghỉ giữa các clip, mặc định 0"),
          "mode": S("'' | 'overwrite' | 'insert'"), "sync": B("insert: đẩy cả track khác (mặc định có)")},
         [])
def media_place(ctx: Ctx, medias=None, paths=None, track=None, start=None, image_duration=3.0, gap=0.0, mode=None,
                sync=True):
    from . import media as M
    mode = (mode or "").strip().lower()
    if mode not in ("", "overwrite", "insert"):
        raise RuntimeError("mode phải là '', 'overwrite' hoặc 'insert'")
    ids = list(medias or [])
    for f in paths or []:                       # file kéo từ Explorer: nhập (trùng thì dùng lại) rồi đặt
        info = M.probe(f)
        ex = next((k for k, v in ctx.p["media"].items() if v["path"] == info["path"]), None)
        if ex is None:
            ex = P.next_id(ctx.p, "m")
            ctx.p["media"][ex] = info
        ids.append(ex)
    if not ids:
        raise RuntimeError("Chưa có media nào để đặt")
    img_d = max(0.1, float(image_duration or 3.0))
    gap = max(0.0, float(gap or 0.0))
    target = P.get_track(ctx.p, track) if track else None
    if target is not None and target["kind"] == "text":
        raise RuntimeError(f"{target['id']} là track chữ — thả video/ảnh vào track V, âm thanh vào track A")
    if target is not None and target.get("locked"):
        raise RuntimeError(f"Track {target['id']} đang khóa — mở khóa trước khi thả")
    groups: dict[str, list] = {"video": [], "audio": []}
    for mid in ids:
        m = ctx.media(mid)
        groups["audio" if m["kind"] == "audio" else "video"].append((mid, m))
    t0 = float(start) if start is not None else None
    if t0 is None:
        mode = ""                                # không chỉ điểm thả -> nối vào cuối track như cũ
    plan = []
    for kind, items in groups.items():
        if not items:
            continue
        total = sum((img_d if m["kind"] == "image" else float(m["duration"])) for _, m in items) + gap * (len(items) - 1)
        if target is not None and target["kind"] == kind:
            tr = target
        elif mode:
            tr = next((t for t in ctx.p["tracks"] if t["kind"] == kind and not t.get("locked")), None)
        else:
            default = next((t for t in ctx.p["tracks"] if t["kind"] == kind), None)
            tr = default if target is None and default is not None else None
        s0 = t0 if t0 is not None else (max((P.clip_end(c) for c in tr["clips"]), default=0.0) if tr else 0.0)
        if tr is None or (not mode and tr is not target and _free(tr, s0, s0 + total)):
            tr = _auto_track(ctx, kind, s0, s0 + total, exclude=None if tr is None else tr)
        plan.append([kind, items, total, tr, s0])
    edit = {}
    if mode == "insert":
        t = t0
        for _, _, _, tr, _ in plan:               # điểm chèn sát mép clip (< 20 ms) -> lấy đúng mép, không tạo mẩu vụn
            for c in tr["clips"]:
                for edge in (float(c["start"]), P.clip_end(c)):
                    if abs(edge - t) < EPS:
                        t = edge
        length = max(p_[2] for p_ in plan)
        edit = _insert_gap(ctx, [p_[3] for p_ in plan], t, length, bool(sync))
        for p_ in plan:
            p_[4] = t
    elif mode == "overwrite":
        edit = {"removed": [], "trimmed": [], "split": []}
        for _, _, total, tr, s0 in plan:
            r = _overwrite(ctx, tr, s0, s0 + total)
            for k in edit:
                edit[k] += r[k]
    else:
        for _, _, total, tr, s0 in plan:
            hit = _free(tr, s0, s0 + total)
            if hit is not None:
                raise RuntimeError(f"Vùng thả trên {tr['id']} ({_r(s0)}–{_r(s0 + total)} s) chồng lên clip {hit['id']} "
                                   f"({hit.get('name', '')}) — thả vào chỗ trống, track khác, hoặc dùng chế độ "
                                   f"Chèn / Ghi đè")
    placed = []
    for kind, items, total, tr, s0 in plan:
        cur = s0
        for mid, m in items:
            kw = {"src_out": img_d} if m["kind"] == "image" else {}
            c = _add_clip(ctx, mid, track=tr["id"], start=cur, **kw)
            placed.append({**_brief(c), "track": tr["id"]})
            cur = P.clip_end(c) + gap
    word = {"insert": "Chèn", "overwrite": "Ghi đè"}.get(mode, "Đặt")
    ctx.label = f"{word} {len(placed)} media lên timeline"
    return {"placed": placed, "tracks": sorted({p["track"] for p in placed}), "mode": mode or "free", **edit}


# =================================================================== NHÓM CLIP
def _clips(ctx: Ctx, ids: list) -> list[tuple[dict, dict]]:
    if not ids:
        raise RuntimeError("Chưa chọn clip nào")
    out = []
    for cid in dict.fromkeys(ids):
        out.append(P.find_clip(ctx.p, cid))
    return out


@command("clips_move", "Di chuyển NHÓM clip cùng lúc, giữ nguyên khoảng cách tương đối (1 lần Hoàn tác). "
         "delta = số giây dịch (âm = sang trái); track_offset = dời sang track cùng loại cách n bậc (+ lên trên).",
         {"clips": A("mã clip", {"type": "string"}), "delta": N("giây"), "track_offset": N("bậc track, mặc định 0"),
          "mode": S("'' = chỉ vào chỗ trống (chồng thì báo lỗi); 'insert' = Ripple Insert: chia clip tại điểm chèn và "
                    "đẩy các clip phía sau TRÊN TRACK ĐÍCH sang phải; chỗ cũ giữ khoảng trống"),
          "offset_kind": S("chỉ dời track_offset cho clip thuộc loại track này (video | audio | text); "
                           "bỏ trống = mọi clip")},
         ["clips", "delta"])
def clips_move(ctx: Ctx, clips, delta, track_offset=0, mode=None, offset_kind=None):
    # clip tiếng đang liên kết -> dời clip hình của nó (tiếng tự đi theo); không dời tiếng sang track khác vai trò
    ids = [clips] if isinstance(clips, str) else list(clips)
    clips = list(dict.fromkeys(P.linked_video_id(ctx.p, c) for c in ids))
    pairs = _clips(ctx, clips)
    delta = float(delta)
    earliest = min(float(c["start"]) for _, c in pairs)
    if earliest + delta < 0:                     # không lùi quá 0: cả nhóm dừng lại cùng lúc
        delta = -earliest
    k = int(track_offset or 0)
    moves = []
    for tr, c in pairs:
        dst = tr
        if k and (not offset_kind or tr["kind"] == offset_kind):   # nhóm lẫn hình + tiếng: chỉ dời loại đang kéo
            same = [t for t in ctx.p["tracks"] if t["kind"] == tr["kind"]]
            j = same.index(tr) + k
            if not 0 <= j < len(same):
                raise RuntimeError(f"Không có track {tr['kind']} để dời {c['id']} thêm {k:+d} bậc")
            dst = same[j]
            if dst.get("locked"):
                raise RuntimeError(f"Track {dst['id']} đang khóa")
        moves.append((tr, dst, c))
    ids = {c["id"] for _, _, c in moves}
    if (mode or "").strip().lower() == "insert":
        # 1) nhấc các clip ra (chỗ cũ giữ khoảng trống)  2) mỗi track đích: chèn đủ chỗ cho cả khối  3) đặt vào
        for tr, dst, c in moves:
            tr["clips"].remove(c)
            c["start"] = round(float(c["start"]) + delta, 4)
        edit = {"split": [], "shifted": []}
        blocks: dict[int, list] = {}
        for _tr, dst, c in moves:
            blocks.setdefault(id(dst), [dst, []])[1].append(c)
        for dst, cs in blocks.values():
            a = min(float(c["start"]) for c in cs)
            b = max(P.clip_end(c) for c in cs)
            r = _make_room(ctx, dst, a, b)
            edit["split"] += r["split"]
            edit["shifted"] += r["shifted"]
            dst["clips"].extend(cs)
            P.sort_track(dst)
        ctx.label = f"Di chuyển {len(moves)} clip (chèn)"
        return {"moved": [c["id"] for _, _, c in moves], "delta": _r(delta), "track_offset": k, "mode": "insert",
                **edit}
    for tr, dst, c in moves:
        c["start"] = round(float(c["start"]) + delta, 4)
        if dst is not tr:
            tr["clips"].remove(c)
            dst["clips"].append(c)
    for tr, dst, c in moves:
        hit = _free(dst, float(c["start"]), P.clip_end(c), ignore=ids)
        if hit is not None:
            raise RuntimeError(f"Không đặt được {c['id']} vào {dst['id']} tại {_r(c['start'])} s: chồng lên {hit['id']}")
    for t in {id(d): d for _, d, _ in moves}.values():
        P.sort_track(t)
    ctx.label = f"Di chuyển {len(moves)} clip"
    return {"moved": [c["id"] for _, _, c in moves], "delta": _r(delta), "track_offset": k}


# =================================================================== ĐÓNG KHOẢNG TRỐNG (chỉ track được chọn)
def gaps_of(tr: dict, min_len: float = 0.02) -> list[tuple[float, float]]:
    """Các khoảng trống GIỮA 2 clip trên 1 track: [(đầu, cuối)] (không tính đoạn trước clip đầu tiên).
    Clip chồng nhau (track phụ) được coi như một khối liền."""
    out, end = [], None
    for c in sorted(tr["clips"], key=lambda c: (float(c["start"]), c["id"])):
        s, e = float(c["start"]), P.clip_end(c)
        if end is not None and s - end > min_len:
            out.append((end, s))
        end = e if end is None else max(end, e)
    return out


def gap_at(tr: dict, t: float) -> tuple[float, float] | None:
    """Khoảng trống giữa 2 clip chứa thời điểm t (None nếu t không nằm trong khoảng trống nào)."""
    return next(((a, b) for a, b in gaps_of(tr) if a - 1e-6 <= t <= b + 1e-6), None)


def _shift_after(tr: dict, t: float, length: float) -> list[str]:
    moved = []
    for c in tr["clips"]:
        if float(c["start"]) >= t - 1e-6:
            c["start"] = round(max(0.0, float(c["start"]) - length), 4)
            moved.append(c["id"])
    P.sort_track(tr)
    return moved


@command("gap_close", "ĐÓNG 1 KHOẢNG TRỐNG giữa 2 clip trên 1 track: mọi clip phía sau trên CHÍNH track đó dịch sang "
         "trái đúng bằng độ dài khoảng trống (nằm sát clip trước, không chồng). Track khác, phụ đề, giọng đọc giữ nguyên. "
         "1 lần Hoàn tác.",
         {"track": S("track id (vd. V1)"), "at": N("1 thời điểm (giây) nằm trong khoảng trống")}, ["track", "at"])
def gap_close(ctx: Ctx, track, at):
    tr = P.get_track(ctx.p, track)
    if tr.get("locked"):
        raise RuntimeError(f"Track {track} đang khóa — mở khóa trước")
    g = gap_at(tr, float(at))
    if g is None:
        raise RuntimeError(f"Tại {_r(at)} s trên {track} không có khoảng trống giữa 2 clip")
    a, b = g
    moved = _shift_after(tr, b, b - a)
    sm, skipped = sync_shift_ripple(ctx, tr, a, b)               # track bật Sync Lock kéo theo
    ctx.label = f"Đóng khoảng trống {_r(b - a)} s trên {track}"
    out = {"track": track, "gap": [_r(a), _r(b)], "length": _r(b - a), "moved": moved}
    if sm or skipped:
        out.update(sync_moved=sm, sync_skipped=skipped)
    return out


@command("gaps_close_all", "ĐÓNG TẤT CẢ khoảng trống giữa các clip trên 1 track (giữ thứ tự, nội dung, thời lượng). "
         "Mặc định clip đầu tiên GIỮ NGUYÊN vị trí; from_zero=true mới đưa clip đầu về 00:00. Track khác không đổi. "
         "1 lần Hoàn tác.",
         {"track": S("track id (vd. V1)"), "from_zero": B("đưa clip đầu tiên về 0 (mặc định false)")}, ["track"])
def gaps_close_all(ctx: Ctx, track, from_zero=False):
    tr = P.get_track(ctx.p, track)
    if tr.get("locked"):
        raise RuntimeError(f"Track {track} đang khóa — mở khóa trước")
    gaps = gaps_of(tr)
    cs = sorted(tr["clips"], key=lambda c: (float(c["start"]), c["id"]))
    lead = float(cs[0]["start"]) if (cs and from_zero) else 0.0
    total = 0.0
    for c in cs:                                   # mỗi clip lùi = tổng khoảng trống nằm trước nó (+ đoạn đầu nếu from_zero)
        s = float(c["start"])
        shift = lead + sum(b - a for a, b in gaps if b <= s + 1e-6)
        if shift > 1e-9:
            c["start"] = round(max(0.0, s - shift), 4)
    total = sum(b - a for a, b in gaps) + lead
    P.sort_track(tr)
    cuts = ([(0.0, lead)] if lead > 1e-9 else []) + list(gaps)
    sm, skipped = sync_shift_gaps(ctx, tr, cuts)                  # 24/11: track bật Sync Lock lùi theo
    ctx.label = f"Đóng {len(gaps)} khoảng trống trên {track}"
    out = {"track": track, "closed": len(gaps), "total": _r(total), "from_zero": bool(from_zero)}
    if sm or skipped:
        out.update(sync_moved=sm, sync_skipped=skipped)
    return out


ORIG_AUDIO_TRACK = "AUDIO"            # tên track âm thanh gốc (bố cục 24/11); chọn track theo VAI TRÒ 'orig', không theo tên


@command("clip_audio_detach", "Tách ÂM THANH GỐC của clip video ra track audio riêng (tên 'Âm thanh gốc'; không dùng "
         "track giọng đọc / nhạc đang có): tạo clip âm thanh cùng nguồn, cùng điểm vào/ra, tốc độ, vị trí; clip video "
         "được tắt tiếng để không nghe 2 lần. 1 lần Hoàn tác.",
         {"clips": A("mã clip video", {"type": "string"})}, ["clips"])
def clip_audio_detach(ctx: Ctx, clips):
    ids = [clips] if isinstance(clips, str) else list(clips)
    out = []
    for cid in ids:
        tr, c = P.find_clip(ctx.p, cid)
        m = ctx.media(c["media"]) if c.get("media") else {}
        if tr["kind"] != "video" or m.get("kind") != "video" or not m.get("has_audio"):
            raise RuntimeError(f"Clip {cid} không có âm thanh gốc để tách")
        if c.get("audio_detached") and any(o["id"] == c["audio_detached"] for t in ctx.p["tracks"] for o in t["clips"]):
            raise RuntimeError(f"Âm thanh gốc của {cid} đã được tách ra ({c['audio_detached']})")
        a, b = float(c["start"]), P.clip_end(c)
        dst = _orig_track(ctx, a, b)
        n = {"id": P.next_id(ctx.p, P.LINK_PREFIX), "media": c["media"], "start": a, "src_in": float(c["src_in"]),
             "src_out": float(c["src_out"]), "speed": float(c.get("speed", 1.0)),
             "volume": float(c.get("volume", 1.0)), "fade_in": float(c.get("fade_in", 0.0)),
             "fade_out": float(c.get("fade_out", 0.0)), "mute": False, "role": "main",
             "name": (c.get("name") or m.get("name") or cid) + " (âm thanh gốc)", "linked": cid}
        dst["clips"].append(n)
        P.sort_track(dst)
        c["mute"] = True
        c["audio_detached"] = n["id"]
        out.append({"video": cid, "audio": n["id"], "track": dst["id"]})
    ctx.label = f"Tách âm thanh gốc ({len(out)} clip)"
    return {"detached": out}


def _orig_track(ctx: Ctx, a: float, b: float, need_free: bool = True) -> dict:
    """Track AUDIO (âm thanh gốc, vai trò 'orig') không khóa, còn trống [a, b) nếu need_free; thiếu thì tạo đúng nhóm.
    KHÔNG BAO GIỜ tự chọn track giọng đọc / SFX / nhạc nền."""
    return P.audio_track(ctx.p, "orig", a if need_free else None, b if need_free else None)


def _audio_of_video(ctx: Ctx, mid: str, m: dict, dst: dict, start: float, a: float, b: float, name: str,
                    linked: str | None = None) -> dict:
    """Clip âm thanh lấy tiếng của file VIDEO (cùng nguồn, cùng điểm vào/ra)."""
    n = {"id": P.next_id(ctx.p, P.LINK_PREFIX if linked else "c"), "media": mid, "start": float(start),
         "src_in": float(a), "src_out": float(b),
         "speed": 1.0, "volume": 1.0, "fade_in": 0.0, "fade_out": 0.0, "mute": False, "role": "main", "name": name}
    if linked:
        n["linked"] = linked
    dst["clips"].append(n)
    P.sort_track(dst)
    return n


@command("source_place",
         "SOURCE MONITOR: đặt đoạn [src_in, src_out] (giây NGUỒN, tự khớp khung hình) của 1 media lên timeline. "
         "what: 'av' = Hình + Tiếng (clip video tắt tiếng + clip tiếng gốc LIÊN KẾT, di chuyển/cắt đồng bộ, gỡ liên "
         "kết bằng clip_unlink); 'video' = chỉ hình (không phát tiếng nguồn); 'audio' = chỉ tiếng. "
         "mode: 'insert' (mặc định) = chèn và đẩy clip phía sau TRÊN TRACK ĐÍCH; 'overwrite' = ghi đè vùng; "
         "'' = chỉ vào chỗ trống. Track giọng đọc / nhạc không bao giờ bị tự chọn hay tự dời. 1 lần Hoàn tác.",
         {"media": S("mã media"), "src_in": N("điểm In (giây nguồn), mặc định đầu file"),
          "src_out": N("điểm Out (giây nguồn), mặc định hết file"), "what": S("'av' | 'video' | 'audio'"),
          "track": S("track đích: track video cho av/video, track audio cho audio (mặc định V1 / Âm thanh gốc)"),
          "audio_track": S("track audio cho phần tiếng của 'av' (mặc định: track 'Âm thanh gốc' còn trống)"),
          "start": N("giây trên timeline (mặc định cuối track đích)"), "mode": S("'insert' | 'overwrite' | ''")},
         ["media"])
def source_place(ctx: Ctx, media, src_in=None, src_out=None, what="av", track=None, audio_track=None, start=None,
                 mode="insert"):
    from .source_range import media_fps, normalize
    m = ctx.media(media)
    what = (what or "av").strip().lower()
    if what not in ("av", "video", "audio"):
        raise RuntimeError("what phải là 'av', 'video' hoặc 'audio'")
    mode = (mode or "").strip().lower()
    if mode not in ("", "insert", "overwrite"):
        raise RuntimeError("mode phải là 'insert', 'overwrite' hoặc ''")
    if m["kind"] == "image":
        raise RuntimeError("Ảnh không mở trong Source Monitor — kéo ảnh từ Media xuống timeline")
    note = ""
    if m["kind"] == "audio":
        if what == "video":
            raise RuntimeError("File âm thanh không có hình — chọn 'Chỉ tiếng'")
        what = "audio"
    elif what == "audio" and not m.get("has_audio"):
        raise RuntimeError(f"{m.get('name', media)} không có âm thanh")
    elif what == "av" and not m.get("has_audio"):
        what, note = "video", "file không có âm thanh: chỉ đặt hình"
    fps = media_fps(m, float(ctx.p["settings"].get("fps") or 30))
    try:
        a, b = normalize(m, src_in, src_out, fps)
    except ValueError as e:
        raise RuntimeError(str(e)) from None
    length = b - a
    tr = P.get_track(ctx.p, track) if track else None
    if tr is not None and tr.get("locked"):
        raise RuntimeError(f"Track {tr['id']} đang khóa — mở khóa trước")
    if what in ("av", "video"):
        if tr is None:
            tr = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
        if tr["kind"] != "video":
            raise RuntimeError(f"{tr['id']} không phải track hình — thả '{'Hình + Tiếng' if what == 'av' else 'Chỉ hình'}' "
                               f"vào track V")
    else:
        if tr is not None and tr["kind"] != "audio":
            raise RuntimeError(f"{tr['id']} không phải track âm thanh — thả 'Chỉ tiếng' vào track A")
    s0 = float(start) if start is not None else (
        max((P.clip_end(c) for c in tr["clips"]), default=0.0) if tr is not None else 0.0)
    s0 = max(0.0, s0)
    if what == "audio" and tr is None:
        tr = _orig_track(ctx, s0, s0 + length, need_free=(mode == ""))
    if what == "audio" and mode and _linked_in_way(ctx.p, tr, s0, s0 + length if mode == "overwrite" else None):
        # 24/11: chèn / ghi đè vào chỗ có tiếng gốc LIÊN KẾT sẽ làm lệch hoặc mất tiếng của clip hình
        # -> đặt sang track AUDIO còn trống ở đúng thời điểm (không đẩy, không cắt gì)
        old_id = tr["id"]
        tr, mode = _orig_track(ctx, s0, s0 + length), ""
        note = f"{old_id} có tiếng gốc liên kết ở đoạn này -> đặt sang {tr['id']} để không lệch hình – tiếng"
    edit = {"split": [], "shifted": [], "removed": [], "trimmed": []}
    targets = [tr]
    atr = P.get_track(ctx.p, audio_track) if (what == "av" and audio_track) else None
    if atr is not None:
        if atr["kind"] != "audio" or atr.get("locked"):
            raise RuntimeError(f"{atr['id']} không dùng được cho phần tiếng")
        if mode and _linked_in_way(ctx.p, atr, s0, s0 + length if mode == "overwrite" else None):
            atr, note = None, f"{audio_track} có tiếng gốc liên kết ở đoạn này -> phần tiếng đặt sang track AUDIO trống"
        else:
            targets.append(atr)
    if mode == "insert":
        s0 = _snap_edge(tr, s0)
        r = _insert_gap(ctx, targets, s0, length, False)
        edit["split"], edit["shifted"] = r["split"], r["shifted"]
    elif mode == "overwrite":
        for t_ in targets:
            r = _overwrite(ctx, t_, s0, s0 + length)
            for k in ("removed", "trimmed", "split"):
                edit[k] += r[k]
    else:
        for t_ in targets:
            hit = _free(t_, s0, s0 + length)
            if hit is not None:
                raise RuntimeError(f"Vùng {_r(s0)}–{_r(s0 + length)} s trên {t_['id']} đang có clip {hit['id']} — "
                                   f"thả vào chỗ trống hoặc dùng Chèn / Ghi đè")
    name = m.get("name") or media
    out = {"what": what, "src_in": a, "src_out": b, "length": round(length, 6), "start": round(s0, 6), "mode": mode or "free",
           **edit}
    if what == "audio":
        if m["kind"] == "audio":
            c = _add_clip(ctx, media, track=tr["id"], start=s0, src_in=a, src_out=b)
        else:
            c = _audio_of_video(ctx, media, m, tr, s0, a, b, f"{name} (chỉ tiếng)")
        out.update(audio=c["id"], audio_track=tr["id"])
    else:
        v = _add_clip(ctx, media, track=tr["id"], start=s0, src_in=a, src_out=b, mute=True)
        out.update(video=v["id"], track=tr["id"])
        if what == "av":
            P.sync_linked_audio(ctx.p)        # tiếng đi kèm các clip vừa bị dời / ghi đè về đúng chỗ trước khi chọn track
            dst = atr or _orig_track(ctx, s0, s0 + length)
            n = _audio_of_video(ctx, media, m, dst, s0, a, b, f"{name} (âm thanh gốc)", linked=v["id"])
            v["audio_detached"] = n["id"]
            out.update(audio=n["id"], audio_track=dst["id"])
        else:
            v["video_only"] = True
    if note:
        out["note"] = note
    ctx.label = f"Đặt từ Nguồn ({ {'av': 'Hình + Tiếng', 'video': 'Chỉ hình', 'audio': 'Chỉ tiếng'}[what] })"
    return out


@command("clip_link", "LIÊN KẾT hình và tiếng: 1 clip video + 1 clip âm thanh CÙNG FILE NGUỒN -> di chuyển, cắt, trim, "
         "đổi tốc độ, xóa cùng nhau (clip tiếng tự khớp vị trí / điểm vào-ra của clip hình). 1 lần Hoàn tác.",
         {"video": S("mã clip video"), "audio": S("mã clip âm thanh")}, ["video", "audio"])
def clip_link(ctx: Ctx, video, audio):
    vt, v = P.find_clip(ctx.p, video)
    at, a = P.find_clip(ctx.p, audio)
    if vt["kind"] != "video" or at["kind"] != "audio":
        raise RuntimeError("Chọn 1 clip trên track VIDEO và 1 clip trên track AUDIO")
    if v.get("media") != a.get("media"):
        raise RuntimeError("Hai clip phải cùng file nguồn mới liên kết được")
    if v.get("audio_detached") or a.get("linked"):
        raise RuntimeError("Một trong hai clip đang liên kết với clip khác — bỏ liên kết trước")
    v["audio_detached"], a["linked"] = a["id"], v["id"]
    v["mute"] = True                               # tiếng phát từ clip AUDIO, không phát trùng
    ctx.label = f"Liên kết hình – tiếng ({video} + {audio})"
    return {"video": video, "audio": audio}


@command("clip_unlink", "Gỡ LIÊN KẾT hình – tiếng (clip video và clip âm thanh gốc đi kèm): sau đó di chuyển, cắt, "
         "xóa từng clip độc lập. Clip video vẫn tắt tiếng (không nghe 2 lần). 1 lần Hoàn tác.",
         {"clips": A("mã clip video hoặc clip tiếng đi kèm", {"type": "string"})}, ["clips"])
def clip_unlink(ctx: Ctx, clips):
    ids = [clips] if isinstance(clips, str) else list(clips)
    by_id = {c["id"]: c for t in ctx.p["tracks"] for c in t["clips"]}
    pairs = []
    for cid in ids:
        c = by_id.get(cid)
        if c is None:
            raise RuntimeError(f"Không thấy clip {cid}")
        if c.get("audio_detached"):
            v, a = c, by_id.get(c["audio_detached"])
        elif c.get("linked"):
            v, a = by_id.get(c["linked"]), c
        else:
            continue
        if v is not None:
            v.pop("audio_detached", None)
        if a is not None:
            a.pop("linked", None)
        pairs.append([v["id"] if v else None, a["id"] if a else None])
    if not pairs:
        raise RuntimeError("Các clip đã chọn không có liên kết hình – tiếng")
    ctx.label = f"Gỡ liên kết hình – tiếng ({len(pairs)})"
    return {"unlinked": pairs}


@command("clips_delete", "Xóa NHIỀU clip (1 lần Hoàn tác). ripple=true: kéo các clip phía sau lại.",
         {"clips": A("mã clip", {"type": "string"}), "ripple": B("kéo liền mạch")}, ["clips"])
def clips_delete(ctx: Ctx, clips, ripple=False):
    ids = list(dict.fromkeys([clips] if isinstance(clips, str) else list(clips)))
    for cid in list(ids):                        # clip đang liên kết: xóa cả hình và tiếng
        pid = P.link_partner_id(ctx.p, cid)
        if pid and pid not in ids and any(o["id"] == pid for t in ctx.p["tracks"] for o in t["clips"]):
            ids.append(pid)
    pairs = _clips(ctx, ids)
    gone = {c["id"] for _, c in pairs}
    sm, skipped = [], []
    for tr, c in sorted(pairs, key=lambda x: -float(x[1]["start"])):      # xóa từ sau ra trước để ripple đúng
        d, s = P.clip_duration(c), float(c["start"])
        tr["clips"].remove(c)
        if ripple:
            for o in tr["clips"]:
                if float(o["start"]) >= s:
                    o["start"] = max(0.0, float(o["start"]) - d)
            if tr["kind"] == "video":                 # track bật Sync Lock kéo theo (clip cũng đang bị xóa: bỏ qua)
                saved = {}
                for t2 in ctx.p["tracks"]:
                    keep = [o for o in t2["clips"] if o["id"] in gone]
                    if keep:
                        saved[id(t2)] = (t2, keep)
                        t2["clips"] = [o for o in t2["clips"] if o["id"] not in gone]
                m_, k_ = sync_shift_ripple(ctx, tr, s, s + d)
                for t2, keep in saved.values():
                    t2["clips"] += keep
                    P.sort_track(t2)
                sm += m_
                skipped += [x for x in k_ if x not in skipped]
    ctx.label = f"Xóa {len(pairs)} clip"
    out = {"deleted": [c["id"] for _, c in pairs], "ripple": bool(ripple)}
    if sm or skipped:
        out.update(sync_moved=sm, sync_skipped=skipped)
    return out


@command("clips_duplicate", "Dán (nhân bản) NHÓM clip tại thời điểm 'at' (clip sớm nhất bắt đầu tại 'at'), giữ khoảng "
         "cách và track (1 lần Hoàn tác). Không đè clip đang có. track_offset = đặt bản sao sang track cùng loại "
         "cách n bậc (Ctrl + kéo clip trên timeline).",
         {"clips": A("mã clip", {"type": "string"}), "at": N("giây trên timeline"),
          "track_offset": N("bậc track, mặc định 0"),
          "mode": S("'' = chồng thì báo lỗi; 'insert' = chèn bản sao, đẩy clip phía sau trên track đích sang phải"),
          "offset_kind": S("chỉ dời track_offset cho clip thuộc loại track này; bỏ trống = mọi clip")},
         ["clips", "at"])
def clips_duplicate(ctx: Ctx, clips, at, track_offset=0, mode=None, offset_kind=None):
    ids = [clips] if isinstance(clips, str) else list(clips)
    clips = list(dict.fromkeys(P.linked_video_id(ctx.p, c) for c in ids))   # nhân bản cả cặp hình + tiếng
    pairs = _clips(ctx, clips)
    earliest = min(float(c["start"]) for _, c in pairs)
    shift = max(0.0, float(at)) - earliest
    k = int(track_offset or 0)
    if k:
        moved = []
        for tr, c in pairs:
            same = [t for t in ctx.p["tracks"] if t["kind"] == tr["kind"]]
            j = same.index(tr) + (k if (not offset_kind or tr["kind"] == offset_kind) else 0)
            if not 0 <= j < len(same):
                raise RuntimeError(f"Không có track {tr['kind']} để đặt bản sao của {c['id']} cách {k:+d} bậc")
            moved.append((same[j], c))
        pairs = moved
    if (mode or "").strip().lower() == "insert":                 # chèn: dọn đủ chỗ cho cả khối trên từng track đích
        blocks: dict[int, list] = {}
        for tr, c in pairs:
            blocks.setdefault(id(tr), [tr, []])[1].append(c)
        for tr, cs in blocks.values():
            if tr.get("locked"):
                raise RuntimeError(f"Track {tr['id']} đang khóa")
            a = min(float(c["start"]) for c in cs) + shift
            b = max(P.clip_end(c) for c in cs) + shift
            _make_room(ctx, tr, a, b)
    new = []
    for tr, c in pairs:
        if tr.get("locked"):
            raise RuntimeError(f"Track {tr['id']} đang khóa")
        n = P.deep(c)
        n["id"] = P.next_id(ctx.p, "c")
        n["start"] = round(float(c["start"]) + shift, 4)
        hit = _free(tr, n["start"], P.clip_end(n))
        if hit is not None:
            raise RuntimeError(f"Dán tại {_r(at)} s bị chồng lên {hit['id']} trên {tr['id']} — dời đầu phát tới chỗ trống")
        tr["clips"].append(n)
        new.append((tr, n))
    for tr, _ in new:
        P.sort_track(tr)
    ctx.label = f"Dán {len(new)} clip"
    return {"pasted": [n["id"] for _, n in new], "at": _r(float(at)), "track_offset": k}
