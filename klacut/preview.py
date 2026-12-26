"""Xem trước timeline — dùng CHÍNH bộ dựng xuất video (render.py), chỉ khác độ phân giải và tốc độ mã hóa.

1. render_still(): 1 khung tại đầu phát (ảnh), cập nhật ngay khi sửa timeline / bật tắt con mắt.
2. build_preview(): bản xem trước để PHÁT theo thời gian thực:
   - hình dựng theo từng đoạn SEG giây, có bộ nhớ đệm theo nội dung: sửa 1 chỗ chỉ dựng lại các đoạn bị ảnh hưởng;
   - mỗi đoạn giữ đúng pha hiệu ứng (Ken Burns, chuyển cảnh, hoạt ảnh PIP, chữ/phụ đề) như khi xuất cả video;
   - tiếng dựng 1 lần cho cả timeline (đúng bộ trộn khi xuất) rồi ghép với hình bằng -c copy -> hình tiếng khớp nhau;
   - giảm chất lượng xem trước bằng hệ số thu nhỏ (1/4, 1/2, đầy đủ). Xuất video cuối KHÔNG bị ảnh hưởng."""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Callable

from . import project as P
from .util import find_binary, run

WINDOW = 0.2
SEG = 4.0                                   # giây mỗi đoạn hình
QUALITY = {"thap": 0.25, "vua": 0.5, "cao": 1.0}
QUALITY_LABEL = {"thap": "Nhanh (1/4)", "vua": "Vừa (1/2)", "cao": "Đầy đủ"}
ENGINE_VERSION = 2                          # đổi khi đổi cách dựng -> bỏ bộ đệm cũ


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def scaled(proj: dict, scale: float) -> dict:
    """Bản sao dự án ở độ phân giải xem trước (mọi kích thước trong bộ dựng tính theo khung -> tỉ lệ giữ nguyên)."""
    p = P.deep(proj)
    if scale < 0.999:
        st = p["settings"]
        st["width"], st["height"] = _even(int(st["width"]) * scale), _even(int(st["height"]) * scale)
    return p


def slice_project(proj: dict, t: float, w: float = WINDOW) -> dict:
    """Bản sao dự án chỉ còn khoảng [t, t+w), dời về 0, GIỮ PHA hiệu ứng:
    _phase = số giây clip đã chạy trước t; _full_d = độ dài clip gốc; _anim_s = gốc hoạt ảnh lớp phủ (có thể âm).
    Chữ/phụ đề không cắt ở đây: bộ dựng lấy từ dự án đầy đủ (ass_source) với độ lệch t."""
    p = P.deep(proj)
    a, b = float(t), float(t) + w
    fps = int(p["settings"].get("fps") or 30)
    for tr in p["tracks"]:
        keep = []
        if tr["kind"] in ("text", "audio"):
            tr["clips"] = []
            continue
        for c in tr["clips"]:
            s, e = float(c["start"]), P.clip_end(c)
            if e <= a + 1e-4 or s >= b - 1e-4:
                continue
            if c.get("kind") in ("text", "mg") or "src_in" not in c:
                continue
            sp = float(c.get("speed", 1.0))
            c["_full_d"] = e - s
            c["_anim_s"] = s - a
            if s < a:
                # pha tính theo khung (như khi xuất: clip bắt đầu ở khung round(s*fps)) để lấy đúng khung nguồn
                ph = max(0.0, (round(a * fps) - round(s * fps)) / fps)
                c["_phase"] = ph
                c["src_in"] = float(c["src_in"]) + ph * sp
                c["src_out"] = float(c["src_in"]) + (e - a) * sp     # mép cuối vẫn đúng chỗ trên timeline
                s = a
            c["start"] = s - a
            if e > b:
                c["src_out"] = float(c["src_in"]) + (b - s) * sp
            keep.append(c)
        tr["clips"] = keep
    p["captions"]["items"] = []
    p["markers"] = []
    return p


def _segment(proj_scaled: dict, a: float, w: float, out: Path, fps: int, crf: int = 26, cancel=None) -> None:
    from .render import render
    sl = slice_project(proj_scaled, a, w)
    render(sl, out, segment={"duration": w, "ass_source": proj_scaled, "ass_offset": a, "fps": fps, "crf": crf},
           cancel=cancel)


def render_tracking_preview(proj, clip_id, targets, source_time, out, cancel=None):
    """Dựng tối đa 8 giây từ bản sao của dự án với mốc tracking chưa lưu."""
    from .motion_tracking import validate_tracks

    snapshot = scaled(proj, 0.5)
    _, clip = P.find_clip(snapshot, clip_id)
    clip["motion_tracking"] = validate_tracks(targets)
    start = float(clip["start"])
    duration = P.clip_duration(clip)
    position = (source_time - float(clip["src_in"])) / float(clip.get("speed", 1))
    fps = int(snapshot["settings"].get("fps") or 30)
    window = min(8.0, duration)
    offset = max(0.0, min(position - 2, duration - window))
    _segment(snapshot, start + offset, window, Path(out), fps, cancel=cancel)
    return start + offset, window


def slice_audio(proj: dict, a: float, b: float) -> dict:
    """Bản sao dự án chỉ còn TIẾNG trong [a, b), dời về 0 — để phát ngay khi tiếng cả timeline chưa dựng xong."""
    p = P.deep(proj)
    for tr in p["tracks"]:
        keep = []
        for c in tr["clips"] if tr["kind"] in ("video", "audio") else []:
            if c.get("kind") in ("text", "mg") or "src_in" not in c:
                continue
            m = p["media"].get(c.get("media"), {})
            if m.get("kind") == "image" or not m.get("has_audio"):
                continue
            s, e = float(c["start"]), P.clip_end(c)
            if e <= a + 1e-4 or s >= b - 1e-4:
                continue
            sp = float(c.get("speed", 1.0))
            if s < a:
                c["src_in"] = float(c["src_in"]) + (a - s) * sp
                c["fade_in"] = 0.0
                s = a
            c["start"] = s - a
            if e > b:
                c["src_out"] = float(c["src_in"]) + (b - s) * sp
                c["fade_out"] = 0.0
            keep.append(c)
        tr["clips"] = keep
    p["captions"]["items"] = []
    return p


def render_still(proj: dict, t: float, out_png: str | Path, scale: float = 0.5, crf: int = 18) -> dict:
    """Ảnh PNG của khung tại t (độ phân giải xem trước). Không có gì tại t -> khung đen."""
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    ps = scaled(proj, scale)
    st = ps["settings"]
    D = P.timeline_duration(proj)
    if t >= D - 1e-3 or not any(tr["clips"] for tr in proj["tracks"]):
        run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             f"color=c=black:s={st['width']}x{st['height']}", "-frames:v", "1", str(out_png)])
        return {"path": str(out_png), "t": float(t), "empty": True}
    with tempfile.TemporaryDirectory(prefix="klacut_still_") as tmp:
        mp4 = Path(tmp) / "still.mp4"
        fps = int(proj["settings"].get("fps") or 30)
        _segment(ps, float(t), max(WINDOW, 2.0 / fps), mp4, fps, crf=crf)
        run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4),
             "-frames:v", "1", str(out_png)])
    return {"path": str(out_png), "t": float(t), "empty": False}


# ================================================================== xem trước để phát
def _code_sig() -> str:
    """Dấu vân tay mã dựng: đổi render.py / preview.py / subtitles.py -> khóa bộ đệm đổi theo, không dùng nhầm."""
    h = hashlib.sha256()
    for f in ("render.py", "color_adjust.py", "preview.py", "subtitles.py", "motion.py", "caption_cards.py", "fonts.py", "luts.py",
              "text3d.py", "text3d_clip.py", "text3d_presets.py", "text3d_anim.py", "motion_tracking.py"):
        fp = Path(__file__).with_name(f)
        if fp.exists():
            h.update(fp.read_bytes())
    return h.hexdigest()[:12]


CODE_SIG = _code_sig()
_VIDEO_ONLY_SKIP = {"id", "name", "volume", "mute", "fade_in", "fade_out", "role", "locked", "_idx"}
_AUDIO_FIELDS = ("start", "src_in", "src_out", "speed", "volume", "mute", "fade_in", "fade_out", "role")


def _media_sig(proj: dict) -> dict:
    sig = {}
    for mid, m in proj["media"].items():
        for path in (m.get("path"), (m.get("matte") or {}).get("path")):
            if path and Path(path).exists():
                stt = Path(path).stat()
                sig[path] = [stt.st_size, int(stt.st_mtime)]
    return sig


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:20]


def _media_key(m: dict, msig: dict) -> dict:
    keep = {k: m.get(k) for k in ("path", "kind", "width", "height", "duration")}
    mt = (m.get("matte") or {}).get("path")
    keep["matte"] = mt
    keep["sig"] = [msig.get(m.get("path")), msig.get(mt)]
    return keep


def segment_key(ps: dict, sl: dict, a: float, w: float, fps: int, msig: dict, behind: bool) -> str:
    """Khóa của 1 đoạn hình = CHỈ những gì làm đổi hình trong [a, a+w):
    clip video/ảnh (bỏ thuộc tính chỉ thuộc về tiếng, mã clip, tên), track video theo thứ tự lớp + con mắt,
    media dùng tới (+ kích thước/ngày sửa file), chữ/phụ đề CHẠM vào đoạn, cỡ khung, fps, mã dựng."""
    b = a + w
    vt = []
    for i, tr in enumerate(t for t in sl["tracks"] if t["kind"] == "video"):
        clips = [] if tr.get("hidden") else [{k: v for k, v in c.items() if k not in _VIDEO_ONLY_SKIP}
                                             for c in tr["clips"]]       # track ẩn (con mắt tắt) = không có hình
        if clips or i == 0:
            vt.append([i, clips])
    used = sorted({c["media"] for t in sl["tracks"] for c in t["clips"] if c.get("media")})
    caps = [] if ps["captions"].get("hidden") else [   # con mắt Phụ đề tắt = đoạn không có phụ đề (khóa đổi)
        it for it in ps["captions"]["items"] if float(it["start"]) < b and float(it["end"]) > a]
    texts = [c for t in ps["tracks"] if t["kind"] == "text" and not t.get("hidden") for c in t["clips"]
             if float(c["start"]) < b and P.clip_end(c) > a]
    st = sl["settings"]
    return _h([ENGINE_VERSION, CODE_SIG, "v", vt, {m: _media_key(sl["media"][m], msig) for m in used},
               {k: st.get(k) for k in ("width", "height", "fps")}, round(a, 4), round(w, 4), fps, behind,
               [caps, ps["captions"].get("style")] if caps else None, texts or None])


def audio_key(proj: dict, msig: dict, extra=None) -> str:
    """Khóa của tiếng cả timeline = chỉ những gì làm đổi tiếng: clip CÓ tiếng (vị trí, đoạn nguồn, tốc độ, âm lượng,
    tắt tiếng, fade, vai trò), cờ tiếng của track (tắt tiếng/solo/âm lượng/ẩn), né nhạc, chuẩn hóa âm lượng, độ dài.
    Dời ảnh hay đổi hiệu ứng hình KHÔNG làm dựng lại tiếng."""
    items = []
    solo = sorted(t["id"] for t in proj["tracks"] if t.get("solo") and t["kind"] in ("video", "audio"))
    for tr in proj["tracks"]:
        if tr["kind"] not in ("video", "audio"):
            continue
        cl = []
        for c in tr["clips"]:
            m = proj["media"].get(c.get("media"), {})
            if c.get("kind") in ("text", "mg") or m.get("kind") == "image" or not m.get("has_audio"):
                continue
            cl.append([m.get("path"), msig.get(m.get("path")), [c.get(k) for k in _AUDIO_FIELDS]])
        if cl:
            items.append([tr["kind"], tr["id"], bool(tr.get("mute")), bool(tr.get("solo")), tr.get("volume", 1.0),
                          bool(tr.get("hidden")) and tr["kind"] == "video", cl])
    st = proj["settings"]
    return _h([ENGINE_VERSION, CODE_SIG, "a", items, solo, {k: st.get(k) for k in ("loudness", "duck", "duck_amount")},
               round(P.timeline_duration(proj), 4), extra])


def plan(proj: dict, quality: str = "vua") -> dict:
    """Danh sách đoạn + khóa bộ đệm của từng đoạn và của tiếng (không dựng gì)."""
    from .render import has_behind
    scale = QUALITY.get(quality, 0.5)
    ps = scaled(proj, scale)
    fps = min(int(proj["settings"].get("fps") or 30), 30)
    D = P.timeline_duration(proj)
    msig = _media_sig(proj)
    behind = has_behind(proj)
    segs = []
    n = max(1, int((D - 1e-6) // SEG) + 1)
    for i in range(n):
        a = i * SEG
        w = min(SEG, D - a)
        if w <= 1e-3:
            break
        sl = slice_project(ps, a, w)
        segs.append({"i": i, "a": a, "w": w, "key": segment_key(ps, sl, a, w, fps, msig, behind)})
    akey = audio_key(proj, msig)
    return {"segments": segs, "audio_key": akey, "fps": fps, "scale": scale, "duration": D, "proj": ps,
            "audio_proj": P.deep(proj), "msig": msig, "quality": quality,
            "key": _h([s["key"] for s in segs] + [akey])}


class Engine:
    """Bộ dựng xem trước chạy nền, nhiều luồng, có hàng đợi ƯU TIÊN quanh đầu phát và HỦY việc cũ.

    - set_project(): đổi phiên bản timeline -> việc đang dựng mà phiên bản mới không cần nữa bị hủy (dừng FFmpeg).
    - set_focus(t): đoạn chứa t, rồi tiếng, rồi các đoạn phía sau t được dựng trước.
    - window(t): file phát được NGAY từ đoạn chứa t gồm các đoạn liền nhau đã sẵn sàng (+ tiếng).
    - full(): file đầy đủ khi mọi đoạn đã xong.
    Bộ đệm chỉ chứa dữ liệu tạm sinh ra từ dự án (đoạn hình, tiếng, file ghép) — xóa đi chỉ phải dựng lại."""

    def __init__(self, cache_dir: str | Path, workers: int | None = None, on_event: Callable | None = None):
        self.cache = Path(cache_dir)
        for d in ("seg", "audio", "out"):
            (self.cache / d).mkdir(parents=True, exist_ok=True)
        self.cv = threading.Condition()
        self.plan: dict | None = None
        self.gen = 0
        self.focus = 0.0
        self.want_awin: tuple[float, float] | None = None
        self.urgent = False                 # đang chờ để PHÁT: chỉ chạy việc cần cho đoạn tại đầu phát
        self.inflight: dict[str, threading.Event] = {}
        self.failed: dict[str, str] = {}
        self.stats = {"seg_hit": 0, "seg_miss": 0, "audio_hit": 0, "audio_miss": 0, "cancelled": 0, "errors": 0}
        self.on_event = on_event
        self._stop = False
        # ít luồng hơn (trước: tới 6) — mỗi FFmpeg đã tự dùng nhiều nhân; nhiều luồng cùng lúc làm giật giao diện
        self.n_workers = workers or max(2, min(3, (os.cpu_count() or 4) // 4))
        self._threads = [threading.Thread(target=self._worker, daemon=True, name=f"klacut-pv{i}")
                         for i in range(self.n_workers)]
        for th in self._threads:
            th.start()

    # ------------------------------------------------------------ đường dẫn
    def seg_path(self, key: str) -> Path:
        return self.cache / "seg" / f"{key}.mp4"

    def audio_path(self, key: str) -> Path:
        return self.cache / "audio" / f"{key}.m4a"

    # ------------------------------------------------------------ điều khiển
    def set_project(self, proj: dict, quality: str = "vua") -> dict:
        pl = plan(proj, quality)
        with self.cv:
            old = self.plan
            self.plan = pl
            self.gen += 1
            self.want_awin = None
            need = {s["key"] for s in pl["segments"]} | {pl["audio_key"]}
            for key, ev in list(self.inflight.items()):
                if key not in need and not ev.is_set():
                    ev.set()                               # việc của phiên bản cũ không còn cần -> hủy
                    self.stats["cancelled"] += 1
            old_keys = {s["key"] for s in old["segments"]} | {old["audio_key"]} if old else set()
            for s in pl["segments"]:
                if s["key"] not in old_keys:
                    self.stats["seg_hit" if self.seg_path(s["key"]).exists() else "seg_miss"] += 1
            if pl["audio_key"] not in old_keys:
                self.stats["audio_hit" if self.audio_path(pl["audio_key"]).exists() else "audio_miss"] += 1
            self.failed.clear()
            self.cv.notify_all()
        return pl

    def set_focus(self, t: float) -> None:
        with self.cv:
            self.focus = max(0.0, float(t))
            self.cv.notify_all()

    def set_urgent(self, on: bool) -> None:
        """Bật khi người dùng đang chờ phát: CPU dồn cho đoạn tại đầu phát + tiếng; tắt khi đã phát được."""
        with self.cv:
            self.urgent = bool(on)
            self.cv.notify_all()

    def request_quick_audio(self, t: float) -> None:
        """Tiếng cả timeline chưa xong: dựng nhanh tiếng 2 đoạn từ đoạn chứa t để phát được ngay."""
        with self.cv:
            pl = self.plan
            if pl is None or self.audio_path(pl["audio_key"]).exists():
                return
            i = min(len(pl["segments"]) - 1, int(max(0.0, t) // SEG))
            a = pl["segments"][i]["a"]
            self.want_awin = (a, min(pl["duration"], a + 2 * SEG))
            self.cv.notify_all()

    def shutdown(self) -> None:
        with self.cv:
            self._stop = True
            for ev in self.inflight.values():
                ev.set()
            self.cv.notify_all()

    # ------------------------------------------------------------ trạng thái
    def ready(self, pl: dict | None = None) -> tuple[int, int]:
        pl = pl or self.plan
        if pl is None:
            return 0, 0
        n = sum(1 for s in pl["segments"] if self.seg_path(s["key"]).exists())
        a = 1 if self.audio_path(pl["audio_key"]).exists() else 0
        return n + a, len(pl["segments"]) + 1

    def _awin_key(self, pl: dict, a: float, b: float) -> str:
        return audio_key(pl["audio_proj"], pl["msig"], extra=["win", round(a, 3), round(b, 3)])

    # ------------------------------------------------------------ hàng đợi
    def _pick(self):
        pl = self.plan
        if pl is None:
            return None
        segs = pl["segments"]
        fi = min(len(segs) - 1, int(self.focus // SEG)) if segs else 0

        def seg_job(s):
            if s["key"] in self.inflight or s["key"] in self.failed or self.seg_path(s["key"]).exists():
                return None
            return ("seg", s, pl)
        if self.want_awin is not None:
            a, b = self.want_awin
            k = self._awin_key(pl, a, b)
            if k not in self.inflight and k not in self.failed and not self.audio_path(k).exists():
                return ("awin", (a, b, k), pl)
        order = [segs[fi]] if segs else []
        jobs = [seg_job(s) for s in order]
        if jobs and jobs[0]:
            return jobs[0]
        ak = pl["audio_key"]
        if self.urgent and self.want_awin is not None:
            return None                      # đang chờ phát: đoạn + tiếng nhanh đã đủ, chưa chạy việc khác
        if ak not in self.inflight and ak not in self.failed and not self.audio_path(ak).exists():
            return ("audio", ak, pl)
        if self.urgent:
            return None
        for s in segs[fi + 1:] + segs[:fi][::-1]:
            j = seg_job(s)
            if j:
                return j
        return None

    def _worker(self) -> None:
        while True:
            with self.cv:
                job = None
                while not self._stop:
                    job = self._pick()
                    if job:
                        break
                    self.cv.wait()
                if self._stop:
                    return
                kind, arg, pl = job
                key = arg["key"] if kind == "seg" else (arg if kind == "audio" else arg[2])
                ev = threading.Event()
                self.inflight[key] = ev
            ok, err = False, None
            import time as _t
            t0 = _t.time()
            try:
                self._run(kind, arg, pl, ev)
                ok = True
            except InterruptedError:
                pass
            except Exception as e:                    # lỗi dựng: ghi lại để báo người dùng, không thử lại vô hạn
                err = f"{type(e).__name__}: {e}"
            with self.cv:
                self.inflight.pop(key, None)
                if ok:
                    js = self.stats.setdefault("jobs", {}).setdefault(kind, [0, 0.0])
                    js[0] += 1
                    js[1] = round(js[1] + _t.time() - t0, 3)
                if err:
                    self.failed[key] = err
                    self.stats["errors"] += 1
                self.cv.notify_all()
            if self.on_event is not None:
                self.on_event({"kind": kind, "ok": ok, "error": err, "plan_key": pl["key"],
                               "seg": arg["i"] if kind == "seg" else None})

    def _run(self, kind: str, arg, pl: dict, ev: threading.Event) -> None:
        from .render import render_audio
        if kind == "seg":
            out = self.seg_path(arg["key"])
            tmp = out.with_name(f"{out.stem}.tmp{threading.get_ident()}.mp4")
            try:
                _segment(pl["proj"], arg["a"], arg["w"], tmp, pl["fps"], cancel=ev)
                os.replace(tmp, out)
            finally:
                if tmp.exists():
                    tmp.unlink()
        else:
            if kind == "audio":
                out, proj, dur = self.audio_path(arg), pl["audio_proj"], None
            else:
                a, b, k = arg
                out, proj, dur = self.audio_path(k), slice_audio(pl["audio_proj"], a, b), b - a
            tmp = out.with_name(f"{out.stem}.tmp{threading.get_ident()}.m4a")
            try:
                render_audio(proj, tmp, duration=dur, cancel=ev)
                os.replace(tmp, out)
            finally:
                if tmp.exists():
                    tmp.unlink()

    # ------------------------------------------------------------ ghép file để phát
    def _concat(self, pl: dict, segs: list[dict], audio: Path, a_off: float, out: Path) -> None:
        if out.exists():
            return
        lst = out.with_suffix(f".{threading.get_ident()}.txt")
        lst.write_text("".join(f"file '{self.seg_path(s['key']).as_posix()}'\n" for s in segs), encoding="utf-8")
        dur = segs[-1]["a"] + segs[-1]["w"] - segs[0]["a"]
        tmp = out.with_name(f"{out.stem}.tmp{threading.get_ident()}.mp4")
        a_in = ["-ss", f"{a_off:.3f}"] if a_off > 1e-6 else []
        try:
            run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                 "-i", str(lst), *a_in, "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                 "-t", f"{dur:.3f}", "-movflags", "+faststart", str(tmp)])
            os.replace(tmp, out)
        finally:
            for f in (lst, tmp):
                if f.exists():
                    f.unlink()

    def window(self, t: float, pl: dict | None = None) -> dict | None:
        """File phát được ngay từ đoạn chứa t (các đoạn liền nhau đã xong + tiếng). None nếu đoạn đó chưa xong."""
        pl = pl or self.plan
        if pl is None or not pl["segments"]:
            return None
        segs = pl["segments"]
        i0 = min(len(segs) - 1, int(max(0.0, t) // SEG))
        run_ = []
        for s in segs[i0:]:
            if not self.seg_path(s["key"]).exists():
                break
            run_.append(s)
        if not run_:
            return None
        full_audio = self.audio_path(pl["audio_key"])
        if full_audio.exists():
            audio, a_off, akey = full_audio, run_[0]["a"], pl["audio_key"]
        else:
            got = None
            with self.cv:
                win = self.want_awin
            if win is not None:
                k = self._awin_key(pl, *win)
                if self.audio_path(k).exists() and win[0] <= run_[0]["a"] + 1e-6:
                    got = (self.audio_path(k), run_[0]["a"] - win[0], k, win[1])
            if got is None:
                return None
            audio, a_off, akey, end = got
            run_ = [s for s in run_ if s["a"] + s["w"] <= end + 1e-6] or run_[:1]
        is_full = i0 == 0 and len(run_) == len(segs) and audio == full_audio
        name = (f"preview_{pl['key']}.mp4" if is_full
                else f"part_{_h([s['key'] for s in run_] + [akey, a_off])}.mp4")
        out = self.cache / "out" / name
        self._concat(pl, run_, audio, a_off, out)
        return {"path": str(out), "key": pl["key"], "offset": run_[0]["a"],
                "duration": run_[-1]["a"] + run_[-1]["w"] - run_[0]["a"], "full": is_full,
                "timeline_duration": pl["duration"], "segments": len(run_), "temp_audio": audio != full_audio}

    def full(self, pl: dict | None = None) -> dict | None:
        pl = pl or self.plan
        if pl is None:
            return None
        r = self.window(0.0, pl)
        return r if r and r["full"] else None

    def wait_full(self, timeout: float = 600.0) -> dict:
        """Chờ (đồng bộ) tới khi có bản đầy đủ của phiên bản hiện tại — dùng cho dòng lệnh và kiểm thử."""
        import time as _t
        t0 = _t.time()
        with self.cv:
            pl = self.plan
        while _t.time() - t0 < timeout:
            r = self.full(pl)
            if r:
                return r
            with self.cv:
                if self.failed:
                    raise RuntimeError("Dựng xem trước lỗi: " + "; ".join(self.failed.values()))
                self.cv.wait(timeout=0.5)
        raise TimeoutError("Dựng xem trước quá lâu")


def build_preview(proj: dict, cache_dir: str | Path, quality: str = "vua",
                  progress: Callable[[int, int], None] | None = None,
                  cancel: threading.Event | None = None, workers: int | None = None,
                  start: float = 0.0, count: int | None = None) -> dict:
    """Dựng (đồng bộ) bản xem trước bằng Engine -> {"path", "key", "offset", "duration", "full", "built", "reused"}.
    start/count: chỉ cần `count` đoạn tính từ đoạn chứa `start` (để phát ngay)."""
    if not any(t["clips"] for t in proj["tracks"]):
        raise RuntimeError("Timeline đang trống")
    import time as _t
    done = threading.Event()

    def ev(_e):
        done.set()
    eng = Engine(cache_dir, workers=workers, on_event=ev)
    try:
        pl = eng.set_project(proj, quality)
        before = sum(1 for s in pl["segments"] if eng.seg_path(s["key"]).exists())
        eng.set_focus(start)
        total = len(pl["segments"]) + 1
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Đã hủy dựng xem trước")
            if eng.failed:
                raise RuntimeError("Dựng xem trước lỗi: " + "; ".join(eng.failed.values()))
            n, tot = eng.ready(pl)
            if progress:
                progress(n, tot)
            if count is None:
                r = eng.full(pl)
            else:
                i0 = min(len(pl["segments"]) - 1, int(max(0.0, start) // SEG))
                need = pl["segments"][i0:i0 + count]
                ok = all(eng.seg_path(s["key"]).exists() for s in need) and eng.audio_path(pl["audio_key"]).exists()
                r = None
                if ok:
                    r = eng.window(start, pl)
                    if r and r["segments"] > len(need):     # chỉ lấy đúng count đoạn
                        r = _limit(eng, pl, need, r)
            if r:
                built = sum(1 for s in pl["segments"] if eng.seg_path(s["key"]).exists()) - before
                return {**r, "built": built, "reused": total - 1 - built, "stats": dict(eng.stats)}
            done.wait(0.5)
            done.clear()
    finally:
        eng.shutdown()


def _limit(eng: Engine, pl: dict, segs: list[dict], r: dict) -> dict:
    a_off = segs[0]["a"]
    out = eng.cache / "out" / f"part_{_h([s['key'] for s in segs] + [pl['audio_key'], a_off])}.mp4"
    eng._concat(pl, segs, eng.audio_path(pl["audio_key"]), a_off, out)
    full = a_off == 0 and len(segs) == len(pl["segments"])
    return {**r, "path": str(out), "offset": a_off, "duration": segs[-1]["a"] + segs[-1]["w"] - a_off,
            "full": full, "segments": len(segs)}


def prune(cache_dir: str | Path, keep: set[str], max_mb: int = 1500) -> int:
    """Dọn bộ đệm xem trước (chỉ thư mục đệm của KLACUT, chỉ dữ liệu tạm sinh lại được):
    giữ file đang dùng (keep: tên file); bỏ file ghép cũ; vượt max_mb thì xóa đoạn/tiếng cũ nhất trước.
    Bỏ qua file đang bị khóa (đang phát). Trả về số file đã xóa."""
    cache = Path(cache_dir)
    if not cache.exists():
        return 0
    files = sorted((f for f in cache.rglob("*") if f.is_file()), key=lambda f: f.stat().st_mtime)
    total = sum(f.stat().st_size for f in files)
    n = 0
    for f in files:
        if f.name in keep:
            continue
        old_out = f.name.startswith(("preview_", "part_"))
        if total <= max_mb * 1e6 and not old_out:
            continue
        sz = f.stat().st_size
        try:
            f.unlink()
        except OSError:
            continue                        # đang mở trong trình phát -> lần sau dọn
        total -= sz
        n += 1
    return n
