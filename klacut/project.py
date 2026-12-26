"""Mo hinh du lieu du an (JSON thuan) va cac ham tien ich thao tac tren no."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

VERSION = 1

DEFAULT_CAPTION_STYLE = {
    "mode": "word",            # word = to mau tung tu, plain = ca dong
    "font": "Arial",           # Arial/Segoe UI deu co dau tieng Viet tren Windows
    "size": 66,
    "bold": True,
    "color": "#FFFFFF",
    "highlight": "#FFD400",
    "outline_color": "#000000",
    "outline": 5,
    "shadow": 0,
    "position": "bottom",      # bottom | center | top
    "margin_v": 340,           # chua cho cho giao dien TikTok/Reels (an toan)
    "max_words": 4,
    "uppercase": False,
    "effect": "highlight",     # highlight | pop | reveal (gõ chữ) | fade | slide
    "box": False, "box_color": "#000000", "box_opacity": 0.6,
    "emphasis": [], "emphasis_color": "#FF4D4D", "emphasis_scale": 125, "emphasis_numbers": False,
}

CLIP_DEFAULTS = {
    "speed": 1.0, "volume": 1.0, "fade_in": 0.0, "fade_out": 0.0,
    "fit": "cover", "focus_x": 0.5, "focus_y": 0.5, "zoom": 1.0,
    "mute": False, "role": None, "name": "",
}
CLIP_SETTABLE = set(CLIP_DEFAULTS) | {"start", "pip", "src_in", "src_out"}


def new_project(name: str = "Untitled", width: int = 1080, height: int = 1920, fps: int = 30) -> dict:
    return {
        "version": VERSION, "revision": 0, "name": name,
        "settings": {"width": width, "height": height, "fps": fps, "loudness": -14.0,
                     "duck": True, "duck_amount": 0.25},
        "media": {},
        "tracks": [
            {"id": "V1", "kind": "video", "name": "VIDEO", "clips": []},
            {"id": "A1", "kind": "audio", "name": ROLE_NAME["orig"], "role": "orig", "clips": []},
            {"id": "A2", "kind": "audio", "name": ROLE_NAME["voice"], "role": "voice", "clips": []},
            {"id": "A3", "kind": "audio", "name": ROLE_NAME["sfx"], "role": "sfx", "clips": []},
            {"id": "A4", "kind": "audio", "name": ROLE_NAME["music"], "role": "music", "clips": []},
            {"id": "T1", "kind": "text", "name": "TEXT", "clips": []},
        ],
        "captions": {"style": dict(DEFAULT_CAPTION_STYLE), "items": []},
        "markers": [],
        "meta": {},
        "track_layout": TRACK_LAYOUT,
    }


# ============================================================ BỐ CỤC TRACK MỚI (24/11/2026)
# Nhóm AUDIO dưới nhóm VIDEO, mỗi track âm thanh có VAI TRÒ:
#   A1 orig  = âm thanh gốc của video (clip tiếng LIÊN KẾT với clip hình)
#   A2 voice = giọng đọc (ElevenLabs / TTS / lồng tiếng)   A3 sfx = SFX   A4 music = nhạc nền
# Mọi chỗ đặt âm thanh tìm track THEO VAI TRÒ (không ghi cứng "A1").
TRACK_LAYOUT = 2
LINK_PREFIX = "au"         # mã clip tiếng LIÊN KẾT (au1, au2…): dãy riêng -> mã clip hình c1, c2… không bị lệch
AUDIO_ROLES = ("orig", "voice", "sfx", "music")
ROLE_NAME = {"orig": "AUDIO", "voice": "GIỌNG ĐỌC", "sfx": "SFX", "music": "NHẠC NỀN"}
CLIP_ROLE_TO_TRACK = {"main": "orig", "voice": "voice", "sfx": "sfx", "music": "music"}


def _mixed_old_track(t: dict) -> bool:
    """Track mặc định CŨ 'Nhạc nền / Giọng' (giọng + nhạc chung 1 track)."""
    n = (t.get("name") or "").lower()
    return t.get("kind") == "audio" and "nhạc" in n and "giọng" in n and not t.get("role")


def track_role(t: dict) -> str | None:
    """Vai trò track âm thanh: lấy khóa 'role'; dự án cũ chưa có thì đoán theo tên / cờ / clip bên trong."""
    if t.get("kind") != "audio":
        return None
    r = t.get("role")
    if r in AUDIO_ROLES:
        return r
    if t.get("dub_rid"):
        return "voice"
    if t.get("dub_bed_rid"):
        return "music"
    n = (t.get("name") or "").lower()
    if "âm thanh gốc" in n or n == "audio":
        return "orig"
    if "sfx" in n:
        return "sfx"
    if _mixed_old_track(t):
        return "music"
    if "giọng" in n or "voice" in n or "tts" in n or "lồng tiếng" in n:
        return "voice"
    if "nhạc" in n or "music" in n:
        return "music"
    roles = [CLIP_ROLE_TO_TRACK.get(c.get("role") or "", "music") for c in t.get("clips", [])]
    return max(set(roles), key=roles.count) if roles else "music"


def sync_lock(t: dict) -> bool:
    """Khóa đồng bộ (Sync Lock) kiểu Premiere: track bật thì DỊCH THEO khi chèn / xóa kéo liền / đóng khoảng trống
    trên track HÌNH khác. Mặc định TẮT cho mọi track = chèn / xóa kéo liền chỉ đụng track đích như trước (clip tiếng
    liên kết vẫn luôn đi theo clip hình). Track chữ / phụ đề không có khóa đồng bộ."""
    if t.get("kind") not in ("video", "audio"):
        return False
    return bool(t.get("sync", False))


def source_targets(p: dict) -> dict:
    """Track ĐÍCH (ô mã track nền xanh) cho khung Nguồn: {'video': id | None, 'audio': id | None}.
    Chưa chọn: track hình đầu tiên (V1) và track Âm thanh gốc đầu tiên."""
    want = p.get("targets") or {}
    ids = {t["id"]: t for t in p["tracks"]}
    out = {}
    for kind in ("video", "audio"):
        tid = want.get(kind)
        if tid in ids and ids[tid]["kind"] == kind:
            out[kind] = tid
            continue
        cand = [t for t in p["tracks"] if t["kind"] == kind]
        if kind == "audio":
            cand = [t for t in cand if track_role(t) == "orig"] or cand
        out[kind] = cand[0]["id"] if cand else None
    return out


def _clip_free(tr: dict, a: float, b: float) -> bool:
    return all(not (float(c["start"]) < b - 1e-3 and clip_end(c) > a + 1e-3) for c in tr["clips"])


def add_audio_track(p: dict, role: str, name: str | None = None) -> dict:
    """Thêm track âm thanh vai trò `role`, đặt ĐÚNG NHÓM (sau track cùng vai trò / vai trò đứng trước)."""
    ids = {t["id"] for t in p["tracks"]}
    n = 1
    while f"A{n}" in ids:
        n += 1
    same = [t for t in p["tracks"] if track_role(t) == role]
    t = {"id": f"A{n}", "kind": "audio", "name": name or (ROLE_NAME[role] + (f" {len(same) + 1}" if same else "")),
         "role": role, "clips": []}
    rk = AUDIO_ROLES.index(role)
    pos = None
    for i, x in enumerate(p["tracks"]):
        if x["kind"] == "audio" and AUDIO_ROLES.index(track_role(x)) <= rk:
            pos = i + 1
    if pos is None:
        first_a = next((i for i, x in enumerate(p["tracks"]) if x["kind"] == "audio"), None)
        last_v = max((i for i, x in enumerate(p["tracks"]) if x["kind"] == "video"), default=-1)
        pos = first_a if first_a is not None else last_v + 1
    p["tracks"].insert(pos, t)
    return t


def audio_track(p: dict, role: str, a: float | None = None, b: float | None = None, create: bool = True) -> dict | None:
    """Track âm thanh theo vai trò (không khóa; nếu cho [a, b) thì phải còn trống); thiếu thì tạo đúng nhóm."""
    for t in p["tracks"]:
        if t["kind"] == "audio" and track_role(t) == role and not t.get("locked") and (
                a is None or _clip_free(t, a, b)):
            return t
    return add_audio_track(p, role) if create else None


def linked_video_id(p: dict, cid: str) -> str:
    """Clip tiếng đang LIÊN KẾT -> mã clip hình của nó (thao tác trên tiếng = thao tác trên cả cặp); còn lại giữ nguyên."""
    for t in p["tracks"]:
        if t["kind"] != "audio":
            continue
        for c in t["clips"]:
            if c["id"] == cid and c.get("linked"):
                v = c["linked"]
                if any(o["id"] == v for x in p["tracks"] if x["kind"] == "video" for o in x["clips"]):
                    return v
                return cid
    return cid


def link_partner_id(p: dict, cid: str) -> str | None:
    """Mã clip còn lại của cặp hình – tiếng đang liên kết (None nếu không liên kết)."""
    for t in p["tracks"]:
        for c in t["clips"]:
            if c["id"] == cid:
                return c.get("audio_detached") or c.get("linked") or None
    return None


def needs_layout_migration(p: dict) -> bool:
    return int(p.get("track_layout", 1) or 1) < TRACK_LAYOUT


def migrate_layout(p: dict) -> dict:
    """Dự án CŨ -> bố cục track mới (gọi 1 lần khi mở, đã sao lưu trước):
    - gán vai trò cho track âm thanh; track cũ 'Nhạc nền / Giọng' tách thành GIỌNG ĐỌC (clip role voice) + NHẠC NỀN;
    - đủ 4 vai trò; ĐÁNH SỐ LẠI A1..An theo nhóm (gốc, giọng, SFX, nhạc); tên mặc định cũ -> tên mới;
    - track video / chữ giữ nguyên mã, thứ tự lớp; clip giữ nguyên trong track của nó (không chồng mới).
    Trả về báo cáo {đổi mã, tách track...}. Không đụng clip, thời gian, âm lượng, hiệu ứng."""
    rep: dict = {"renamed": {}, "split_mixed": [], "added_roles": []}
    if not needs_layout_migration(p):
        return rep
    vids = [t for t in p["tracks"] if t["kind"] == "video"]
    texts = [t for t in p["tracks"] if t["kind"] == "text"]
    others = [t for t in p["tracks"] if t["kind"] not in ("video", "audio", "text")]
    auds: list[tuple[int, int, dict]] = []
    for i, t in enumerate(x for x in p["tracks"] if x["kind"] == "audio"):
        if _mixed_old_track(t):
            voice = [c for c in t["clips"] if c.get("role") == "voice"]
            rest = [c for c in t["clips"] if c.get("role") != "voice"]
            tv = {**t, "clips": voice, "role": "voice", "name": ROLE_NAME["voice"]}
            tm = {**t, "clips": rest, "role": "music", "name": ROLE_NAME["music"]}
            rep["split_mixed"].append({"from": t["id"], "voice": len(voice), "music": len(rest)})
            auds += [(AUDIO_ROLES.index("voice"), i, tv), (AUDIO_ROLES.index("music"), i, tm)]
            continue
        r = track_role(t)
        t["role"] = r
        if (t.get("name") or "") in ("Âm thanh gốc", "SFX"):
            t["name"] = ROLE_NAME[r]
        auds.append((AUDIO_ROLES.index(r), i, t))
    have = {x[2]["role"] for x in auds}
    for r in AUDIO_ROLES:
        if r not in have:
            auds.append((AUDIO_ROLES.index(r), 10 ** 6, {"id": "", "kind": "audio", "name": ROLE_NAME[r], "role": r,
                                                          "clips": []}))
            rep["added_roles"].append(r)
    auds.sort(key=lambda x: (x[0], x[1]))
    for k, (_r, _i, t) in enumerate(auds, 1):
        old = t["id"]
        t["id"] = f"A{k}"
        if old and old != t["id"]:
            rep["renamed"][old] = t["id"]
    for t in vids:
        if (t.get("name") or "") == "Video":
            t["name"] = "VIDEO"
    for t in texts:
        if (t.get("name") or "") in ("Chu", "Chữ"):
            t["name"] = "TEXT"
    p["tracks"] = vids + [x[2] for x in auds] + texts + others
    p["track_layout"] = TRACK_LAYOUT
    return rep


def migrate_all(p: dict) -> dict:
    """Dự án cũ -> bố cục mới + tách hình / tiếng, 1 bước (dùng khi mở dự án và khi lệnh gặp bản cũ).
    Cờ TIẾNG của track video cũ (M / S / âm lượng) đã được chuyển vào clip tiếng -> bỏ khỏi track video
    (track VIDEO giờ chỉ còn Khóa + Con mắt). Solo track video cũ không còn nghĩa -> bỏ, ghi vào báo cáo."""
    if not needs_layout_migration(p):
        return {"renamed": {}, "split_mixed": [], "added_roles": [], "av_split": 0, "video_solo_dropped": []}
    for t in p["tracks"]:
        if t["kind"] == "audio":
            t["_orig_id"] = t["id"]
    rep = migrate_layout(p)
    rep["av_split"] = len(ensure_av_split(p, migrating=True))
    # tách tiếng có thể thêm track AUDIO 2… (2 video phát cùng lúc) -> đánh số lại A1..An LẦN CUỐI, theo nhóm.
    # Chỉ đổi mã TRACK (clip tham chiếu nhau bằng mã CLIP, không đổi). Báo cáo: mã gốc -> mã mới.
    rep["renamed"] = {}
    for k, t in enumerate([t for t in p["tracks"] if t["kind"] == "audio"], 1):
        t["id"] = f"A{k}"
        orig = t.pop("_orig_id", None)
        if orig and orig != t["id"]:
            rep["renamed"].setdefault(orig, []).append(t["id"])
    rep["video_solo_dropped"] = []
    for t in p["tracks"]:
        if t["kind"] == "video":
            if t.pop("solo", None):
                rep["video_solo_dropped"].append(t["id"])
            t.pop("mute", None)
            t.pop("volume", None)
    sync_linked_audio(p)
    return rep


def ensure_av_split(p: dict, migrating: bool = False) -> list[str]:
    """TÁCH KÊNH HÌNH / KÊNH TIẾNG: clip video có tiếng, đang BẬT tiếng, chưa tách -> clip tiếng LIÊN KẾT trên track
    AUDIO (cùng nguồn, cùng điểm vào/ra, vị trí, tốc độ, âm lượng, fade); clip hình tắt tiếng (không phát trùng).
    Clip đang tắt tiếng (B-roll, 'Chỉ hình', đã bỏ liên kết) = chỉ hình. Video không có tiếng: không tạo gì.
    Chạy sau MỌI lệnh -> mọi cách đưa video vào timeline đều tách đúng; chạy lại không tạo trùng."""
    if needs_layout_migration(p):
        return []
    made = []
    for tr in [t for t in p["tracks"] if t["kind"] == "video"]:
        for c in tr["clips"]:
            if c.get("kind") in ("text", "mg") or not c.get("media") or "src_in" not in c:
                continue
            if c.get("audio_detached") or c.get("mute"):
                continue
            m = p["media"].get(c["media"]) or {}
            if m.get("kind") != "video" or not m.get("has_audio"):
                continue
            a, b = float(c["start"]), clip_end(c)
            voice = c.get("role") in ("voice", "speech")   # video người nói (AI MC…) -> tiếng lên track GIỌNG ĐỌC
            dst = audio_track(p, "voice" if voice else "orig", a, b)
            n = {"id": next_id(p, LINK_PREFIX), "media": c["media"], "start": a, "src_in": float(c["src_in"]),
                 "src_out": float(c["src_out"]), "speed": float(c.get("speed", 1.0)),
                 "volume": float(c.get("volume", 1.0)), "fade_in": float(c.get("fade_in", 0.0)),
                 "fade_out": float(c.get("fade_out", 0.0)), "mute": False, "role": "main",
                 "name": c.get("name") or m.get("name") or c["id"], "linked": c["id"]}
            if tr.get("mute"):                     # track video cũ đang tắt tiếng (nút M cũ) -> giữ im lặng
                n["mute"] = True
            if migrating and tr.get("hidden"):     # dự án cũ: track video ẩn thì cả tiếng cũng không phát -> giữ y vậy
                n["mute"] = True
            tv = float(tr.get("volume", 1.0))      # âm lượng track video cũ -> gộp vào clip tiếng
            if abs(tv - 1.0) > 1e-4:
                n["volume"] = round(float(n["volume"]) * tv, 4)
            if voice:
                n["role"] = "voice"
            dst["clips"].append(n)
            sort_track(dst)
            c["mute"] = True
            c["audio_detached"] = n["id"]
            made.append(n["id"])
    return made


def clip_duration(c: dict) -> float:
    if c.get("kind") == "text" or "src_in" not in c:
        return float(c.get("duration", 0.0))
    return max(0.0, (float(c["src_out"]) - float(c["src_in"])) / max(float(c.get("speed", 1.0)), 1e-6))


def clip_end(c: dict) -> float:
    return float(c["start"]) + clip_duration(c)


def timeline_duration(p: dict) -> float:
    """Độ dài video = hết clip hình/chữ/phụ đề. Nhạc/SFX dài hơn sẽ bị cắt, không kéo dài video.
    Dự án chỉ có audio thì tính theo audio."""
    has_visual = any(t["kind"] in ("video", "text") and t["clips"] for t in p["tracks"])
    end = 0.0
    for t in p["tracks"]:
        if has_visual and t["kind"] == "audio":
            continue
        for c in t["clips"]:
            end = max(end, clip_end(c))
    for it in p["captions"]["items"]:
        end = max(end, float(it["end"]))
    return end


def get_track(p: dict, tid: str) -> dict:
    for t in p["tracks"]:
        if t["id"] == tid:
            return t
    raise KeyError(f"Không có track '{tid}'. Có: {[t['id'] for t in p['tracks']]}")


def find_clip(p: dict, cid: str) -> tuple[dict, dict]:
    for t in p["tracks"]:
        for c in t["clips"]:
            if c["id"] == cid:
                return t, c
    raise KeyError(f"Không có clip '{cid}'")


def next_id(p: dict, prefix: str) -> str:
    used = {c["id"] for t in p["tracks"] for c in t["clips"]} | set(p["media"]) | {t["id"] for t in p["tracks"]}
    i = 1
    while f"{prefix}{i}" in used:
        i += 1
    return f"{prefix}{i}"


def sort_track(t: dict) -> None:
    t["clips"].sort(key=lambda c: (float(c["start"]), c["id"]))


def sync_linked_audio(p: dict) -> None:
    """Âm thanh gốc đã TÁCH ra track riêng (clip video có 'audio_detached', clip audio có 'linked') luôn đi theo clip
    video: cùng vị trí, cùng điểm vào/ra, tốc độ -> hình và tiếng đồng bộ sau mọi thao tác (di chuyển, chèn đẩy,
    cắt, trim). Clip video bị chia đôi -> tiếng cũng được chia theo. Clip video bị xóa -> tiếng đi kèm bị xóa theo.
    Dự án chưa tách âm thanh: không làm gì."""
    vids = [c for t in p["tracks"] if t["kind"] == "video" for c in t["clips"] if c.get("audio_detached")]
    links = [(t, c) for t in p["tracks"] if t["kind"] == "audio" for c in t["clips"] if c.get("linked")]
    if not vids and not links:
        return
    vid_ids = {c["id"] for t in p["tracks"] if t["kind"] == "video" for c in t["clips"]}
    by_id = {c["id"]: (t, c) for t, c in links}
    for t, c in links:                                   # video gốc đã bị xóa -> xóa tiếng đi kèm
        if c["linked"] not in vid_ids:
            t["clips"].remove(c)
            by_id.pop(c["id"], None)
    used: set[str] = set()
    for v in sorted(vids, key=lambda c: float(c["start"])):
        pair = by_id.get(v["audio_detached"])
        if pair is None:
            continue
        t, a = pair
        if a["id"] in used:                              # clip video vừa bị chia đôi -> tạo tiếng cho phần mới
            n = dict(a)
            n["id"] = next_id(p, LINK_PREFIX)
            t["clips"].append(n)
            by_id[n["id"]] = (t, n)
            v["audio_detached"] = n["id"]
            a = n
        used.add(a["id"])
        a["linked"] = v["id"]
        a["start"], a["src_in"], a["src_out"] = float(v["start"]), float(v["src_in"]), float(v["src_out"])
        a["speed"] = float(v.get("speed", 1.0))
    for t in p["tracks"]:
        if t["kind"] == "audio":
            sort_track(t)


def check_overlaps(p: dict) -> list[str]:
    """Track video dau tien (nen) va track text khong duoc chong clip len nhau."""
    errs = []
    base = next((t for t in p["tracks"] if t["kind"] == "video"), None)
    if base:
        cs = sorted(base["clips"], key=lambda c: c["start"])
        for a, b in zip(cs, cs[1:]):
            if clip_end(a) > float(b["start"]) + 1e-3:
                errs.append(f"{base['id']}: clip {a['id']} chong len {b['id']}")
    return errs


def save_json(path: Path, data: dict) -> None:
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def deep(p: dict) -> dict:
    return copy.deepcopy(p)


def io_range(p: dict) -> tuple[float, float] | None:
    """Vùng xuất In–Out đã đánh dấu trên timeline (giây) hoặc None."""
    r = (p.get("settings") or {}).get("io_range")
    if not r or len(r) != 2:
        return None
    a, b = float(r[0]), float(r[1])
    return (a, b) if b - a > 1e-3 else None


def trim_range(p: dict, a: float, b: float) -> dict:
    """Bản sao dự án chỉ còn khoảng [a, b) trên timeline, dời về 0 — để XUẤT một vùng (In–Out).
    Giữ đủ mọi track (hình, chữ, đồ họa, tiếng), phụ đề, dấu mốc. Clip bị cắt đầu giữ đúng khung nguồn + pha hiệu ứng
    (_phase/_full_d/_anim_s như dựng xem trước theo đoạn); bỏ chuyển cảnh/fade ở mép bị cắt."""
    q = deep(p)
    a, b = max(0.0, float(a)), float(b)
    if b - a <= 1e-3:
        raise ValueError("Vùng xuất phải dài hơn 0")
    fps = int(q["settings"].get("fps") or 30)
    for tr in q["tracks"]:
        keep = []
        for c in tr["clips"]:
            s, e = float(c["start"]), clip_end(c)
            if e <= a + 1e-4 or s >= b - 1e-4:
                continue
            media = "src_in" in c and c.get("kind") not in ("text", "mg")
            sp = float(c.get("speed", 1.0))
            if s < a:
                ph = max(0.0, (round(a * fps) - round(s * fps)) / fps)
                c["_phase"], c["_full_d"], c["_anim_s"] = ph, e - s, s - a
                if media:
                    c["src_in"] = float(c["src_in"]) + ph * sp
                    c["src_out"] = float(c["src_in"]) + (e - a) * sp
                else:
                    c["duration"] = e - a
                c.pop("trans_in", None)
                c["fade_in"] = 0.0
                s = a
            c["start"] = round(s - a, 6)
            if e > b:
                if media:
                    c["src_out"] = float(c["src_in"]) + (b - s) * sp
                else:
                    c["duration"] = b - s
                c["fade_out"] = 0.0
            keep.append(c)
        tr["clips"] = keep
    items = []
    for it in q["captions"].get("items", []):
        s, e = float(it["start"]), float(it["end"])
        if e <= a or s >= b:
            continue
        it["start"], it["end"] = round(max(s, a) - a, 6), round(min(e, b) - a, 6)
        items.append(it)
    q["captions"]["items"] = items
    q["markers"] = [dict(m, time=round(float(m["time"]) - a, 6)) for m in q.get("markers", []) if a <= float(m["time"]) < b]
    q["settings"].pop("io_range", None)
    return q
