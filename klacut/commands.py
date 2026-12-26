"""Bộ lệnh trung tâm. CLI, MCP, agent API và GUI đều gọi cùng các lệnh này.

kind = 'edit'   : sửa dự án -> tạo 1 mục History (Undo được)
kind = 'query'  : chỉ đọc / phân tích
kind = 'action' : làm việc bên ngoài (xuất file, undo/redo...)
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import analysis, media as M, project as P
from .render import PRESETS
from .subtitles import parse_srt, to_srt, words_to_items

REGISTRY: dict[str, "Command"] = {}


def normalize_name(n: str) -> str:
    return n.strip().lower().replace(".", "_").replace(" ", "_").replace("-", "_")


@dataclass
class Ctx:
    sess: Any
    p: dict
    actor: str = "cli"
    label: str = ""

    def media(self, mid: str) -> dict:
        if mid not in self.p["media"]:
            raise KeyError(f"Không có media '{mid}'. Hiện có: {list(self.p['media'])}")
        return self.p["media"][mid]


@dataclass
class Command:
    name: str
    desc: str
    params: dict
    required: list
    kind: str
    func: Callable
    progress: bool = False

    def schema(self) -> dict:
        return {"type": "object", "properties": self.params, "required": self.required}

    def clean(self, args: dict) -> dict:
        out = {}
        for k, v in args.items():
            if k not in self.params:
                raise KeyError(f"Lệnh '{self.name}' không có tham số '{k}'. Có: {list(self.params)}")
            out[k] = _coerce(v, self.params[k].get("type"))
        miss = [r for r in self.required if r not in out]
        if miss:
            raise KeyError(f"Lệnh '{self.name}' thiếu tham số bắt buộc: {miss}")
        return out


def _coerce(v, typ):
    if not isinstance(v, str) or typ in (None, "string"):
        return v
    try:
        if typ == "integer":
            return int(float(v))
        if typ == "number":
            return float(v)
        if typ == "boolean":
            return v.strip().lower() in ("1", "true", "yes", "y", "on", "co")
        if typ in ("array", "object"):
            return json.loads(v)
    except Exception:
        raise ValueError(f"Giá trị '{v}' không hợp lệ cho kiểu {typ}")
    return v


def command(name: str, desc: str, params: dict | None = None, required: list | None = None, kind: str = "edit"):
    def deco(fn):
        REGISTRY[name] = Command(name, desc, params or {}, required or [], kind, fn)
        return fn
    return deco


S = lambda d: {"type": "string", "description": d}
N = lambda d: {"type": "number", "description": d}
I = lambda d: {"type": "integer", "description": d}
B = lambda d: {"type": "boolean", "description": d}
A = lambda d, item=None: {"type": "array", "description": d, "items": item or {"type": "string"}}
O = lambda d: {"type": "object", "description": d}


def _r(x: float) -> float:
    return round(float(x), 3)


def _brief(c: dict) -> dict:
    return {"id": c["id"], "start": _r(c["start"]), "end": _r(P.clip_end(c)), "duration": _r(P.clip_duration(c))}


def _resolve_path(ctx: Ctx, s: str, default_dir: str = "") -> Path:
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = ctx.sess.dir / (default_dir or "") / p
    return p


# =================================================================== QUERY
@command("project_show", "Tóm tắt dự án: cài đặt, số media/clip, độ dài, revision, bài học đã ghi.", kind="query")
def project_show(ctx: Ctx):
    p = ctx.p
    return {"name": p["name"], "revision": p["revision"], "settings": p["settings"],
            "duration": _r(P.timeline_duration(p)), "media_count": len(p["media"]),
            "tracks": [{"id": t["id"], "kind": t["kind"], "clips": len(t["clips"])} for t in p["tracks"]],
            "captions": len(p["captions"]["items"]), "caption_style": p["captions"]["style"],
            "markers": p["markers"], "directory": str(ctx.sess.dir),
            "lessons": (ctx.sess.dir / "lessons.md").read_text(encoding="utf-8")[-2000:]
            if (ctx.sess.dir / "lessons.md").exists() else ""}


@command("media_list", "Liệt kê media đã import (id, tên, loại, thời lượng, kích thước, có âm thanh).", kind="query")
def media_list(ctx: Ctx):
    return {"media": [{"id": k, **{x: v[x] for x in ("name", "kind", "duration", "width", "height", "fps", "has_audio")}}
                      for k, v in ctx.p["media"].items()]}


@command("timeline_show", "Xem toàn bộ timeline: từng track và clip (id, media, start/end, nguồn, tốc độ...).", kind="query")
def timeline_show(ctx: Ctx):
    p = ctx.p
    tracks = []
    for t in p["tracks"]:
        cl = []
        for c in sorted(t["clips"], key=lambda c: c["start"]):
            if t["kind"] == "text":
                cl.append({"id": c["id"], "start": _r(c["start"]), "end": _r(P.clip_end(c)), "text": c["text"]})
            else:
                d = {"id": c["id"], "media": c["media"], "name": p["media"].get(c["media"], {}).get("name"),
                     "start": _r(c["start"]), "end": _r(P.clip_end(c)), "src_in": _r(c["src_in"]),
                     "src_out": _r(c["src_out"]), "speed": c.get("speed", 1.0), "fit": c.get("fit"),
                     "volume": c.get("volume", 1.0), "role": c.get("role")}
                cl.append(d)
        tracks.append({"id": t["id"], "kind": t["kind"], "clips": cl})
    return {"revision": p["revision"], "duration": _r(P.timeline_duration(p)), "tracks": tracks,
            "captions": [{"start": i["start"], "end": i["end"], "text": i["text"]} for i in p["captions"]["items"][:200]],
            "caption_count": len(p["captions"]["items"])}


@command("history_list", "Xem lịch sử các thay đổi (ai làm, làm gì) và có Undo/Redo được không.", kind="query")
def history_list(ctx: Ctx):
    return ctx.sess.history()


@command("analyze_silence", "Tìm đoạn im lặng trong media (để cắt bỏ khoảng chết).",
         {"media": S("mã media (vd. m1)"), "noise_db": N("ngưỡng im lặng dB, mặc định -35"),
          "min_silence": N("độ dài im lặng tối thiểu (giây), mặc định 0.4"),
          "start": N("bắt đầu (giây)"), "end": N("kết thúc (giây)")}, ["media"], "query")
def analyze_silence(ctx, media, noise_db=-35.0, min_silence=0.4, start=0.0, end=None):
    m = ctx.media(media)
    end = end if end is not None else m["duration"]
    s = analysis.silences(m["path"], start, end, noise_db, min_silence)
    return {"silences": s, "count": len(s), "total_silence": _r(sum(x["end"] - x["start"] for x in s))}


@command("analyze_scenes", "Tìm các điểm chuyển cảnh trong video.",
         {"media": S("mã media (vd. m1)"), "threshold": N("0.1-0.6, mặc định 0.3")}, ["media"], "query")
def analyze_scenes(ctx, media, threshold=0.3):
    m = ctx.media(media)
    t = analysis.scenes(m["path"], threshold, 0.0, m["duration"])
    return {"cuts": t[:300], "count": len(t)}


RALLY_PARAMS = {
    "media": S("mã media (video có tiếng cầu chạm vợt)"),
    "sensitivity": N("độ nhạy phát hiện tiếng cầu (tỷ lệ so với tiếng nền), mặc định 4. Giảm nếu bỏ sót, tăng nếu nhiều tiếng ồn"),
    "min_hits": I("số cú đánh tối thiểu để tính là 1 pha cầu, mặc định 4"),
    "max_gap": N("khoảng cách tối đa giữa 2 cú đánh trong cùng 1 pha (giây), mặc định 2.8"),
    "pre": N("thêm trước cú đánh đầu (giây), mặc định 1.0"),
    "post": N("thêm sau cú đánh cuối (giây), mặc định 1.5"),
    "start": N("chỉ phân tích từ giây này"), "end": N("... đến giây này"),
}


@command("analyze_rallies", "Phát hiện các pha cầu (rally) từ tiếng cầu chạm vợt + chuyển động. Không sửa dự án. "
         "Trả về danh sách đoạn {start,end,hits,score}.", RALLY_PARAMS, ["media"], "query")
def analyze_rallies(ctx, media, sensitivity=4.0, min_hits=4, max_gap=2.8, pre=1.0, post=1.5, start=0.0, end=None):
    m = ctx.media(media)
    return analysis.find_rallies(m["path"], start=start, end=end, duration=m["duration"], sensitivity=sensitivity,
                                 max_gap=max_gap, min_hits=min_hits, pre=pre, post=post)


@command("contact_sheet", "Tạo ảnh lưới (contact sheet) các khung hình để nhìn tổng quan 1 video. Trả về đường dẫn ảnh.",
         {"media": S("mã media (vd. m1)"), "count": I("số khung, mặc định 12"), "start": N("giây bắt đầu"),
          "end": N("giây kết thúc"), "cols": I("số cột, mặc định 4")}, ["media"], "query")
def contact_sheet(ctx, media, count=12, start=0.0, end=None, cols=4):
    m = ctx.media(media)
    out = ctx.sess.assets / "sheets"
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{media}_{int(start)}_{int(end or m['duration'])}_{count}.jpg"
    return analysis.contact_sheet(m["path"], str(f), count, start, end, m["duration"], cols)


@command("frame_grab", "Lưu 1 khung hình tại thời điểm t của media thành ảnh JPG.",
         {"media": S("mã media (vd. m1)"), "time": N("giay")}, ["media", "time"], "query")
def frame_grab(ctx, media, time):
    m = ctx.media(media)
    out = ctx.sess.assets / "frames"
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{media}_{int(time * 100)}.jpg"
    analysis.frame_grab(m["path"], time, str(f))
    return {"path": str(f)}


@command("vision_describe", "Nhờ mô hình AI (API key riêng) mô tả/nhận xét 1 hoặc nhiều ảnh (vd. contact sheet).",
         {"images": A("đường dẫn ảnh"), "question": S("câu hỏi / yêu cầu cho AI nhìn ảnh")}, ["images", "question"], "query")
def vision_describe(ctx, images, question):
    from .ai_hub import cost
    from .llm import LLM
    llm = LLM.from_config()
    task = cost.llm_task(llm.provider, llm.model, "Hỏi AI về ảnh: " + str(question)[:80],
                         f"{len(images)} ảnh + câu hỏi", chars=len(str(question)), images=len(images))
    with cost.ensure(task):
        return {"answer": llm.vision(question, [str(_resolve_path(ctx, i)) for i in images])}


# =================================================================== MEDIA / TRACK
@command("media_import", "Import file video/audio/ảnh vào dự án. Dùng 'path' (1 file) hoặc 'paths' (nhiều file).",
         {"path": S("đường dẫn file"), "paths": A("nhiều đường dẫn"),
          "skip_errors": B("file lỗi thì bỏ qua và báo trong 'errors' (mặc định: dừng cả lô)")}, [], "edit")
def media_import(ctx: Ctx, path=None, paths=None, skip_errors=False):
    files = ([path] if path else []) + list(paths or [])
    if not files:
        raise KeyError("Cần 'path' hoặc 'paths'")
    done, errors = [], []
    for f in files:
        try:
            info = M.probe(f)
        except Exception as e:
            if not skip_errors:
                raise
            errors.append({"path": str(f), "error": str(e)[:300]})
            continue
        ex = next((k for k, v in ctx.p["media"].items() if v["path"] == info["path"]), None)
        if ex:
            done.append({"id": ex, "name": info["name"], "note": "đã có sẵn"})
            continue
        mid = P.next_id(ctx.p, "m")
        ctx.p["media"][mid] = info
        done.append({"id": mid, "name": info["name"], "kind": info["kind"], "duration": _r(info["duration"]),
                     "size": f"{info['width']}x{info['height']}", "has_audio": info["has_audio"]})
    if not done:
        raise RuntimeError("Không nhập được file nào: " + "; ".join(f"{e['path']}: {e['error']}" for e in errors))
    ctx.label = f"Import {len(done)} media"
    return {"imported": done, "errors": errors}


@command("media_remove", "Gỡ media khỏi dự án (lỗi nếu còn clip đang dùng).", {"media": S("mã media (vd. m1)")}, ["media"])
def media_remove(ctx: Ctx, media):
    ctx.media(media)
    used = [c["id"] for t in ctx.p["tracks"] for c in t["clips"] if c.get("media") == media]
    if used:
        raise RuntimeError(f"Media đang được dùng bởi clip {used}. Hãy xóa clip trước.")
    del ctx.p["media"][media]
    ctx.label = f"Gỡ media {media}"
    return {"removed": media}


@command("track_add", "Thêm track mới (video = lớp phụ/B-roll/PIP; audio; text). Audio đặt ĐÚNG NHÓM theo vai trò: "
         "orig (âm thanh gốc) | voice (giọng đọc) | sfx | music (nhạc nền, mặc định).",
         {"kind": {"type": "string", "enum": ["video", "audio", "text"], "description": "loại track"},
          "id": S("id tùy chọn"), "name": S("tên hiển thị"),
          "role": {"type": "string", "enum": list(P.AUDIO_ROLES), "description": "vai trò track audio"}}, ["kind"])
def track_add(ctx: Ctx, kind, id=None, name=None, role=None):
    if kind == "audio" and not id:
        t = P.add_audio_track(ctx.p, role if role in P.AUDIO_ROLES else "music", name)
        ctx.label = f"Thêm track {t['id']} ({t['name']})"
        return {"id": t["id"], "role": t["role"]}
    pre = {"video": "V", "audio": "A", "text": "T"}[kind]
    tid = id
    if not tid:
        i = 1
        while any(t["id"] == f"{pre}{i}" for t in ctx.p["tracks"]):
            i += 1
        tid = f"{pre}{i}"
    if any(t["id"] == tid for t in ctx.p["tracks"]):
        raise RuntimeError(f"Track {tid} đã tồn tại")
    ctx.p["tracks"].append({"id": tid, "kind": kind, "name": name or tid, "clips": []})
    ctx.label = f"Thêm track {tid}"
    return {"id": tid}


@command("track_remove", "Xóa track (và mọi clip trên đó).", {"track": S("track id")}, ["track"])
def track_remove(ctx: Ctx, track):
    t = P.get_track(ctx.p, track)
    if track in ("V1",):
        raise RuntimeError("Không xóa được track nền V1")
    ctx.p["tracks"].remove(t)
    ctx.label = f"Xóa track {track}"
    return {"removed": track, "clips_removed": len(t["clips"])}


# =================================================================== CLIPS
def _default_track(ctx: Ctx, kind: str, role: str | None = None) -> dict:
    """Track mặc định: hình -> V1; âm thanh -> THEO VAI TRÒ (24/11: giọng -> GIỌNG ĐỌC, sfx -> SFX, tiếng gốc ->
    AUDIO, còn lại -> NHẠC NỀN), không còn 'track audio đầu tiên'."""
    if kind != "audio":
        return next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    return P.audio_track(ctx.p, P.CLIP_ROLE_TO_TRACK.get(role or "music", "music"))


def _add_clip(ctx: Ctx, media, track=None, start=None, src_in=None, src_out=None, speed=1.0, volume=1.0,
              fit=None, focus_x=0.5, focus_y=0.5, zoom=1.0, role=None, mute=None, name="", pip=None,
              fade_in=0.0, fade_out=0.0) -> dict:
    m = ctx.media(media)
    tr = P.get_track(ctx.p, track) if track else _default_track(ctx, m["kind"], role)
    if tr["kind"] == "text":
        raise RuntimeError("Track chữ chỉ nhận chữ (dùng text_add)")
    if m["kind"] == "audio" and tr["kind"] != "audio":
        raise RuntimeError("Media âm thanh chỉ đặt được lên track audio (A1...)")
    if m["kind"] != "audio" and tr["kind"] == "audio":
        raise RuntimeError("Video/ảnh đặt lên track video (V1...). Âm thanh của video tự động đi theo clip.")
    a = float(src_in) if src_in is not None else 0.0
    b = float(src_out) if src_out is not None else float(m["duration"])
    if m["kind"] != "image" and (a < -1e-6 or b > m["duration"] + 0.05 or b <= a):
        raise RuntimeError(f"Khoảng nguồn không hợp lệ [{a}, {b}] (media dài {_r(m['duration'])}s)")
    if start is None:
        start = max((P.clip_end(c) for c in tr["clips"]), default=0.0)
    is_overlay = tr["kind"] == "video" and tr is not next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    c = {"id": P.next_id(ctx.p, "c"), "media": media, "start": float(start), "src_in": a, "src_out": b,
         **{k: v for k, v in P.CLIP_DEFAULTS.items()}}
    c.update(speed=float(speed), volume=float(volume), focus_x=float(focus_x), focus_y=float(focus_y),
             zoom=float(zoom), fade_in=float(fade_in), fade_out=float(fade_out), name=name or m["name"])
    c["fit"] = fit or ("cover" if not is_overlay else "cover")
    c["role"] = role or ("music" if tr["kind"] == "audio" else ("sfx" if is_overlay else "main"))
    c["mute"] = bool(mute) if mute is not None else is_overlay
    if pip:
        c["pip"] = pip
    tr["clips"].append(c)
    P.sort_track(tr)
    return c


_CLIP_PARAMS = {
    "media": S("mã media (vd. m1)"), "track": S("mã track (mặc định: V1 cho video/ảnh, A1 cho audio)"),
    "start": N("vị trí trên timeline (giây); mặc định = cuối track"),
    "src_in": N("điểm vào trong file nguồn (giây)"), "src_out": N("điểm ra trong file nguồn (giây)"),
    "speed": N("tốc độ (0.25-4), mặc định 1"), "volume": N("âm lượng 0-4, mặc định 1"),
    "fit": {"type": "string", "enum": ["cover", "contain", "blur"],
            "description": "cover=phóng đầy khung + cắt; contain=lót đen; blur=nền mờ + giữ nguyên hình (hợp video ngang -> dọc)"},
    "focus_x": N("0-1: cắt lệch trái/phải khi fit=cover (0.5 = giữa)"), "focus_y": N("0-1: cắt lệch trên/dưới"),
    "zoom": N(">=1: phóng to thêm"), "role": {"type": "string", "enum": ["main", "voice", "music", "sfx"],
                                              "description": "vai trò âm thanh (nhạc sẽ bị hạ xuống khi có tiếng nói)"},
    "mute": B("tắt tiếng clip"), "name": S("tên"),
    "pip": O("hình trong hình trên track video phụ: {x:0-1,y:0-1,scale:0-1} (tâm, tỷ lệ theo khung)"),
    "fade_in": N("giay"), "fade_out": N("giay"),
}


@command("clip_add", "Đặt 1 clip lên timeline (lấy đoạn [src_in,src_out] của media).", _CLIP_PARAMS, ["media"])
def clip_add(ctx: Ctx, media, **kw):
    c = _add_clip(ctx, media, **kw)
    ctx.label = f"Thêm clip {c['id']}"
    return _brief(c)


@command("recording_add", "Nhập video vừa quay và nối vào cuối Timeline.",
         {"path": S("Đường dẫn bản ghi MP4")}, ["path"])
def recording_add(ctx: Ctx, path):
    imported = media_import(ctx, path=path)
    media = imported["imported"][0]["id"]
    result = clip_add(ctx, media=media, start=P.timeline_duration(ctx.p), fit="contain")
    ctx.label = "Đưa bản quay vào Timeline"
    return result


@command("clip_split", "Cắt đôi clip tại vị trí 'at' (giây trên timeline).",
         {"clip": S("mã clip (vd. c1)"), "at": N("giây trên timeline")}, ["clip", "at"])
def clip_split(ctx: Ctx, clip, at):
    clip = P.linked_video_id(ctx.p, clip)        # cắt clip tiếng đang liên kết = cắt cả cặp hình + tiếng
    tr, c = P.find_clip(ctx.p, clip)
    at = float(at)
    if not (float(c["start"]) + 0.02 < at < P.clip_end(c) - 0.02):
        raise RuntimeError(f"Điểm cắt {at} phải nằm trong clip [{_r(c['start'])}, {_r(P.clip_end(c))}]")
    if c.get("kind") in ("text", "mg", "text3d", "stk"):
        raise RuntimeError("Không cắt clip chữ/motion graphics")
    cut = float(c["src_in"]) + (at - float(c["start"])) * float(c.get("speed", 1.0))
    n = P.deep(c)
    n["id"] = P.next_id(ctx.p, "c")
    n.pop("trans_in", None)                      # phần sau không lặp lại chuyển cảnh của clip gốc
    n["start"], n["src_in"], n["fade_in"] = at, cut, 0.0
    c["src_out"], c["fade_out"] = cut, 0.0
    tr["clips"].append(n)
    P.sort_track(tr)
    ctx.label = f"Cắt {clip} tại {_r(at)}s"
    return {"left": _brief(c), "right": _brief(n)}


@command("clip_trim", "Đổi điểm vào/ra của clip trong file nguồn (vị trí bắt đầu trên timeline giữ nguyên).",
         {"clip": S("mã clip (vd. c1)"), "src_in": N("điểm vào mới"), "src_out": N("điểm ra mới")}, ["clip"])
def clip_trim(ctx: Ctx, clip, src_in=None, src_out=None):
    clip = P.linked_video_id(ctx.p, clip)        # cùng nguồn, cùng điểm vào/ra -> trim cả cặp
    _, c = P.find_clip(ctx.p, clip)
    m = ctx.media(c["media"])
    a = float(src_in) if src_in is not None else c["src_in"]
    b = float(src_out) if src_out is not None else c["src_out"]
    if b <= a or a < -1e-6 or (m["kind"] != "image" and b > m["duration"] + 0.05):
        raise RuntimeError(f"Khoảng nguồn không hợp lệ [{a},{b}]")
    c["src_in"], c["src_out"] = a, b
    ctx.label = f"Trim {clip}"
    return _brief(c)


@command("clip_move", "Dịch clip tới vị trí mới (giây), có thể sang track khác cùng loại.",
         {"clip": S("mã clip (vd. c1)"), "start": N("giây trên timeline"), "track": S("track đích")}, ["clip", "start"])
def clip_move(ctx: Ctx, clip, start, track=None):
    v = P.linked_video_id(ctx.p, clip)
    if v != clip:                                # dời clip tiếng liên kết = dời cả cặp (giữ track hình)
        clip, track = v, None
    tr, c = P.find_clip(ctx.p, clip)
    c["start"] = max(0.0, float(start))
    if track and track != tr["id"]:
        dst = P.get_track(ctx.p, track)
        if dst["kind"] != tr["kind"]:
            raise RuntimeError("Chỉ chuyển được sang track cùng loại")
        tr["clips"].remove(c)
        dst["clips"].append(c)
        P.sort_track(dst)
    else:
        P.sort_track(tr)
    ctx.label = f"Dịch {clip}"
    return _brief(c)


def _sync_tracks(ctx: Ctx, src: list[dict]) -> list[dict]:
    """Track dịch theo (Sync Lock) khi sửa kéo liền trên track HÌNH `src`: không khóa, bật khóa đồng bộ, khác `src`."""
    if not any(t["kind"] == "video" for t in src):
        return []
    ids = {id(t) for t in src}
    return [t for t in ctx.p["tracks"] if id(t) not in ids and not t.get("locked") and P.sync_lock(t)]


def _free_clips(p: dict, tr: dict) -> list[dict]:
    """Clip tự do trên track (bỏ clip tiếng LIÊN KẾT: luôn đi theo clip hình của nó qua sync_linked_audio)."""
    vids = {c["id"] for t in p["tracks"] if t["kind"] == "video" for c in t["clips"]}
    return [c for c in tr["clips"] if not (c.get("linked") and c["linked"] in vids)]


def sync_shift_insert(ctx: Ctx, src: list[dict], t: float, length: float) -> list[str]:
    """CHÈN dài `length` tại t trên track hình: track bật Sync Lock dời các clip bắt đầu từ t sang phải (clip vắt qua t
    giữ nguyên, như chế độ đồng bộ cũ)."""
    moved = []
    for tr in _sync_tracks(ctx, src):
        for c in _free_clips(ctx.p, tr):
            if float(c["start"]) >= t - 0.02:
                c["start"] = float(c["start"]) + length
                moved.append(c["id"])
        P.sort_track(tr)
    return moved


def sync_shift_ripple(ctx: Ctx, src: dict, a: float, b: float) -> tuple[list[str], list[str]]:
    """XÓA KÉO LIỀN / ĐÓNG KHOẢNG TRỐNG đoạn [a, b) trên track hình: track bật Sync Lock kéo các clip từ b trở đi
    sang trái (b - a). Track có clip nằm trong [a, b) thì KHÔNG kéo (tránh chồng / mất nội dung) -> trả về để báo."""
    moved, skipped = [], []
    d = b - a
    if d <= 1e-6:
        return moved, skipped
    for tr in _sync_tracks(ctx, [src]):
        free = _free_clips(ctx.p, tr)
        if any(float(c["start"]) < b - 0.02 and P.clip_end(c) > a + 0.02 for c in free):
            skipped.append(tr["id"])
            continue
        for c in free:
            if float(c["start"]) >= b - 0.02:
                c["start"] = round(max(0.0, float(c["start"]) - d), 4)
                moved.append(c["id"])
        P.sort_track(tr)
    return moved, skipped


def sync_shift_gaps(ctx: Ctx, src: dict, cuts: list[tuple[float, float]]) -> tuple[list[str], list[str]]:
    """ĐÓNG NHIỀU khoảng trống [a, b) cùng lúc trên track hình: track bật Sync Lock lùi mỗi clip đúng tổng độ dài các
    đoạn bị đóng nằm trước nó. Track có clip nằm (dù chỉ một phần) trong đoạn bị đóng thì KHÔNG đụng (không chồng,
    không lệch nội dung) -> trả về để báo. Clip tiếng liên kết tự theo clip hình (sync_linked_audio)."""
    moved, skipped = [], []
    cuts = [(a, b) for a, b in cuts if b - a > 1e-6]
    if not cuts:
        return moved, skipped
    for tr in _sync_tracks(ctx, [src]):
        free = _free_clips(ctx.p, tr)
        if any(float(c["start"]) < b - 0.02 and P.clip_end(c) > a + 0.02 for c in free for a, b in cuts):
            skipped.append(tr["id"])
            continue
        for c in free:
            s = float(c["start"])
            sh = sum(b - a for a, b in cuts if b <= s + 0.02)
            if sh > 1e-9:
                c["start"] = round(max(0.0, s - sh), 4)
                moved.append(c["id"])
        P.sort_track(tr)
    return moved, skipped


@command("clip_delete", "Xóa clip (ripple=true: kéo các clip phía sau lại cho khít).",
         {"clip": S("mã clip (vd. c1)"), "ripple": B("kéo liền mạch, mặc định false")}, ["clip"])
def clip_delete(ctx: Ctx, clip, ripple=False):
    partner = P.link_partner_id(ctx.p, clip)
    if partner and P.linked_video_id(ctx.p, clip) != clip:
        clip, partner = P.linked_video_id(ctx.p, clip), clip      # xóa theo clip hình (ripple tính trên track hình)
    tr, c = P.find_clip(ctx.p, clip)
    d, s = P.clip_duration(c), float(c["start"])
    tr["clips"].remove(c)
    if partner:                                  # xóa clip đang liên kết: xóa cả hình và tiếng
        for t in ctx.p["tracks"]:
            t["clips"] = [o for o in t["clips"] if o["id"] != partner]
    out = {"deleted": clip, "ripple": bool(ripple)}
    if ripple:
        for o in tr["clips"]:
            if float(o["start"]) >= s:
                o["start"] = max(0.0, float(o["start"]) - d)
        moved, skipped = sync_shift_ripple(ctx, tr, s, s + d)        # track bật Sync Lock kéo theo
        if moved or skipped:
            out.update(sync_moved=moved, sync_skipped=skipped)
    ctx.label = f"Xóa {clip}"
    return out


@command("clip_set", "Đổi thuộc tính clip: tốc độ, âm lượng, fit, focus, zoom, fade, mute, role, pip.",
         {"clip": S("mã clip (vd. c1)"), **{k: _CLIP_PARAMS[k] for k in ("speed", "volume", "fit", "focus_x", "focus_y", "zoom",
                                                                  "fade_in", "fade_out", "mute", "role", "name", "pip")}},
         ["clip"])
def clip_set(ctx: Ctx, clip, **kw):
    _, c = P.find_clip(ctx.p, clip)
    if c.get("audio_detached") and any(kw.get(k) is not None for k in ("mute", "volume")):
        # hình đã tách tiếng: tắt/bật tiếng, âm lượng áp cho CLIP TIẾNG liên kết (clip hình luôn im, không phát trùng)
        pid = c["audio_detached"]
        if any(o["id"] == pid for t in ctx.p["tracks"] for o in t["clips"]):
            _, a = P.find_clip(ctx.p, pid)
            for k in ("mute", "volume"):
                if kw.get(k) is not None:
                    a[k] = kw.pop(k)
    elif c.get("linked") and kw.get("speed") is not None:
        _, c = P.find_clip(ctx.p, P.linked_video_id(ctx.p, clip))   # tốc độ đổi trên cả cặp (qua clip hình)
    if "speed" in kw and not (0.1 <= float(kw["speed"]) <= 8):
        raise RuntimeError("speed phải trong khoảng 0.1-8")
    c.update({k: v for k, v in kw.items() if v is not None})
    ctx.label = f"Sửa {clip}: {', '.join(kw)}"
    return _brief(c)


@command("clips_fit", "Đặt khung hình cho nhiều clip hình/ảnh (giữ tỷ lệ, không méo): contain = vừa khung, giữ toàn "
         "bộ hình, phần thừa có viền; cover = lấp đầy khung, cắt mép. Video khác độ phân giải sequence được phóng to / "
         "thu nhỏ cho vừa (như Scale to Frame Size của Premiere). 1 bước hoàn tác.",
         {"clips": A("mã clip", S("mã clip")), "fit": {"type": "string", "enum": ["contain", "cover"]}}, ["clips", "fit"])
def clips_fit(ctx: Ctx, clips, fit):
    if fit not in ("contain", "cover"):
        raise RuntimeError("fit phải là contain hoặc cover")
    done, skipped = [], []
    for cid in dict.fromkeys(clips):
        _, c = P.find_clip(ctx.p, cid)
        m = ctx.p["media"].get(c.get("media") or "", {})
        if m.get("kind") not in ("video", "image") or c.get("pip"):
            skipped.append(cid)                        # chữ / âm thanh / hình trong hình: không có khung để lấp
            continue
        c["fit"] = fit
        if fit == "contain":
            c["zoom"] = 1.0                            # contain không phóng thêm; về giữa
        done.append(cid)
    if not done:
        raise RuntimeError("Không có clip hình / ảnh nào để đổi khung (bỏ qua chữ, âm thanh, hình trong hình).")
    ctx.label = ("Vừa khung" if fit == "contain" else "Lấp đầy khung") + f" ({len(done)} clip)"
    return {"fit": fit, "clips": done, "skipped": skipped}


@command("track_close_gaps", "Dọn hết khoảng trống giữa các clip trên 1 track (liền mạch từ đầu).",
         {"track": S("track id")}, ["track"])
def track_close_gaps(ctx: Ctx, track):
    tr = P.get_track(ctx.p, track)
    t = 0.0
    for c in sorted(tr["clips"], key=lambda c: c["start"]):
        c["start"] = t
        t = P.clip_end(c)
    ctx.label = f"Dọn khoảng trống {track}"
    return {"duration": _r(t)}


@command("timeline_apply", "Chạy nhiều lệnh sửa trong MỘT lần (1 mục History). ops=[{cmd,args}]; "
         "dùng \"@N\" để tham chiếu id vừa tạo ở thao tác thứ N (vd. clip vừa thêm).",
         {"ops": A("danh sách thao tác", {"type": "object", "properties": {"cmd": {"type": "string"}, "args": {"type": "object"}}})},
         ["ops"])
def timeline_apply(ctx: Ctx, ops):
    results = []

    def sub(v):
        if isinstance(v, str) and v.startswith("@") and v[1:].isdigit():
            i = int(v[1:]) - 1
            r = results[i]
            return r.get("id") or (r.get("right") or {}).get("id") or r
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x) for x in v]
        return v

    for i, op in enumerate(ops, 1):
        if isinstance(op, str):
            op = json.loads(op)
        if isinstance(op.get("args"), str):
            op["args"] = json.loads(op["args"] or "{}")
        name = normalize_name(op["cmd"])
        cmd = REGISTRY.get(name)
        if not cmd or cmd.kind != "edit" or name == "timeline_apply":
            raise RuntimeError(f"Thao tác #{i}: lệnh '{op['cmd']}' không dùng được trong timeline_apply")
        sub_ctx = Ctx(ctx.sess, ctx.p, ctx.actor)
        res = cmd.func(sub_ctx, **cmd.clean(sub(op.get("args", {}))))
        results.append(res if isinstance(res, dict) else {"result": res})
    ctx.label = f"timeline_apply ({len(ops)} thao tác)"
    return {"results": results}


# =================================================================== TEXT / CAPTIONS / MISC
_TEXT_PARAMS = {
    "text": S("nội dung chữ"), "start": N("giây bắt đầu"), "duration": N("thời lượng (giây)"),
    "position": {"type": "string", "enum": ["top", "center", "bottom"], "description": "vị trí"},
    "x": N("0-1 TÂM chữ theo chiều ngang (ghi đè position)"), "y": N("0-1 tâm chữ theo chiều dọc"),
    "w": N("0-1 bề rộng hộp chữ (chữ tự xuống dòng); 0 = tự co"), "h": N("0-1 chiều cao hộp chữ; 0 = tự co"),
    "rot": N("góc xoay, độ (chiều kim đồng hồ)"), "scale": N("tỷ lệ %, 100 = gốc"),
    "size": I("cỡ chữ (theo khung rộng 1080), mặc định 72"), "color": S("#RRGGBB"),
    "outline_color": S("#RRGGBB"), "outline": N("độ dày viền"), "font": S("tên font"),
    "bold": B("chữ đậm"), "italic": B("chữ nghiêng"), "opacity": N("độ đục 0-100"),
    "align": {"type": "string", "enum": ["left", "center", "right"], "description": "căn lề trong hộp chữ"},
    "shadow": N("độ lệch bóng đổ (0 = không)"), "shadow_color": S("#RRGGBB bóng"),
    "bg": B("nền sau chữ"), "bg_color": S("#RRGGBB nền"), "bg_opacity": N("độ đục nền 0-100"),
    "bg_pad": N("lề trong của nền"),
    "anim": {"type": "string", "enum": ["none", "fade", "pop"], "description": "hiệu ứng"},
}
_STYLE_KEYS = ("position", "x", "y", "w", "h", "rot", "scale", "size", "color", "outline_color", "outline", "font",
               "bold", "italic", "opacity", "align", "shadow", "shadow_color", "bg", "bg_color", "bg_opacity", "bg_pad")


def _text_style_put(sty: dict, kw: dict) -> None:
    """Ghi các trường kiểu chữ (đã kiểm tra giới hạn). w/h = 0 -> bỏ (tự co)."""
    for k in _STYLE_KEYS:
        v = kw.get(k)
        if v is None:
            continue
        if k in ("x", "y"):
            v = round(max(-0.5, min(1.5, float(v))), 5)
        elif k in ("w", "h"):
            v = round(max(0.0, min(3.0, float(v))), 5)
            if v < 1e-4:
                sty.pop(k, None)
                continue
        elif k == "rot":
            v = round(((float(v) + 180.0) % 360.0) - 180.0, 2)
        elif k == "scale":
            v = round(max(5.0, min(1000.0, float(v))), 2)
        elif k == "size":
            v = int(max(6, min(600, round(float(v)))))
        elif k in ("opacity", "bg_opacity"):
            v = int(max(0, min(100, round(float(v)))))
        elif k == "align" and v not in ("left", "center", "right"):
            raise RuntimeError("align phải là left | center | right")
        elif k in ("bold", "italic", "bg"):
            v = bool(v)
        sty[k] = v


def _text_track(ctx: Ctx, track: str | None = None) -> dict:
    if track:
        tr = P.get_track(ctx.p, track)
        if tr["kind"] != "text":
            raise RuntimeError(f"{track} không phải track TEXT")
        return tr
    tr = next((t for t in ctx.p["tracks"] if t["kind"] == "text"), None)
    if tr is None:
        tr = {"id": "T1", "kind": "text", "name": "TEXT", "clips": []}
        ctx.p["tracks"].append(tr)
    return tr


@command("text_add", "Thêm chữ/tiêu đề lên hình (hook, tên địa điểm, tỷ số...). Đặt tự do: x, y = tâm (0-1), w = bề rộng "
         "hộp chữ (tự xuống dòng), rot = xoay, scale = tỷ lệ.", {**_TEXT_PARAMS, "track": S("track TEXT (mặc định T1)")},
         ["text", "start", "duration"])
def text_add(ctx: Ctx, text, start, duration, position="bottom", x=None, y=None, size=72, color="#FFFFFF",
             outline_color="#000000", outline=5, font=None, anim="none", track=None, **kw):
    tr = _text_track(ctx, track)
    if tr.get("locked"):
        raise RuntimeError(f"Track {tr['id']} đang khóa — mở khóa trước")
    if not str(text).strip():
        raise RuntimeError("Chữ không được để trống")
    c = {"id": P.next_id(ctx.p, "t"), "kind": "text", "text": text, "start": float(start),
         "duration": max(0.1, float(duration)), "anim": anim,
         "style": {"position": position, "x": x, "y": y, "size": size, "color": color,
                   "outline_color": outline_color, "outline": outline, "font": font}}
    _text_style_put(c["style"], {**kw, "x": x, "y": y, "size": size})
    if x is None or y is None:                     # x/y chưa đặt -> giữ None như cũ (dùng position)
        c["style"]["x"] = c["style"]["y"] = None
    tr["clips"].append(c)
    P.sort_track(tr)
    ctx.label = f"Thêm chữ '{text[:20]}'"
    return {**_brief(c), "track": tr["id"]}


@command("text_set", "Sửa chữ đã thêm (nội dung, thời gian, vị trí / hộp chữ / xoay / tỷ lệ / kiểu). 1 lần Hoàn tác.",
         {"clip": S("mã chữ (t1...)"), **{k: v for k, v in _TEXT_PARAMS.items()}}, ["clip"])
def text_set(ctx: Ctx, clip, **kw):
    _, c = P.find_clip(ctx.p, clip)
    if c.get("kind") != "text":
        raise RuntimeError(f"{clip} không phải clip chữ")
    if kw.get("text") is not None and not str(kw["text"]).strip():
        raise RuntimeError("Chữ không được để trống")
    for k in ("text", "start", "duration", "anim"):
        if kw.get(k) is not None:
            c[k] = kw[k]
    if kw.get("duration") is not None:
        c["duration"] = max(0.1, float(c["duration"]))
    _text_style_put(c.setdefault("style", {}), kw)
    ctx.label = f"Sửa chữ {clip}"
    return _brief(c)


@command("text_order", "Thứ tự lớp chữ (chữ nào nằm trên): front = đưa lên trên cùng, back = đưa xuống dưới cùng, "
         "up / down = 1 bậc (so với các chữ cùng hiện lúc đó).",
         {"clip": S("mã chữ"), "to": {"type": "string", "enum": ["front", "back", "up", "down"]}}, ["clip", "to"])
def text_order(ctx: Ctx, clip, to):
    from . import textbox as TB
    _, c = P.find_clip(ctx.p, clip)
    if c.get("kind") not in ("text", "mg"):
        raise RuntimeError(f"{clip} không phải clip chữ / mẫu đồ họa")
    a, b = float(c["start"]), P.clip_end(c)
    peers = [x for t in ctx.p["tracks"] if t["kind"] == "text" for x in t["clips"]
             if x.get("kind") in ("text", "mg") and float(x["start"]) < b and P.clip_end(x) > a]

    def zof(x):
        return int((x.get("mg") or {}).get("z") or 0) if x.get("kind") == "mg" else int(TB.full(x.get("style"))["z"])
    # cùng z: mẫu đồ họa vẽ trên chữ thường (như trước giờ)
    order = sorted(peers, key=lambda x: (zof(x), 1 if x.get("kind") == "mg" else 0, peers.index(x)))
    i = order.index(c)
    order.pop(i)
    j = {"front": len(order), "back": 0, "up": min(len(order), i + 1), "down": max(0, i - 1)}[to]
    order.insert(j, c)
    for k, x in enumerate(order):
        if x.get("kind") == "mg":
            x["mg"]["z"] = k
        else:
            x.setdefault("style", {})["z"] = k
    ctx.label = f"Thứ tự lớp chữ {clip}: {to}"
    return {"order": [x["id"] for x in order]}


@command("captions_set", "Đặt toàn bộ phụ đề: items=[{start,end,text,words?:[{w,s,e}]}] (giây trên timeline).",
         {"items": A("các mục phụ đề", {"type": "object"})}, ["items"])
def captions_set(ctx: Ctx, items):
    clean = []
    for it in items:
        if isinstance(it, str):
            it = json.loads(it)
        if float(it["end"]) <= float(it["start"]) or not str(it.get("text", "")).strip():
            raise RuntimeError(f"Mục phụ đề không hợp lệ: {it}")
        row = {"start": float(it["start"]), "end": float(it["end"]), "text": str(it["text"]).strip(),
               "words": it.get("words") or []}
        if it.get("cards"):                       # cách chia thẻ chữ 2 tầng (AI / đánh dấu tay)
            from .caption_cards import valid_spec
            from .subtitles import split_words
            if valid_spec(it["cards"], len(split_words(row))):
                row["cards"] = it["cards"]
        clean.append(row)
    ctx.p["captions"]["items"] = sorted(clean, key=lambda i: i["start"])
    ctx.label = f"Đặt {len(clean)} phụ đề"
    return {"count": len(clean)}


@command("captions_clear", "Xóa hết phụ đề.")
def captions_clear(ctx: Ctx):
    ctx.p["captions"]["items"] = []
    ctx.label = "Xóa phụ đề"
    return {"ok": True}


@command("captions_style", "Đổi kiểu phụ đề: mode, effect (highlight|pop|reveal|fade|slide), font, size, color, highlight, "
         "outline, box (nền hộp), position, margin_v, max_words, uppercase, emphasis (từ khóa nhấn), emphasis_numbers (tự nhấn số/giá).",
         {"mode": {"type": "string", "enum": ["word", "plain"], "description": "word=tô từng từ | plain=cả dòng"},
          "effect": {"type": "string", "enum": ["highlight", "pop", "reveal", "fade", "slide", "scatter", "card"],
                     "description": "highlight=đổi màu từ đang đọc | pop=từ đang đọc nảy to | reveal=chữ hiện dần như gõ | fade=mờ vào | slide=trượt lên | scatter=rải chữ: từ khóa to phát sáng, chữ phụ nhỏ xếp lệch"},
          "doodle": B("scatter: thêm nét vẽ tay (gạch chân/khoanh tròn) quanh từ khóa"),
          "palette": A("scatter: danh sách màu từ khóa, vd. ['#FFE14D','#FF7AD9']"),
          "behind": B("đặt phụ đề SAU người (cần đã tách người: matte_create)"),
          "font": S("font"),
          "size": I("cỡ chữ"), "bold": B("đậm"), "color": S("#RRGGBB"), "highlight": S("#RRGGBB màu từ đang đọc"),
          "outline_color": S("#RRGGBB"), "outline": N("độ dày viền"), "shadow": N("độ đổ bóng"),
          "box": B("nền hộp phía sau chữ"), "box_color": S("#RRGGBB màu hộp"), "box_opacity": N("0-1 độ đặc của hộp"),
          "emphasis": A("danh sách từ khóa được nhấn (tên sản phẩm, giá...)"),
          "emphasis_color": S("#RRGGBB màu từ nhấn"), "emphasis_scale": I("% phóng to từ nhấn, mặc định 125"),
          "emphasis_numbers": B("tự nhấn mọi từ có chữ số (299k, 50%...)"),
          "position": {"type": "string", "enum": ["bottom", "center", "top"], "description": "vị trí"},
          "margin_v": I("lề dưới (px trên khung rộng 1080), mặc định 340 để tránh nút TikTok"),
          "max_words": I("số từ mỗi cụm"), "uppercase": B("viết hoa"),
          "anim": S("card: hiệu ứng chữ chính (pop, bounce, slide_up, slide_down, slide_left, slide_right, zoom_in, "
                    "zoom_out, blur_in, rotate_in, flip, stretch, spacing, typewriter, char_pop, char_flip, wave, neon, "
                    "glitch, shine)"),
          "sub_font": S("card: font chữ phụ (tên trong fonts.FONT_CHOICES)"),
          "glow_color": S("card: #RRGGBB màu phát sáng"), "glow": N("card: độ tỏa sáng 0-2 (0 = tắt)"),
          "sub_bold": B("card: chữ phụ (tầng 1) in đậm"), "sub_italic": B("card: chữ phụ nghiêng"),
          "sub_outline": N("card: độ dày viền chữ phụ (px trên khung 1080)"), "sub_shadow": B("card: chữ phụ có bóng"),
          "main_bold": B("card: chữ chính (tầng 2) in đậm"), "main_italic": B("card: chữ chính nghiêng"),
          "pos_x": N("vị trí ngang tâm chữ 0-1 (card)"), "pos_y": N("vị trí dọc 0-1 (0 = trên, 1 = dưới)"),
          "main_words": I("card: số từ tối đa của chữ chính"), "sub_ratio": N("card: cỡ chữ phụ / chữ chính")})
def captions_style(ctx: Ctx, **kw):
    kw = {k: v for k, v in kw.items() if v is not None}
    if "pos_x" in kw or "pos_y" in kw:
        kw["pos_user"] = True                     # vị trí người dùng tự chỉnh: giữ lại khi đổi mẫu
    ctx.p["captions"]["style"].update(kw)
    ctx.label = "Đổi kiểu phụ đề"
    return ctx.p["captions"]["style"]


@command("captions_import_srt", "Nhập phụ đề từ file .srt.",
         {"path": S("file srt"), "offset": N("lệch thời gian (giây)")}, ["path"])
def captions_import_srt(ctx: Ctx, path, offset=0.0):
    f = _resolve_path(ctx, path)
    items = parse_srt(f.read_text(encoding="utf-8-sig"))
    for it in items:
        it["start"] += offset
        it["end"] += offset
        it["words"] = []
    ctx.p["captions"]["items"] = items
    ctx.label = f"Nhập SRT ({len(items)})"
    return {"count": len(items)}


@command("captions_generate", "Tạo phụ đề từ giọng nói (Whisper, có mốc từng từ) cho các clip video trên timeline.",
         {"language": S("vi, en, auto... mặc định theo cấu hình (vi)"), "model": S("large-v3-turbo | medium | small ..."),
          "clip": S("chỉ 1 clip (mặc định: tất cả clip có tiếng trên track nền)")})
def captions_generate(ctx: Ctx, language=None, model=None, clip=None):
    from .transcribe import transcribe_range
    base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    clips = [P.find_clip(ctx.p, clip)[1]] if clip else sorted(base["clips"], key=lambda c: c["start"])
    picked = clips
    clips = [c for c in clips if ctx.p["media"][c["media"]].get("has_audio") and not c.get("mute")]
    src_note = "video"
    if not clips and clip:
        # bố cục track mới: hình và tiếng tách riêng (clip hình bị tắt tiếng, tiếng nằm ở clip âm thanh cùng media)
        # -> nghe clip âm thanh cùng media, trùng thời gian với clip đã chọn
        c0 = picked[0]
        for t in ctx.p["tracks"]:
            if t["kind"] == "audio" and not t.get("mute"):
                clips += [c for c in t["clips"] if c.get("media") == c0.get("media") and not c.get("mute")
                          and c["start"] < P.clip_end(c0) and P.clip_end(c) > c0["start"]]
        if clips:
            src_note = "clip âm thanh đi kèm"
    if not clips and not clip:
        # Video không có tiếng (ảnh / video câm) -> nghe giọng trên các track ÂM THANH (lời đọc, voice TTS...)
        for t in ctx.p["tracks"]:
            if t["kind"] == "audio" and not t.get("mute"):
                clips += [c for c in t["clips"] if ctx.p["media"][c["media"]].get("has_audio") and not c.get("mute")]
        clips.sort(key=lambda c: c["start"])
        src_note = "track âm thanh"
    if not clips:                                 # không xóa phụ đề đang có; giao diện báo rõ cho người dùng
        ctx.label = "Tạo phụ đề: không có clip có tiếng"
        return {"items": 0, "words": 0, "source": src_note,
                "warning": "Không có clip nào có tiếng trên timeline (track video hoặc track âm thanh) để tạo phụ đề"}
    # Phiên âm MỘT lần cho mỗi media (nhanh hơn nhiều khi đã cắt jump-cut thành hàng chục clip)
    by_media: dict[str, list[dict]] = {}
    for c in clips:
        by_media.setdefault(c["media"], []).append(c)
    words_tl: list[dict] = []
    for mid, cl in by_media.items():
        lo = min(float(c["src_in"]) for c in cl)
        hi = max(float(c["src_out"]) for c in cl)
        src = ctx.p["media"][mid]
        voc = ctx.p["media"].get(src.get("vocals") or "")
        path = voc["path"] if voc else src["path"]        # đã tách giọng -> Whisper nghe rõ hơn
        words = transcribe_range(path, lo, hi, language, model)
        for c in cl:
            sp = float(c.get("speed", 1.0))
            a0, b0 = float(c["src_in"]), float(c["src_out"])
            for w in words:
                mid_t = (w["s"] + w["e"]) / 2
                if a0 <= mid_t < b0:
                    s_ = max(w["s"], a0)
                    e_ = min(w["e"], b0)
                    words_tl.append({"w": w["w"], "s": float(c["start"]) + (s_ - a0) / sp,
                                     "e": float(c["start"]) + (e_ - a0) / sp})
    words_tl.sort(key=lambda w: w["s"])
    if not words_tl:                              # giữ phụ đề đang có; giao diện báo rõ
        ctx.label = "Tạo phụ đề: không nhận ra lời nói"
        return {"items": 0, "words": 0, "source": src_note,
                "warning": f"Không nhận ra lời nói nào trong {len(clips)} clip ({src_note}) — kiểm tra file có giọng "
                           "nói, hoặc dùng 'Căn theo kịch bản…' / 'Nhập SRT…'"}
    items = words_to_items(words_tl)
    if clip:
        c = P.find_clip(ctx.p, clip)[1]
        keep = [i for i in ctx.p["captions"]["items"] if not (c["start"] <= i["start"] < P.clip_end(c))]
        items = sorted(keep + items, key=lambda i: i["start"])
    ctx.p["captions"]["items"] = items
    ctx.label = f"Tạo phụ đề ({len(items)} câu, {len(words_tl)} từ)"
    out = {"items": len(items), "words": len(words_tl), "source": src_note, "preview": [i["text"] for i in items[:6]]}
    from .caption_ai import pending
    out["ai_pending"] = len(pending(ctx.p))       # chữ 2 tầng: giao diện chạy AI chia thẻ ở nền (captions_ai_cards)
    return out


@command("captions_ai_cards", "Phụ đề chữ 2 tầng: AI (API key đã cài) chia lại thẻ + chọn chữ chính theo nghĩa câu "
         "(không sửa chữ). Mặc định làm tất cả; missing_only=true chỉ làm câu chưa có cách chia.",
         {"missing_only": B("chỉ các câu chưa được chia (mặc định false)")}, [], "edit")
def captions_ai_cards(ctx: Ctx, missing_only=False):
    from .caption_ai import ai_cards
    items = ctx.p["captions"]["items"]
    if not items:
        raise RuntimeError("Chưa có phụ đề — tạo phụ đề trước")
    only = [i for i, it in enumerate(items) if not it.get("cards")] if missing_only else None
    r = ai_cards(items, only=only)
    ctx.label = f"AI chia thẻ phụ đề ({r['ok']}/{r['total']} câu)"
    return r


@command("captions_keyword_tiers", "Phụ đề chữ 2 tầng: PHÂN TẦNG THEO DANH SÁCH TỪ KHÓA (local, không AI). Từ / cụm "
         "từ trong danh sách -> chữ to (tầng 2), còn lại -> chữ nhỏ (tầng 1); thẻ không có từ khóa chỉ hiện tầng 1. "
         "Không đổi chữ, thời gian, số thẻ, mẫu phụ đề.",
         {"keywords": S("danh sách từ / cụm từ, phân cách bằng dấu phẩy hoặc xuống dòng (giao diện gửi được cả mảng)"),
          "case_insensitive": B("không phân biệt hoa / thường (mặc định true)"),
          "accent_insensitive": B("khớp cả khi khác dấu, vd. 'mien phi' khớp 'miễn phí' (mặc định false)"),
          "mode": {"type": "string", "enum": ["replace", "keep"],
                   "description": "replace = thay phân tầng cũ (mặc định); keep = giữ chữ to cũ, thêm từ khóa"},
          "main_upper": B("viết hoa chữ tầng 2 (bỏ trống = giữ như mẫu đang dùng)")}, ["keywords"], "edit")
def captions_keyword_tiers(ctx: Ctx, keywords, case_insensitive=True, accent_insensitive=False, mode="replace",
                           main_upper=None):
    from .caption_cards import valid_spec
    from .caption_keywords import parse_keywords, plan
    from .subtitles import split_words
    items = ctx.p["captions"]["items"]
    if not items:
        raise RuntimeError("Chưa có phụ đề — tạo phụ đề trước")
    kws = parse_keywords(keywords)
    if not kws:
        raise RuntimeError("Danh sách từ khóa trống")
    if mode not in ("replace", "keep"):
        raise RuntimeError(f"mode không hợp lệ: {mode}")
    r = plan(items, ctx.p["captions"]["style"], kws, case_insensitive, accent_insensitive, mode)
    new = r["items"]
    for old, it in zip(items, new):               # an toàn: chỉ khóa "cards" được phép đổi
        if (it["start"], it["end"], it.get("text"), it.get("words")) != (old["start"], old["end"], old.get("text"),
                                                                           old.get("words")):
            raise RuntimeError("Lỗi nội bộ: phân tầng theo từ khóa làm đổi chữ / thời gian — đã hủy")
        if it.get("cards") is not None and not valid_spec(it["cards"], len(split_words(it))):
            raise RuntimeError("Lỗi nội bộ: cách chia thẻ không hợp lệ — đã hủy")
    ctx.p["captions"]["items"] = new
    st = ctx.p["captions"]["style"]
    up_changed = False
    if main_upper is not None and bool(st.get("main_upper", True)) != bool(main_upper):
        st["main_upper"] = bool(main_upper)
        up_changed = True
    ctx.label = f"Phân tầng theo từ khóa ({r['cards_kw']}/{r['cards']} thẻ có từ khóa)"
    return {"keywords": r["keywords"], "cards": r["cards"], "cards_with_keyword": r["cards_kw"],
            "items_changed": r["changed"], "hits": r["hits"], "cross": r["cross"][:50], "cross_count": len(r["cross"]),
            "main_upper_changed": up_changed}


@command("timeline_io", "Đặt / xóa vùng xuất [ ] trên timeline (Xuất video chọn được 'Chỉ vùng đã chọn').",
         {"start": N("giây, điểm vào"), "end": N("giây, điểm ra"), "clear": B("xóa vùng")})
def timeline_io(ctx: Ctx, start=None, end=None, clear=False):
    st = ctx.p["settings"]
    if clear:
        st.pop("io_range", None)
        ctx.label = "Bỏ vùng xuất [ ]"
        return {"io_range": None}
    cur = st.get("io_range") or [0.0, P.timeline_duration(ctx.p)]
    a = float(cur[0] if start is None else start)
    b = float(cur[1] if end is None else end)
    if start is not None and end is None and b <= a:            # đặt In sau Out cũ -> Out về cuối video
        b = max(a + 0.1, P.timeline_duration(ctx.p))
    if end is not None and start is None and a >= b:            # đặt Out trước In cũ -> In về 0
        a = 0.0
    a, b = max(0.0, round(a, 3)), round(b, 3)
    if b - a < 0.05:
        raise ValueError("Điểm ra phải sau điểm vào")
    st["io_range"] = [a, b]
    ctx.label = f"Vùng xuất [{a:.2f}s → {b:.2f}s]"
    return {"io_range": [a, b], "seconds": round(b - a, 3)}


@command("marker_add", "Đặt dấu mốc trên timeline.", {"time": N("giay"), "label": S("tên")}, ["time"])
def marker_add(ctx: Ctx, time, label=""):
    ctx.p["markers"].append({"time": float(time), "label": label})
    ctx.label = f"Marker {label or time}"
    return {"count": len(ctx.p["markers"])}


@command("settings_set", "Đổi cài đặt dự án: width, height, fps, loudness (LUFS), duck (hạ nhạc khi có tiếng nói).",
         {"width": I("px"), "height": I("px"), "fps": I("khung/giay"), "loudness": N("LUFS mục tiêu, mặc định -14"),
          "duck": B("hạ nhạc dưới giọng nói")})
def settings_set(ctx: Ctx, **kw):
    ctx.p["settings"].update({k: v for k, v in kw.items() if v is not None})
    ctx.label = "Đổi cài đặt"
    return ctx.p["settings"]


@command("tts_add", "Tạo giọng đọc từ văn bản và đặt lên track audio (role=voice: nhạc sẽ tự hạ xuống).",
         {"text": S("lời đọc"), "voice": S("vd. vi-VN-HoaiMyNeural, vi-VN-NamMinhNeural"),
          "provider": {"type": "string", "enum": ["edge", "command"], "description": "nguồn TTS"},
          "rate": S("tốc độ đọc vd. +10% / -10%"), "start": N("giây trên timeline"),
          "track": S("track audio"), "volume": N("am luong"),
          "captions": B("tự tạo phụ đề theo giọng (thay phụ đề cũ trong đoạn đó), mặc định true")}, ["text"])
def tts_add(ctx: Ctx, text, voice=None, provider=None, rate=None, start=None, track=None, volume=1.0, captions=True):
    from .tts import synthesize
    f = synthesize(text, ctx.sess.assets / "tts", voice=voice, provider=provider, rate=rate)
    return _place_tts(ctx, text, M.probe(f), start, track=track, volume=volume, captions=captions)


def _place_tts(ctx: Ctx, text, info, start, *, track=None, volume=1.0, captions=True):
    mid = P.next_id(ctx.p, "m")
    ctx.p["media"][mid] = info
    tr = track or P.audio_track(ctx.p, "voice")["id"]          # 24/11: giọng -> track GIỌNG ĐỌC
    c = _add_clip(ctx, mid, track=tr, start=start, role="voice", volume=volume, name="TTS: " + text[:24])
    ctx.label = f"TTS {c['id']}"
    out = {**_brief(c), "media": mid}
    if captions:
        from .tts_captions import place
        out["captions"] = place(ctx.p, [{"text": text, "path": info["path"], "start": float(c["start"]),
                                         "duration": float(info["duration"])}])
    return out


def tts_add_from_gui(session, text, voice, start):
    """Tạo âm thanh ngoài khóa dự án, rồi ghi clip vào phiên bản timeline mới nhất."""
    from .license import check_command
    from .tts import synthesize

    check_command("tts_add", "edit")
    audio = synthesize(text, session.assets / "tts", voice=voice)
    info = M.probe(audio)
    return session._edit(lambda ctx: _place_tts(ctx, text, info, start), "tts_add", "user")


@command("auto_rally_cut", "TỰ ĐỘNG: phát hiện các pha cầu trong 1 video và xếp chúng lên track V1 (liền mạch). "
         "Dùng cho clip highlight cầu lông. Sau đó nên xem lại bằng timeline_show.",
         {**RALLY_PARAMS, "order": {"type": "string", "enum": ["time", "score"], "description": "xếp theo thời gian hay điểm cao trước"},
          "max_clips": I("số pha tối đa (0 = hết)"), "max_total": N("tổng độ dài tối đa (giây), vd. 55 cho clip 45-60s"),
          "fit": {"type": "string", "enum": ["cover", "contain", "blur"], "description": "cách lấp khung 9:16"},
          "focus_x": N("0-1 nếu fit=cover"), "gap": N("khoảng cách giữa các pha (giây), mặc định 0"),
          "clear": B("xóa clip hiện có trên V1 trước, mặc định false")}, ["media"])
def auto_rally_cut(ctx: Ctx, media, sensitivity=4.0, min_hits=4, max_gap=2.8, pre=1.0, post=1.5, start=0.0,
                   end=None, order="time", max_clips=0, max_total=None, fit="blur", focus_x=0.5, gap=0.0,
                   clear=False):
    m = ctx.media(media)
    res = analysis.find_rallies(m["path"], start=start, end=end, duration=m["duration"], sensitivity=sensitivity,
                                max_gap=max_gap, min_hits=min_hits, pre=pre, post=post)
    segs = res["segments"]
    if not segs:
        raise RuntimeError(f"Không tìm thấy pha cầu nào ({res['total_hits']} cú đánh rải rác). "
                           "Thử giảm sensitivity (vd. 3) hoặc min_hits (vd. 3).")
    pick = sorted(segs, key=lambda s: -s["score"]) if order == "score" else list(segs)
    if max_clips:
        pick = sorted(segs, key=lambda s: -s["score"])[:max_clips]
        if order == "time":
            pick.sort(key=lambda s: s["start"])
    if max_total:
        acc, kept = 0.0, []
        for s in pick:
            d = s["end"] - s["start"]
            if acc + d > max_total and kept:
                continue
            kept.append(s)
            acc += d
        pick = kept
    base = next(t for t in ctx.p["tracks"] if t["kind"] == "video")
    if clear:
        base["clips"].clear()
    t = max((P.clip_end(c) for c in base["clips"]), default=0.0)
    added = []
    for s in pick:
        c = _add_clip(ctx, media, track=base["id"], start=t, src_in=s["start"], src_out=min(s["end"], m["duration"]),
                      fit=fit, focus_x=focus_x, role="main")
        t = P.clip_end(c) + gap
        added.append({**_brief(c), "hits": s["hits"], "score": s["score"], "source": [s["start"], s["end"]]})
    ctx.label = f"Tự động cắt {len(added)} pha cầu"
    return {"added": added, "total_duration": _r(t - gap), "detected": len(segs), "total_hits": res["total_hits"]}


@command("auto_cut_silence", "Cắt bỏ khoảng im lặng trong 1 clip, giữ các đoạn có tiếng (liền mạch).",
         {"clip": S("mã clip (vd. c1)"), "noise_db": N("mặc định -35"), "min_silence": N("mặc định 0.5 giây"),
          "pad": N("giữ thêm mỗi đầu đoạn (giây), mặc định 0.1")}, ["clip"])
def auto_cut_silence(ctx: Ctx, clip, noise_db=-35.0, min_silence=0.5, pad=0.1):
    tr, c = P.find_clip(ctx.p, clip)
    m = ctx.media(c["media"])
    if not m["has_audio"]:
        raise RuntimeError("Clip không có âm thanh")
    rng = analysis.speech_ranges(m["path"], float(c["src_in"]), float(c["src_out"]), noise_db, min_silence, pad)
    if not rng:
        raise RuntimeError("Không tìm thấy đoạn có tiếng (thử tăng ngưỡng noise_db, vd. -40)")
    sp = float(c.get("speed", 1.0))
    start = float(c["start"])
    old = P.clip_duration(c)
    tr["clips"].remove(c)
    new = []
    t = start
    for a, b in rng:
        n = P.deep(c)
        n["id"] = P.next_id(ctx.p, "c")
        n["start"], n["src_in"], n["src_out"] = t, a, b
        n["fade_in"] = n["fade_out"] = 0.0
        tr["clips"].append(n)
        new.append(n["id"])
        t = P.clip_end(n)
    delta = old - (t - start)
    for o in tr["clips"]:     # keo phan phia sau lai
        if o["id"] not in new and float(o["start"]) >= start + old - 1e-6:
            o["start"] = float(o["start"]) - delta
    P.sort_track(tr)
    ctx.label = f"Cắt im lặng {clip}: -{_r(delta)}s"
    return {"clips": new, "removed_seconds": _r(delta)}


# =================================================================== ACTIONS
@command("export", "Xuất video (NVENC nếu có). Đường dẫn tương đối tính từ thư mục dự án; mặc định exports/.",
         {"out": S("file .mp4 đầu ra"), "preset": {"type": "string", "enum": list(PRESETS),
                                                   "description": "tiktok|reels|shorts (9:16 1080x1920), youtube_1080p, square"},
          "draft": B("bản nháp nhẹ (nửa độ phân giải) để xem nhanh"),
          "encoder": {"type": "string", "enum": ["auto", "nvenc", "x264"], "description": "bộ mã hóa"}}, [], "action")
def export(ctx: Ctx, out=None, preset="tiktok", draft=False, encoder=None, progress=None):
    from .render import render
    if not out:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out = f"exports/{ctx.p['name']}_{'draft' if draft else preset}_{stamp}.mp4"
    f = _resolve_path(ctx, out)
    return render(ctx.p, f, preset=preset, draft=draft, encoder=encoder, progress=progress)


@command("undo", "Hoàn tác thay đổi gần nhất (của bất kỳ ai: người dùng hay agent).", kind="action")
def undo(ctx: Ctx):
    return ctx.sess.undo(ctx.actor)


@command("redo", "Làm lại thay đổi vừa undo.", kind="action")
def redo(ctx: Ctx):
    return ctx.sess.redo(ctx.actor)


@command("captions_export_srt", "Xuất phụ đề ra file .srt.", {"out": S("file .srt")}, ["out"], "action")
def captions_export_srt(ctx: Ctx, out):
    f = _resolve_path(ctx, out)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(to_srt(ctx.p["captions"]["items"]), encoding="utf-8")
    return {"out": str(f), "count": len(ctx.p["captions"]["items"])}


@command("doctor", "Kiểm tra môi trường: ffmpeg, NVENC, Whisper/CUDA, edge-tts, PySide6, API key, Codex.", kind="query")
def doctor(ctx: Ctx):
    return run_doctor()


def run_doctor() -> dict:
    import importlib.util
    import platform
    from .util import api_key, find_binary, load_config, run
    from .render import nvenc_ok
    r: dict = {"python": platform.python_version(), "os": platform.platform()}
    try:
        r["ffmpeg"] = run([find_binary("ffmpeg"), "-version"]).stdout.decode().splitlines()[0]
        encs = run([find_binary("ffmpeg"), "-hide_banner", "-encoders"]).stdout.decode()
        r["ffmpeg_has_nvenc_encoder"] = "h264_nvenc" in encs
        r["nvenc_usable"] = nvenc_ok(force=True)
        filt = run([find_binary("ffmpeg"), "-hide_banner", "-filters"]).stdout.decode()
        r["ffmpeg_has_ass_filter"] = " ass " in filt
    except Exception as e:
        r["ffmpeg"] = f"LOI: {e}"
    has = lambda m: importlib.util.find_spec(m) is not None
    r["faster_whisper"] = has("faster_whisper")
    if r["faster_whisper"]:
        from .transcribe import cuda_available
        r["whisper_cuda"] = cuda_available()
    r["edge_tts"] = has("edge_tts")
    r["PySide6"] = has("PySide6")
    cfg = load_config()
    r["api_keys"] = {p: bool(api_key(p, cfg)) for p in ("anthropic", "openai", "gemini")}
    r["provider"] = cfg["provider"]
    r["codex_on_path"] = bool(shutil.which("codex"))
    return r


@command("lesson_add", "Ghi 1 bài học vào lessons.md của dự án (triệu chứng -> nguyên nhân -> cách đúng) để lần sau không lặp lỗi.",
         {"text": S("nội dung bài học")}, ["text"], "action")
def lesson_add(ctx: Ctx, text):
    f = ctx.sess.dir / "lessons.md"
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"- [{time.strftime('%Y-%m-%d')}] {text.strip()}\n")
    return {"saved": str(f)}


# Các lệnh dành cho vlog / review sản phẩm (SFX, nhạc nền, motion graphics, auto cắt vlog)
from . import commands_vlog  # noqa: E402,F401
from . import commands_pro  # noqa: E402,F401
from . import commands_lib
from . import commands_ref  # noqa: E402,F401
from . import commands_remotion  # noqa: E402,F401
from . import commands_editor  # noqa: E402,F401
from . import commands_userlib  # noqa: E402,F401
# AI MEDIA HUNTER (Phase A) — module độc lập; lỗi không được làm hỏng phần mềm cũ.
try:
    from . import commands_hunter  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được AI Media Hunter: {_e}", file=_sys.stderr)
# AI Remake (module độc lập, bật/tắt bằng feature flag). Lỗi trong module KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_remake  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được AI Remake: {_e}", file=_sys.stderr)
# KLACUT Voice V2 – Fine-tune (VoxCPM2 trên máy phụ). Module độc lập; lỗi KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_voice_v2  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được KLACUT Voice V2: {_e}", file=_sys.stderr)
# TTS chung (công cụ TTS độc lập: Voice V2 / LoRA 120 / ElevenLabs). Lỗi KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_tts  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được TTS chung: {_e}", file=_sys.stderr)
# Smart Scene + Auto QC (Phase 1). Module độc lập; lỗi KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_smartscene  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Smart Scene: {_e}", file=_sys.stderr)
# Open Design (app thiết kế AI chạy riêng; module độc lập). Lỗi KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_opendesign  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Open Design: {_e}", file=_sys.stderr)
# Timeline nhiều track: trạng thái track, sắp xếp, đặt nhiều media, thao tác nhóm clip.
try:
    from . import commands_tracks  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được lệnh track/nhóm clip: {_e}", file=_sys.stderr)
# Xuất sang Premiere / CapCut (module độc lập). Lỗi KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_interchange  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Xuất Premiere/CapCut: {_e}", file=_sys.stderr)
# AI MC – Đồng bộ khẩu hình (module độc lập). Lỗi trong module KHÔNG được làm hỏng phần mềm cũ.
try:
    from . import commands_aimc  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được AI MC: {_e}", file=_sys.stderr)
# KLACUT Quick Edit – Dựng nhanh AI (module độc lập, dữ liệu riêng quickedit/qe.json). Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_quickedit  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Quick Edit: {_e}", file=_sys.stderr)
# Mốc 4 – Thư viện phong cách (Style Preset) + học phong cách AI LOCAL. Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_stylelib  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Thư viện phong cách: {_e}", file=_sys.stderr)
# Mốc 5 – AI Hub: provider, điều phối Local/Cloud, sổ chi phí. Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_aihub  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được AI Hub: {_e}", file=_sys.stderr)
# Màu chủ đạo, icon, hình-trong-hình có khung (đồ họa kiểu explainer). Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_scene  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được công cụ cảnh / khung: {_e}", file=_sys.stderr)
# Chữ 3D Premium (kind text3d trên track TEXT). Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_text3d  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được Chữ 3D Premium: {_e}", file=_sys.stderr)
# Mốc 6 – AUTO QC + SAFE AUTO-FIX, xuất đa tỷ lệ, phiên bản & khôi phục. Lỗi KHÔNG làm hỏng phần mềm cũ.
for _m6 in ("commands_qc", "commands_m6"):
    try:
        __import__(f"{__package__}.{_m6}")
    except Exception as _e:  # pragma: no cover
        import sys as _sys
        print(f"[KLACUT] Không nạp được {_m6}: {_e}", file=_sys.stderr)
# Agent NHÌN được tham chiếu + hình kết quả timeline (ref_view, timeline_frames). Lỗi KHÔNG làm hỏng phần mềm cũ.
try:
    from . import commands_agentview  # noqa: E402,F401
except Exception as _e:  # pragma: no cover
    import sys as _sys
    print(f"[KLACUT] Không nạp được công cụ xem cho agent: {_e}", file=_sys.stderr)
