"""Chuyển EDL thành Timeline KLACUT thật (TimelineV3Adapter, Mốc 2).

Phương án (A) đã duyệt: mỗi bản dựng Quick Edit là MỘT DỰ ÁN KLACUT MỚI (thư mục riêng, project.json chuẩn, mở bằng
KLACUT thông thường), liên kết thẳng tới file nguồn gốc (không sao chép video). Dự án đang mở không bị ghi đè.

Mỗi cảnh EDL -> 1 clip riêng trên V1 (âm thanh gốc của video đi theo clip, chỉnh được âm lượng / tắt tiếng như mọi clip);
nhạc nền (nếu chọn) -> clip trên A1. Toàn bộ thao tác dựng là MỘT lệnh `qe_apply_edl` = một bước Undo trong dự án mới.

Bản xem trước (preview) dùng ĐÚNG hàm dựng này vào dự án tạm <dự án>/quickedit/preview rồi xuất bằng bộ dựng mặc định
(render.py) ở chế độ nháp -> Storyboard, EDL, Preview và Timeline cùng một dữ liệu.

Mở rộng nhiều sequence trong một dự án (sau này): mọi bản dựng được ghi vào qe.json["sequences"] với
{"id", "kind": "project", "path", ...}; khi KLACUT hỗ trợ nhiều timeline, chỉ cần thêm kind="internal" dùng chung
qe_apply_edl trên timeline đích — EDL và các bước trước không đổi.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import modes

PRESET_FOR = {"9:16": "tiktok", "16:9": "youtube_1080p", "1:1": "square"}
PREVIEW_DIR = "preview"


class SequenceError(RuntimeError):
    pass


def _m3_key(state: dict) -> dict:
    """Phần Mốc 3 của khóa bản nháp — chỉ có khi khác mặc định (bản nháp cũ vẫn khớp hash như trước)."""
    from . import script as SC
    cfg = state.get("config") or {}
    out = {k: cfg.get(k, v) for k, v in modes.M3_DEFAULTS.items() if cfg.get(k, v) != v}
    if SC.has_voice(state) or (state.get("mode") == "script" and SC.is_prepared(state)):
        sc = state["script"]
        out["script"] = [sc["prepared"]["key"], [(g["id"], g.get("caption"), g["start"], g["end"])
                                                for g in sc.get("segments", [])]]
    return out


def edl_hash(state: dict) -> str:
    cfg = state.get("config") or {}
    key = {"edl": [(e["asset_id"], e["src_in"], e["src_out"], e["tl_in"], e["tl_out"], e["track"])
                   for e in sorted((state.get("edl") or {}).get("entries", []), key=lambda e: (e["track"], e["tl_in"]))],
           "aspect": cfg.get("aspect"), "fit": cfg.get("fit", "auto"), "music": cfg.get("music"),
           "music_volume": cfg.get("music_volume", 0.35)}
    m3 = _m3_key(state)
    if m3:
        key["m3"] = m3
    return hashlib.sha1(json.dumps(key, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def apply_args(state: dict, edl: dict | None = None, role: str = "sequence", replace: bool = False,
               progress=None, cancel=None) -> dict:
    """Tham số cho lệnh qe_apply_edl từ trạng thái Quick Edit."""
    srcs = {s["id"]: s for s in state["sources"]}
    ed = edl if edl is not None else state["edl"]
    used = {e["asset_id"] for e in ed.get("entries", [])}
    missing = [i for i in used if i not in srcs or srcs[i]["status"] != "ok"]
    if missing:
        raise SequenceError("Có cảnh dùng nguồn lỗi / thiếu file: " + ", ".join(missing))
    cfg = state["config"]
    music = None
    if cfg.get("music"):
        m = srcs.get(cfg["music"])
        if m is None or m["status"] != "ok" or m["kind"] != "audio":
            raise SequenceError("Nhạc nền đã chọn không còn dùng được")
        music = m["path"]
    out = {"edl": ed, "sources": {i: srcs[i]["path"] for i in used}, "fit": cfg.get("fit", "auto"),
           "music": music, "music_volume": float(cfg.get("music_volume", 0.35)), "replace": replace,
           "meta": {"role": role, "edl_hash": edl_hash({**state, "edl": ed}), "mode": state.get("mode"),
                    "template": state.get("template"), "created": time.strftime("%Y-%m-%dT%H:%M:%S")}}
    out.update(finish_args(state, ed, progress=progress, cancel=cancel))
    return out


def finish_args(state: dict, ed: dict, progress=None, cancel=None) -> dict:
    """Tham số Mốc 3 cho qe_apply_edl: giọng đọc, tiếng gốc, phụ đề, chuyển cảnh, chuyển động, màu, logo.
    Chỉ trả các khóa khác mặc định -> bản dựng kiểu cũ giữ nguyên hệt như Mốc 2."""
    from . import finish as FN
    from . import script as SC
    cfg = state["config"]
    srcs = {s["id"]: s for s in state["sources"]}
    out = {}
    voice = SC.has_voice(state)
    sc = state.get("script") or {}
    if voice:
        if sc["source"] == "tts":
            out["voice"] = [{"path": g["file"], "start": g["start"], "src_in": 0.0, "src_out": g["file_dur"],
                             "name": f"Giọng {g['id']}"} for g in sc["segments"] if g.get("file")]
        else:
            a = srcs.get(sc.get("audio") or "")
            if a is None or a["status"] != "ok":
                raise SequenceError("File giọng đọc đã chọn không còn dùng được")
            out["voice"] = [{"path": a["path"], "start": 0.0, "src_in": 0.0, "src_out": float(a["duration"]),
                             "name": f"Giọng – {a['name']}"}]
        out["voice_volume"] = float(cfg.get("voice_volume", 1.0))
    sa = cfg.get("source_audio", "auto")
    vol = {"keep": 1.0, "low": 0.15, "mute": 0.0}.get(sa, 0.15 if voice else 1.0)
    if vol != 1.0:
        out["source_volume"] = vol
    cap = cfg.get("captions", "auto")
    if cap in ("auto", "auto_on"):
        has_script = voice or (state.get("mode") == "script" and SC.is_prepared(state))
        cap = "script" if has_script else ("speech" if cap == "auto_on" else "none")
    if cap == "script":
        if not SC.is_prepared(state):
            raise SequenceError("Phụ đề theo lời thoại: chưa có lời thoại đã chuẩn bị")
        out["captions"] = SC.caption_items(state)
    elif cap == "speech":
        out["captions"] = FN.speech_captions(ed.get("entries", []), srcs, progress=progress, cancel=cancel)
    if out.get("captions"):
        out["caption_preset"] = cfg.get("caption_preset", "tiktok_pop")
        if cfg.get("caption_style"):
            out["caption_style"] = dict(cfg["caption_style"])
    if cfg.get("transition", "none") != "none":
        out["transition"] = {"kind": cfg["transition"], "duration": cfg.get("transition_duration")}
        if int(cfg.get("transition_every") or 1) > 1:
            out["transition"]["every"] = int(cfg["transition_every"])
    if cfg.get("motion", "none") != "none":
        out["motion"] = cfg["motion"]
    col = cfg.get("color", "none")
    if col == "auto":
        out["color"] = {"scenes": FN.auto_color(ed.get("entries", []))}
    elif col == "match":
        out["color"] = {"scenes": FN.match_color(ed.get("entries", []), cfg["color_target"])}
    elif col == "values":
        out["color"] = {"values": dict(cfg["color_values"])}
    elif col != "none":
        out["color"] = {"preset": col}
    if cfg.get("logo"):
        lg = cfg["logo"]
        if lg in srcs:
            if srcs[lg]["kind"] != "image" or srcs[lg]["status"] != "ok":
                raise SequenceError("Logo phải là file ảnh dùng được")
            lg = srcs[lg]["path"]
        elif not Path(lg).is_file():
            raise SequenceError(f"Không tìm thấy file logo: {lg}")
        out["logo"] = {"path": str(lg), "pos": cfg.get("logo_pos", "tr"), "size": float(cfg.get("logo_size", 0.16))}
    return out


def draft_path(project_dir: Path, h: str) -> Path:
    return Path(project_dir) / "quickedit" / "drafts" / f"nhap_{h}.mp4"


def _size(state: dict) -> tuple[int, int]:
    return modes.ASPECTS[state["config"]["aspect"]]


def default_dest(project_dir: Path) -> Path:
    project_dir = Path(project_dir)
    base = project_dir.parent / f"{project_dir.name}_QE_{time.strftime('%Y%m%d_%H%M%S')}"
    d, i = base, 2
    while d.exists():
        d = base.with_name(f"{base.name}_{i}")
        i += 1
    return d


def create_project(state: dict, source_project: Path, dest: Path, name: str | None = None, progress=None, cancel=None):
    """Tạo dự án KLACUT MỚI từ EDL hiện tại. Không bao giờ ghi vào dự án đã có."""
    from ..session import Session
    dest = Path(dest)
    if (dest / "project.json").exists():
        raise SequenceError(f"Đã có dự án tại {dest} — chọn thư mục khác (Quick Edit không ghi đè dự án)")
    if Path(dest).resolve() == Path(source_project).resolve():
        raise SequenceError("Không được tạo vào chính dự án đang mở")
    if not state["edl"].get("entries"):
        raise SequenceError("EDL trống — dựng nháp hoặc thêm cảnh trước")
    w, h = _size(state)
    args = apply_args(state, role="sequence", progress=progress, cancel=cancel)     # tính trước: lỗi thì chưa tạo gì
    s = Session.create(dest, name or dest.name, w, h, 30)
    args["meta"]["source_project"] = str(Path(source_project).resolve())
    s.execute("qe_apply_edl", args, actor="quick_edit")
    return s


def preview_session(state: dict, project_dir: Path, progress=None, cancel=None):
    """Dự án tạm dùng để dựng bản xem trước (thuộc Quick Edit, nằm trong <dự án>/quickedit/preview)."""
    from ..session import Session
    d = Path(project_dir) / "quickedit" / PREVIEW_DIR
    w, h = _size(state)
    if (d / "project.json").exists():
        s = Session.open(d)
        p = s.load()
        if (p.get("meta") or {}).get("quick_edit", {}).get("role") != "preview":
            raise SequenceError(f"{d} không phải dự án xem trước của Quick Edit — không ghi đè")
        if (p["settings"]["width"], p["settings"]["height"]) != (w, h):
            s.execute("settings_set", {"width": w, "height": h}, actor="quick_edit")
    else:
        s = Session.create(d, "Quick Edit – xem trước", w, h, 30)
    s.execute("qe_apply_edl", apply_args(state, role="preview", replace=True, progress=progress, cancel=cancel),
              actor="quick_edit")
    return s


def render(sess, out: Path, aspect: str, draft: bool = True, progress=None, cancel=None) -> dict:
    """Xuất bằng bộ dựng mặc định của KLACUT (render.py) — không đổi engine."""
    from ..render import render as _render
    return _render(sess.load(), Path(out), preset=PRESET_FOR.get(aspect, "tiktok"), draft=draft,
                   progress=progress, cancel=cancel)
