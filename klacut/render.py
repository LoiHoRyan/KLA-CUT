"""Bien du an JSON thanh lenh FFmpeg (filter_complex) va xuat video.

Xuat dung NVENC (card NVIDIA) neu co, tu dong lui ve libx264.
Preview va xuat dung chung mot bo dung (build_graph) nen "thay gi xuat nay".
"""
from __future__ import annotations

import logging
import math
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from . import project as P
from .color_adjust import tone_filter, vignette_filter
from .fonts import stage as stage_fonts
from .transitions import DEFAULT_XFADE, MAX_DUR, XFADE, is_luma, is_xfade
from .subtitles import build_ass
from .util import CREATE_NO_WINDOW, find_binary, load_config, proc_flags, run

log = logging.getLogger("klacut.render")

PRESETS = {
    "tiktok": {"w": 1080, "h": 1920, "fps": 30, "cq": 21, "maxrate": "16M", "abr": "192k"},
    "reels": {"w": 1080, "h": 1920, "fps": 30, "cq": 21, "maxrate": "16M", "abr": "192k"},
    "shorts": {"w": 1080, "h": 1920, "fps": 30, "cq": 21, "maxrate": "16M", "abr": "192k"},
    "youtube_1080p": {"w": 1920, "h": 1080, "fps": 30, "cq": 20, "maxrate": "20M", "abr": "256k"},
    "square": {"w": 1080, "h": 1080, "fps": 30, "cq": 21, "maxrate": "12M", "abr": "192k"},
}

_ENCODER_CACHE: dict[str, bool] = {}
_FILTER_SCRIPT_FLAG_CACHE: dict[str, str] = {}


def filter_complex_script_flag() -> str:
    """FFmpeg 8+ bỏ -filter_complex_script, dùng -/filter_complex (có từ FFmpeg 7)."""
    ff = find_binary("ffmpeg")
    if ff not in _FILTER_SCRIPT_FLAG_CACHE:
        try:
            p = subprocess.run(
                [ff, "-hide_banner", "-h", "long"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=proc_flags(),
            )
            has_legacy = p.returncode == 0 and "-filter_complex_script" in p.stdout
        except (OSError, RuntimeError):
            has_legacy = True
        _FILTER_SCRIPT_FLAG_CACHE[ff] = "-filter_complex_script" if has_legacy else "-/filter_complex"
    return _FILTER_SCRIPT_FLAG_CACHE[ff]


def nvenc_ok(force: bool = False) -> bool:
    if "nvenc" in _ENCODER_CACHE and not force:
        return _ENCODER_CACHE["nvenc"]
    try:
        p = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            "color=c=black:s=256x256:d=0.2", "-frames:v", "3", "-c:v", "h264_nvenc",
                            "-f", "null", "-"], capture_output=True, creationflags=proc_flags())
        ok = p.returncode == 0
    except Exception:
        ok = False
    _ENCODER_CACHE["nvenc"] = ok
    return ok


def pick_encoder(choice: str | None = None) -> str:
    choice = (choice or load_config().get("export_encoder") or "auto").lower()
    if choice in ("x264", "libx264", "cpu"):
        return "libx264"
    if choice in ("nvenc", "h264_nvenc"):
        return "h264_nvenc"
    return "h264_nvenc" if nvenc_ok() else "libx264"


# ---------------------------------------------------------------- GIAI ĐOẠN 2: giải mã GPU (NVDEC)
# Đo thật (DJI HEVC Main10 1080x1920 60fps, máy người dùng): giải mã 20s CPU 4,21s / NVDEC 2,36s.
# -hwaccel cuda KHÔNG kèm -hwaccel_output_format: khung giải mã xong tự chép về RAM -> bộ lọc giữ nguyên như cũ.
HW_CODECS = ("hevc", "h264")
HW_MAX_INPUTS = 4          # tối đa số input giải mã GPU trong MỘT tiến trình FFmpeg (xem trước chạy 2-3 tiến trình song song)
_HW_CACHE: dict[str, bool] = {}
_HW_BAD: set[str] = set()   # file từng lỗi khi giải mã GPU trong phiên này -> luôn dùng CPU
_VCODEC_CACHE: dict[tuple, str] = {}


def hwdec_available(force: bool = False) -> bool:
    """FFmpeg có hwaccel cuda VÀ có GPU NVIDIA dùng được (nvenc_ok). Kết quả lưu tạm trong phiên."""
    if "cuda" in _HW_CACHE and not force:
        return _HW_CACHE["cuda"]
    try:
        p = subprocess.run([find_binary("ffmpeg"), "-hide_banner", "-hwaccels"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=proc_flags())
        ok = p.returncode == 0 and "cuda" in p.stdout.split() and nvenc_ok(force)
    except (OSError, RuntimeError):
        ok = False
    _HW_CACHE["cuda"] = ok
    return ok


def hwdec_wanted(export: bool = False) -> bool:
    """Cài đặt "gpu_decode": "auto" (mặc định) | "off" (luôn CPU).
    Xuất video chỉ dùng GPU giải mã khi "gpu_decode_export" = True (bật sau khi đã nghiệm thu thật)."""
    cfg = load_config()
    if str(cfg.get("gpu_decode", "auto")).lower() in ("off", "cpu", "false", "0"):
        return False
    if export and not cfg.get("gpu_decode_export", False):
        return False
    return hwdec_available()


def _vcodec(m: dict) -> str:
    vc = m.get("vcodec")
    if vc:
        return str(vc).lower()
    path = m.get("path") or ""
    try:
        key = (path, Path(path).stat().st_mtime_ns)
    except OSError:
        return ""
    if key not in _VCODEC_CACHE:
        r = run([find_binary("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=codec_name", "-of", "default=nw=1:nk=1", path], check=False)
        _VCODEC_CACHE[key] = (r.stdout or "").strip().lower()
    return _VCODEC_CACHE[key]


_ALPHA_CACHE: dict[tuple, bool] = {}


def has_alpha(path: str) -> bool:
    """File hình có kênh trong suốt? (PNG/WebP có alpha, ProRes 4444, VP9/VP8 alpha, QuickTime Animation…)."""
    p = Path(path)
    try:
        key = (str(p), p.stat().st_mtime_ns)
    except OSError:
        return False
    if key in _ALPHA_CACHE:
        return _ALPHA_CACHE[key]
    r = run([find_binary("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=pix_fmt,codec_name:stream_tags=alpha_mode", "-of", "default=nw=1", str(p)], check=False)
    out = (r.stdout or b"").decode("utf-8", "replace").lower()
    fmt = next((ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("pix_fmt=")), "")
    alpha = (any(x in fmt for x in ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya8", "ya16", "pal8"))
             or "alpha_mode=1" in out)
    _ALPHA_CACHE[key] = alpha
    return alpha


def _even(v: float) -> int:
    return max(2, int(math.ceil(v / 2.0) * 2))


def _atempo(speed: float) -> str:
    chain, s = [], speed
    while s > 2.0:
        chain.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        chain.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 1e-6:
        chain.append(f"atempo={s:.5f}")
    return ",".join(chain)


class Graph:
    def __init__(self, proj: dict, *, draft: bool = False, preset: str = "tiktok", with_audio: bool = True,
                 duration: float | None = None, ass_source: dict | None = None, ass_offset: float = 0.0,
                 hwdec: bool = False):
        """with_audio=False: chỉ dựng hình (xem trước từng đoạn). duration: ép độ dài đầu ra.
        ass_source/ass_offset: chữ/phụ đề lấy từ dự án ĐẦY ĐỦ, thời gian lệch ass_offset giây — để một đoạn cắt
        của timeline vẽ chữ đúng pha hiệu ứng như khi xuất cả video."""
        self.p = proj
        self.with_audio = with_audio
        self.hwdec = bool(hwdec)
        self.hw_paths: list[str] = []          # các file đang giải mã bằng GPU trong đồ thị này
        if ass_source is not None:
            ass_source = P.deep(ass_source)
            for tr in ass_source["tracks"]:
                if tr.get("hidden") and tr["kind"] == "text":
                    tr["clips"] = []
        self.ass_source = ass_source
        self.ass_offset = float(ass_offset or 0.0)
        self.lut_files: dict[str, Path] = {}            # tên file trong luts/ của thư mục dựng -> file .cube đệm
        self.tracking_ass: dict[str, str] = {}
        self.missing_luts: set[str] = set()             # LUT nhập ngoài không còn trên máy -> bỏ qua, báo người dùng
        original_duration = P.timeline_duration(proj)
        solo = any(t.get('solo') for t in proj['tracks'] if t['kind'] in ('video', 'audio'))
        for track in proj['tracks']:
            for clip in track['clips']:
                if track.get('mute') or (solo and not track.get('solo')):
                    clip['mute'] = True
                tv = float(track.get('volume', 1.0))       # âm lượng cả track (track_set volume)
                if abs(tv - 1.0) > 1e-4:
                    clip['volume'] = float(clip.get('volume', 1.0)) * tv
            if track.get('hidden') and track['kind'] in ('video', 'text'):
                track['clips'] = []
        self.W = int(proj["settings"]["width"])
        self.H = int(proj["settings"]["height"])
        self.fps = int(proj["settings"]["fps"])
        # Mốc 6: preset có thể là dict thông số mã hóa (xuất đa tỷ lệ) — khung = đúng settings của dự án đã dẫn xuất
        pr = {**PRESETS["tiktok"], **preset} if isinstance(preset, dict) else PRESETS.get(preset, PRESETS["tiktok"])
        self.preset = pr
        self.out_w, self.out_h = ((self.W, self.H) if isinstance(preset, dict) or preset not in ("youtube_1080p", "square")
                                  else (pr["w"], pr["h"]))
        self.draft = draft
        if draft:
            self.out_w, self.out_h = _even(self.W / 2), _even(self.H / 2)
        self.inputs: list[list[str]] = []
        self.lines: list[str] = []
        self.duration = max(float(duration) if duration else original_duration, 0.1)
        self._n = 0
        self.behind = has_behind(ass_source if ass_source is not None else proj)   # có chữ/đồ họa đặt SAU người
        self.person_parts: list[str] = []

    # ----------------------------------------------------------- tien ich
    def lab(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}{self._n}"

    def media_path(self, mid: str) -> str:
        m = self.p["media"].get(mid)
        if not m:
            raise RuntimeError(f"Clip tham chiếu media '{mid}' không còn trong dự án")
        if not Path(m["path"]).exists():
            raise RuntimeError(f"Không thấy file nguồn: {m['path']}")
        return m["path"]

    def add_input(self, clip: dict) -> int:
        m = self.p["media"][clip["media"]]
        dur = float(clip["src_out"]) - float(clip["src_in"])
        if m["kind"] == "image":
            # ảnh: đọc & giải mã MỘT lần, lặp khung sau khi đã thu về cỡ khung hình (xem video_segment).
            # Trước đây -loop 1 giải mã lại ảnh gốc (vd. JPG 24MP) 30 lần/giây -> rất chậm khi xuất và xem trước.
            args = ["-i", self.media_path(clip["media"])]
        else:
            path = self.media_path(clip["media"])
            args = ["-ss", f"{float(clip['src_in']):.3f}", "-t", f"{dur:.3f}", "-i", path]
            if (self.hwdec and m.get("kind") == "video" and len(self.hw_paths) < HW_MAX_INPUTS
                    and path not in _HW_BAD and _vcodec(m) in HW_CODECS):
                args = ["-hwaccel", "cuda"] + args
                self.hw_paths.append(path)
        self.inputs.append(args)
        return len(self.inputs) - 1

    def fit_chain(self, clip: dict, src: str, dst: str, transparent: bool = False) -> None:
        W, H = self.W, self.H
        fit = clip.get("fit", "cover")
        fx, fy = float(clip.get("focus_x", 0.5)), float(clip.get("focus_y", 0.5))
        zoom = max(1.0, float(clip.get("zoom", 1.0)))
        if fit == "contain":
            pad = "black@0.0" if transparent else "black"
            self.lines.append(f"[{src}]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                              f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={pad}[{dst}]")
        elif fit == "blur":
            a, b, bg, fg = self.lab("s"), self.lab("s"), self.lab("b"), self.lab("f")
            self.lines.append(f"[{src}]split=2[{a}][{b}]")
            self.lines.append(f"[{a}]scale={W}:{H}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                              f"crop={W}:{H},boxblur=40:6[{bg}]")
            self.lines.append(f"[{b}]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2[{fg}]")
            self.lines.append(f"[{bg}][{fg}]overlay=(W-w)/2:(H-h)/2[{dst}]")
        else:  # cover
            sw, sh = _even(W * zoom), _even(H * zoom)
            self.lines.append(f"[{src}]scale={sw}:{sh}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                              f"crop={W}:{H}:(iw-{W})*{fx:.4f}:(ih-{H})*{fy:.4f}[{dst}]")

    # ----------------------------------------------------------- tách người (matte)
    def uses_matte(self, clip: dict) -> bool:
        m = self.p["media"].get(clip.get("media"), {})
        mt = m.get("matte") or {}
        return bool(mt.get("path")) and Path(mt["path"]).exists() and m.get("kind") == "video" and (
            bool(clip.get("bg")) or bool(clip.get("outline")) or self.behind)

    def _color_src(self, color: str, d: float, alpha: float = 1.0) -> str:
        lab = self.lab("cs")
        c = color.lstrip("#")
        self.lines.append(f"color=c=0x{c}@{alpha:.2f}:s={self.W}x{self.H}:r={self.fps}:d={d:.4f},"
                          f"format={'yuva420p' if alpha < 1 else 'yuv420p'},setsar=1[{lab}]")
        return lab

    def matte_segment(self, clip: dict) -> tuple[str, str]:
        """Trả về (khung nền+người đã ghép, lớp người có alpha) cho 1 clip có matte."""
        W, H, fps = self.W, self.H, self.fps
        m = self.p["media"][clip["media"]]
        idx = self.add_input(clip)
        clip["_idx"] = idx
        src_dur = float(clip["src_out"]) - float(clip["src_in"])
        self.inputs.append(["-ss", f"{float(clip['src_in']):.3f}", "-t", f"{src_dur:.3f}", "-i", m["matte"]["path"]])
        midx = len(self.inputs) - 1
        sp = float(clip.get("speed", 1.0))
        d = P.clip_duration(clip)
        a1, a2, mm, pr = self.lab("ma"), self.lab("ma"), self.lab("mm"), self.lab("pr")
        mw, mh = _even(m.get("width") or W), _even(m.get("height") or H)
        bg = clip.get("bg") or {}
        typ = bg.get("type", "none")
        need_orig = typ in ("none", "blur", "mono") or (typ == "image" and not (bg.get("path") and Path(bg["path"]).exists()))
        if need_orig:
            self.lines.append(f"[{idx}:v:0]setpts=(PTS-STARTPTS)/{sp:.5f},fps={fps},scale={mw}:{mh},format=yuv420p,"
                              f"split=2[{a1}][{a2}]")
        else:
            self.lines.append(f"[{idx}:v:0]setpts=(PTS-STARTPTS)/{sp:.5f},fps={fps},scale={mw}:{mh},format=yuv420p[{a1}]")
        self.lines.append(f"[{midx}:v:0]setpts=(PTS-STARTPTS)/{sp:.5f},fps={fps},scale={mw}:{mh},format=gray[{mm}]")
        self.lines.append(f"[{a1}][{mm}]alphamerge,format=yuva420p[{pr}]")
        # đặt người vào khung (cover/contain; nền trong suốt)
        fit = clip.get("fit", "cover")
        fx, fy = float(clip.get("focus_x", 0.5)), float(clip.get("focus_y", 0.5))
        zoom = max(1.0, float(clip.get("zoom", 1.0)))
        pf = self.lab("pf")
        if fit == "cover":
            sw, sh = _even(W * zoom), _even(H * zoom)
            self.lines.append(f"[{pr}]scale={sw}:{sh}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                              f"crop={W}:{H}:(iw-{W})*{fx:.4f}:(ih-{H})*{fy:.4f},setsar=1[{pf}]")
        else:
            self.lines.append(f"[{pr}]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                              f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black@0.0,setsar=1[{pf}]")
        person = self.motion_chain(clip, pf)
        # nền
        if typ == "color":
            back = self._color_src(bg.get("color") or "#6C3CF0", d)
        elif typ == "gradient":
            back = self.lab("gr")
            c0 = (bg.get("color") or "#6C3CF0").lstrip("#")
            c1 = (bg.get("color2") or "#FF3CAC").lstrip("#")
            spd = float(bg.get("speed", 0.004))
            self.lines.append(f"gradients=s={W}x{H}:c0=0x{c0}:c1=0x{c1}:x0=0:y0=0:x1={W}:y1={H}:d={d:.4f}:r={fps}"
                              f":speed={spd},format=yuv420p,setsar=1[{back}]")
        elif typ == "image" and bg.get("path") and Path(bg["path"]).exists():
            self.inputs.append(["-loop", "1", "-framerate", str(fps), "-t", f"{d:.3f}", "-i", bg["path"]])
            back = self.lab("bi")
            self.lines.append(f"[{len(self.inputs) - 1}:v:0]scale={W}:{H}:force_original_aspect_ratio=increase,"
                              f"crop={W}:{H}{',hue=s=0' if bg.get('mono') else ''},format=yuv420p,setsar=1[{back}]")
        else:   # none / blur: dùng chính video gốc (blur = làm mờ mạnh)
            fitted = self.lab("bf")
            c2 = dict(clip)
            if typ in ("blur", "mono"):
                c2["fit"] = "cover"
            self.fit_chain(c2, a2, fitted)
            back = self.motion_chain(c2, fitted)
            if typ == "blur":
                b2 = self.lab("bb")
                k = int(max(8, min(60, float(bg.get("amount", 30)))))
                self.lines.append(f"[{back}]boxblur={k}:4,eq=brightness=-0.04[{b2}]")
                back = b2
            elif typ == "mono":             # nền đen trắng, người giữ màu
                b2 = self.lab("bm")
                self.lines.append(f"[{back}]hue=s=0,eq=contrast=1.12:brightness=-0.03[{b2}]")
                back = b2
        # viền sáng quanh người
        ol = clip.get("outline") or {}
        p_use = person
        if ol:
            p1, p2, gm, glow, b3 = self.lab("p"), self.lab("p"), self.lab("gm"), self.lab("gl"), self.lab("b")
            self.lines.append(f"[{person}]split=2[{p1}][{p2}]")
            sz = max(2.0, float(ol.get("size", 10))) * min(W, H) / 1080
            self.lines.append(f"[{p2}]alphaextract,gblur=sigma={sz:.1f},lut=y='min(255,val*3.2)'[{gm}]")
            gc = self._color_src(ol.get("color") or "#FFFFFF", d)
            self.lines.append(f"[{gc}][{gm}]alphamerge[{glow}]")
            self.lines.append(f"[{back}][{glow}]overlay=format=auto[{b3}]")
            back, p_use = b3, p1
        out, person_out = self.lab("v"), self.lab("pp")
        if self.behind:
            p3 = self.lab("p")
            self.lines.append(f"[{p_use}]split=2[{p3}][{person_out}]")
            p_use = p3
        self.lines.append(f"[{back}][{p_use}]overlay=format=auto,format=yuv420p,setsar=1[{out}]")
        out = self.color_chain(clip, out)
        return out, (person_out if self.behind else "")

    # ----------------------------------------------------------- chuyển động máy quay
    def motion_chain(self, clip: dict, src: str) -> str:
        """Ken Burns (phóng/lia chậm) + zoom giật theo beat, áp lên khung đã lấp đầy WxH."""
        kb = clip.get("kenburns") or {}
        punch = clip.get("punch") or {}
        times = [float(x) for x in (punch.get("times") or [])][:120]
        mode = (kb.get("mode") or "none").lower()
        if mode == "none" and not times:
            return src
        W, H = self.W, self.H
        d = max(float(clip.get("_full_d") or P.clip_duration(clip)), 0.1)   # đoạn cắt: vẫn tính trên cả clip gốc
        s = max(0.02, min(0.6, float(kb.get("strength", 0.15))))
        q = f"min(1,max(0,t/{d:.3f}))"                       # tiến độ 0..1 trong clip
        ease = f"(0.5-0.5*cos(PI*{q}))"                       # mượt đầu/cuối
        fx, fy = float(kb.get("focus_x", 0.5)), float(kb.get("focus_y", 0.5))
        z, X, Y = "1", f"{fx:.3f}", f"{fy:.3f}"
        if mode == "in":
            z = f"(1+{s:.3f}*{ease})"
        elif mode == "out":
            z = f"(1+{s:.3f}*(1-{ease}))"
        elif mode in ("panl", "panr", "left", "right"):
            z = f"(1+{s:.3f})"
            a, b = (0.85, 0.15) if mode in ("panl", "left") else (0.15, 0.85)
            X = f"({a}+({b - a})*{ease})"
        elif mode in ("up", "down"):
            z = f"(1+{s:.3f})"
            a, b = (0.85, 0.15) if mode == "up" else (0.15, 0.85)
            Y = f"({a}+({b - a})*{ease})"
        if times:
            amt = max(0.01, min(0.4, float(punch.get("amount", 0.08))))
            dec = max(0.04, float(punch.get("decay", 0.12)))
            terms = "+".join(f"gte(t,{t0:.3f})*exp(-(t-{t0:.3f})/{dec:.3f})" for t0 in times)
            z = f"{z}*(1+{amt:.3f}*min(1,{terms}))"
        out, sc = self.lab("k"), self.lab("k")
        self.lines.append(f"[{src}]scale=w='trunc({W}*{z}/2)*2+2':h=-2:eval=frame:flags=bicubic[{sc}]")
        self.lines.append(f"[{sc}]crop={W}:{H}:x='(iw-{W})*{X}':y='(ih-{H})*{Y}'[{out}]")
        return out

    def trans_chain(self, clip: dict, src: str) -> str:
        """Chuyển cảnh VÀO clip (không cần chồng 2 clip): blur (mờ + zoom), whip (lia ngang nhòe),
        zoom (giật zoom), flash (chớp trắng), dip (từ đen)."""
        tr = clip.get("trans_in") or {}
        kind = (tr.get("kind") or "none").lower()
        if kind == "none" or kind.startswith("x_"):        # x_*: chuyển cảnh giữa 2 clip, dựng ở build()
            return src
        W, H = self.W, self.H
        D = max(0.08, min(MAX_DUR, float(tr.get("duration", 0.35))))   # trước: tối đa 1.2 s
        if kind in ("flash", "dip"):
            out = self.lab("tf")
            col = "white" if kind == "flash" else "black"
            self.lines.append(f"[{src}]fade=t=in:st=0:d={D:.3f}:color={col}[{out}]")
            return out
        e = f"pow(max(0,1-t/{D:.3f}),2)"                 # 1 -> 0, chậm dần
        amt = {"blur": 0.12, "whip": 0.18, "zoom": 0.28}.get(kind, 0.15)
        x = "(iw-ow)/2"
        if kind == "whip":
            x = f"(iw-ow)/2+(iw-ow)/2*{e}*{-1 if tr.get('dir') == 'left' else 1}"
        sc, z = self.lab("tz"), self.lab("tz")
        self.lines.append(f"[{src}]scale=w='trunc({W}*(1+{amt}*{e})/2)*2+2':h=-2:eval=frame:flags=bicubic[{sc}]")
        self.lines.append(f"[{sc}]crop={W}:{H}:x='{x}':y='(ih-oh)/2'[{z}]")
        if kind == "zoom":
            return z
        a1, a2, bl, out = self.lab("ta"), self.lab("ta"), self.lab("tb"), self.lab("tv")
        sig = 46 * min(W, H) / 1080
        self.lines.append(f"[{z}]split=2[{a1}][{a2}]")
        self.lines.append(f"[{a2}]gblur=sigma={sig:.1f}:sigmaV={sig if kind == 'blur' else 0.6:.1f}[{bl}]")
        self.lines.append(f"[{a1}][{bl}]blend=all_expr='A*min(1,T/{D:.3f})+B*(1-min(1,T/{D:.3f}))'"
                          f":enable='lt(t,{D + 0.05:.3f})'[{out}]")
        return out

    def _lut(self, src: str, name: str, strength: float) -> str:
        """Thêm lut3d nếu LUT còn dùng được; LUT nhập ngoài bị thiếu -> bỏ qua (vẫn dựng / xuất được) và ghi nhận."""
        from . import luts as LU
        if strength <= 0.001 or not (name in LU.LUTS or name.startswith("imported_")):
            return src
        try:
            cube = LU.cube_path(name, strength)
        except KeyError:
            self.missing_luts.add(name)
            return src
        self.lut_files[cube.name] = cube
        out = self.lab('lut')
        self.lines.append(f"[{src}]lut3d=file=luts/{cube.name}:interp=tetrahedral[{out}]")
        return out

    def color_chain(self, clip: dict, src: str, keep_alpha: bool = False) -> str:
        values = clip.get('color_adjust') or {}
        inp = clip.get('input_lut') or {}
        if inp.get('name'):                             # LUT đầu vào (như Input LUT của Premiere: Log -> Rec.709), trước mọi chỉnh
            src = self._lut(src, inp['name'], 1.0)
        tone = tone_filter(values)
        if tone:
            out = self.lab('tone')
            self.lines.append(f"[{src}]{tone}[{out}]")
            src = out
        if any(key in values for key in ('brightness', 'contrast', 'saturation')):
            out = self.lab('eq')
            self.lines.append(f"[{src}]eq=brightness={float(values.get('brightness', 0))}:contrast={float(values.get('contrast', 1))}:saturation={float(values.get('saturation', 1))}[{out}]")
            src = out
        lut = clip.get('lut') or {}
        if lut.get('name'):                             # bộ lọc màu LUT 3D (luts.py), độ mạnh trộn sẵn trong file
            src = self._lut(src, lut['name'], max(0.0, min(1.0, float(lut.get('strength', 1.0)))))
        vignette = vignette_filter(values)
        if vignette:
            out = self.lab('vig')
            if keep_alpha:
                picture, mask, graded = self.lab('vrgb'), self.lab('vam'), self.lab('vd')
                self.lines.append(f"[{src}]format=rgba,split=2[{picture}][{mask}]")
                alpha = self.lab('vga')
                self.lines.append(f"[{mask}]alphaextract[{alpha}]")
                self.lines.append(f"[{picture}]{vignette}[{graded}]")
                self.lines.append(f"[{graded}][{alpha}]alphamerge[{out}]")
            else:
                self.lines.append(f"[{src}]{vignette}[{out}]")
            src = out
        return src

    # ----------------------------------------------------------- video
    def tracking_chain(self, clip: dict, src: str, media: dict, keep_alpha: bool) -> str:
        from .motion_tracking import attachment_ass

        targets = [target for target in clip["motion_tracking"] if target.get("attachment")]
        if not targets:
            return src
        if keep_alpha:
            picture, alpha_input, alpha = (self.lab("track") for _ in range(3))
            self.lines.append(f"[{src}]split[{picture}][{alpha_input}];[{alpha_input}]alphaextract[{alpha}]")
            src = picture
        width, height = media["width"], media["height"]
        for target in targets:
            attachment = target["attachment"]
            dst = self.lab("tracked")
            name = f"{dst}.ass"
            self.tracking_ass[name] = attachment_ass(target, clip, self.fps, width, height)
            subtitle = f"ass={name}:fontsdir=fonts"
            kind = attachment["kind"]
            if kind == "text":
                self.lines.append(f"[{src}]{subtitle}[{dst}]")
            else:
                base, effect, mask, filtered, weights = (self.lab("track") for _ in range(5))
                strength = attachment["strength"]
                if kind == "gaussian":
                    chain = f"gblur=sigma={max(2, min(width, height) * strength / 2200):.2f}:steps=2"
                else:
                    block = max(2, round(min(width, height) * strength / 2200))
                    chain = (rf"scale=max(1\,trunc(iw/{block})):max(1\,trunc(ih/{block})):flags=area,"
                             f"scale={width}:{height}:flags=neighbor")
                self.lines.extend([
                    f"[{src}]format=gbrp,split=3[{base}][{effect}][{mask}]",
                    f"[{effect}]{chain}[{filtered}]",
                    f"[{mask}]format=yuv444p,lutyuv=y=16:u=128:v=128,{subtitle},"
                    f"scale=in_range=limited:out_range=full,format=gbrp[{weights}]",
                    f"[{base}][{filtered}][{weights}]maskedmerge[{dst}]",
                ])
            src = dst
        if keep_alpha:
            dst = self.lab("tracked")
            self.lines.append(f"[{src}][{alpha}]alphamerge[{dst}]")
            src = dst
        return src

    def video_segment(self, clip: dict, full_frame: bool = True, overlay: bool = False) -> str:
        idx = self.add_input(clip)
        sp = float(clip.get("speed", 1.0))
        m = self.p["media"][clip["media"]]
        a, out = self.lab("r"), self.lab("v")
        # lớp phủ (V2+) có kênh trong suốt: giữ alpha để lớp dưới hiện qua phần trong suốt
        blend = (clip.get("blend") or "") if overlay else ""
        keep_alpha = overlay and (blend in ("screen", "green") or has_alpha(self.media_path(clip["media"])))
        pre = "format=rgba," if keep_alpha else ""
        # _phase: clip bị cắt đầu (xem trước từng đoạn) -> thời gian trong clip bắt đầu từ _phase để Ken Burns,
        # chuyển cảnh, hoạt ảnh PIP đúng pha như khi xuất cả video; cuối chuỗi đưa PTS về 0
        phase = float(clip.get("_phase") or 0.0)
        ph = f"+{phase:.5f}/TB" if phase > 1e-6 else ""
        # giữ mốc thời gian nguồn tính từ điểm vào (-ss), lưới khung bắt đầu đúng tại clip -> lấy đúng khung nguồn
        # như nhau dù dựng cả timeline hay một đoạn (không lệch 1 khung ở chỗ cắt cảnh)
        is_img = m["kind"] == "image"
        if is_img:
            self.lines.append(f"[{idx}:v:0]{pre}setpts=PTS-STARTPTS[{a}]")
        else:
            self.lines.append(f"[{idx}:v:0]{pre}setpts=PTS/{sp:.5f}{ph},fps={self.fps}:start_time={phase:.5f}[{a}]")
        reset = ",setpts=PTS-STARTPTS" if ph else ""
        if blend in ("screen", "green"):
            a = self.blend_chain(clip, a, blend)
        a = self.color_chain(clip, a, keep_alpha)
        if not is_img and clip.get("motion_tracking"):
            a = self.tracking_chain(clip, a, m, keep_alpha)

        def still(src: str) -> str:
            """1 khung ảnh (đã thu cỡ) -> chuỗi khung đủ thời lượng clip, mốc thời gian như clip video."""
            o = self.lab("im")
            d = P.clip_duration(clip)
            self.lines.append(f"[{src}]loop=loop=-1:size=1:start=0,settb=1/{self.fps * 1000},setpts=N*1000{ph},"
                              f"trim=end={phase + d:.5f}[{o}]")
            return o
        if full_frame:
            fitted = self.lab("t")
            self.fit_chain(clip, a, fitted, transparent=keep_alpha)
            if is_img:
                fitted = still(fitted)
            moved = self.trans_chain(clip, self.motion_chain(clip, fitted))
            self.lines.append(f"[{moved}]format={'yuva420p' if keep_alpha else 'yuv420p'},setsar=1{reset}[{out}]")
        else:
            pip = clip.get("pip") or {}
            pw = _even(self.W * float(pip.get("scale", 0.4)))
            d = max(float(clip.get("_full_d") or P.clip_duration(clip)), 0.1)
            if is_img:                                  # thu ảnh về cỡ PIP một lần rồi mới lặp khung
                small = self.lab("ps")
                self.lines.append(f"[{a}]scale={pw}:-2[{small}]")
                a = still(small)
            anim = clip.get("anim") or "none"
            if anim in ("pop", "wiggle", "bounce"):        # nảy: 30% -> 115% -> 100%
                f = "if(lt(t,0.18),0.3+0.85*t/0.18,if(lt(t,0.3),1.15-0.15*(t-0.18)/0.12,1))"
                sc = f"scale=w='trunc({pw}*{f}/2)*2':h=-2:eval=frame"
            elif anim == "zoom":     # phóng chậm 100% -> 108%
                sc = f"scale=w='trunc({pw}*(1+0.08*t/{d:.3f})/2)*2':h=-2:eval=frame"
            else:
                sc = f"scale={pw}:-2"
            chain = [sc, "format=yuva420p"]
            if anim == "wiggle":     # lắc qua lại: xoay trên ảnh cỡ cố định, rồi mới nảy
                f = "if(lt(t,0.18),0.3+0.85*t/0.18,if(lt(t,0.3),1.15-0.15*(t-0.18)/0.12,1))"
                chain = [f"scale={pw}:-2", "format=yuva420p",
                         "rotate=a='0.16*sin(2*PI*1.7*t)':c=none:ow='hypot(iw,ih)':oh='hypot(iw,ih)'",
                         f"scale=w='trunc(iw*{f}/2)*2':h=-2:eval=frame"]
            if anim in ("fade", "slide", "zoom", "float"):
                chain.append("fade=t=in:st=0:d=0.25:alpha=1")
            if anim != "none" and d > 0.6:
                chain.append(f"fade=t=out:st={d - 0.22:.3f}:d=0.22:alpha=1")
            self.lines.append(f"[{a}]{','.join(chain)},setsar=1{reset}[{out}]")
        clip["_idx"] = idx
        return out

    def blend_chain(self, clip: dict, src: str, blend: str) -> str:
        """Lớp phủ không có alpha: nền ĐEN -> độ sáng thành độ trong (giống chế độ Screen), nền XANH -> khử màu key."""
        out = self.lab("bl")
        if blend == "green":
            key = str(clip.get("key") or "#00ff00").lstrip("#")
            self.lines.append(f"[{src}]colorkey=0x{key}:0.30:0.12[{out}]")
            return out
        c, l, m = self.lab("blc"), self.lab("bll"), self.lab("blm")
        self.lines.append(f"[{src}]split[{c}][{l}]")
        self.lines.append(f"[{l}]format=gray,lut=y='min(255,val*1.6)'[{m}]")
        self.lines.append(f"[{c}][{m}]alphamerge[{out}]")
        return out

    def xfade(self, prev: str, n_prev: int, cur: str, n: int, name: str, k: int) -> tuple[str, int]:
        """xfade giữa đoạn trước (n_prev khung) và đoạn này (n khung): giữ khung cuối đoạn trước thêm k khung,
        chuyển cảnh trong k khung đầu của đoạn này. Kết quả đúng n_prev + n khung."""
        fps = self.fps
        a, b, o = self.lab("xa"), self.lab("xb"), self.lab("xo")
        self.lines.append(f"[{prev}]tpad=stop_mode=clone:stop={k},fps={fps},format=yuv420p,setpts=PTS-STARTPTS[{a}]")
        self.lines.append(f"[{cur}]fps={fps},format=yuv420p,setpts=PTS-STARTPTS[{b}]")
        self.lines.append(f"[{a}][{b}]xfade=transition={name}:duration={k / fps:.5f}:offset={n_prev / fps:.5f},"
                          f"trim=end_frame={n_prev + n},setpts=PTS-STARTPTS[{o}]")
        return o, n_prev + n

    def luma_image(self, tr: dict) -> str | None:
        """Ảnh luma của chuyển cảnh: bản chép trong dự án (đi theo dự án) rồi mới tới thư viện riêng."""
        p = tr.get("path")
        if p and Path(p).is_file():
            return str(p)
        try:
            from . import user_lib as UL
            it = UL.get("luma", UL.luma_id(tr.get("kind")))
            f = UL.path_of("luma", it)
            return str(f) if f.is_file() else None
        except (KeyError, OSError, ValueError):
            return None

    def luma_mask(self, img: str, k: int, soft: float, invert: bool) -> str | None:
        """Mặt nạ luma k khung (đen -> trắng theo ảnh) dựng SẴN ra file bằng 1 lệnh ffmpeg riêng, đệm theo nội dung.
        Không lặp ảnh / geq trong đồ thị chính: FFmpeg 6 trên Windows bị kẹt với loop + split + concat (07/12/2026)."""
        import hashlib
        from .util import home_dir
        st = Path(img).stat()
        key = hashlib.md5(f"{img}|{st.st_mtime_ns}|{st.st_size}|{self.W}x{self.H}|{k}|{self.fps}|{soft:.3f}|{invert}|v1"
                          .encode()).hexdigest()[:16]
        out = home_dir() / "cache" / "luma" / f"mask_{key}.mov"
        if out.is_file() and out.stat().st_size > 0:
            return str(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        val = "p(X,Y)/255" if invert else "1-p(X,Y)/255"
        tmp = out.with_name(out.stem + ".tmp.mov")
        r = run([find_binary("ffmpeg"), "-v", "error", "-y", "-loop", "1", "-framerate", str(self.fps), "-i", img,
                 "-vf", f"scale={self.W}:{self.H},format=gray,"
                        f"geq=lum='clip(255*((N+1)/{k}*(1+{soft:.3f})-({val}))/{soft:.3f},0,255)'",
                 "-frames:v", str(k), "-c:v", "png", "-pix_fmt", "gray", str(tmp)], check=False)
        if r.returncode != 0 or not tmp.is_file():
            return None
        tmp.replace(out)
        return str(out)

    def luma_xfade(self, prev: str, n_prev: int, cur: str, n: int, tr: dict, k: int) -> tuple[str, int]:
        """Luma wipe (kiểu Gradient Wipe của Premiere): clip sau hiện dần theo ảnh trắng đen — vùng SÁNG hiện trước.
        Cùng hợp đồng với xfade(): giữ khung cuối đoạn trước thêm k khung, kết quả đúng n_prev + n khung.
        Đồ thị một chiều (không split / concat): clip sau mang alpha từ mặt nạ dựng sẵn, phủ lên clip trước."""
        img = self.luma_image(tr)
        soft = max(0.02, min(1.0, float(tr.get("softness", 0.15))))
        mask = self.luma_mask(img, k, soft, bool(tr.get("invert"))) if img else None
        if not mask:                                      # mất ảnh luma / lỗi tạo mặt nạ: hòa tan thường
            return self.xfade(prev, n_prev, cur, n, "fade", k)
        fps = self.fps
        self.inputs.append(["-i", mask])
        mi = len(self.inputs) - 1
        a, b, m, bm, o = self.lab("la"), self.lab("lb"), self.lab("lm"), self.lab("lbm"), self.lab("lo")
        self.lines.append(f"[{prev}]tpad=stop_mode=clone:stop={n},fps={fps},format=yuv420p,setpts=PTS-STARTPTS[{a}]")
        self.lines.append(f"[{cur}]fps={fps},format=yuva420p,setpts=PTS-STARTPTS[{b}]")
        self.lines.append(f"[{mi}:v:0]format=gray,fps={fps},setpts=PTS-STARTPTS,"
                          f"tpad=stop_mode=add:stop={max(0, n - k)}:color=white,trim=end_frame={n}[{m}]")
        self.lines.append(f"[{b}][{m}]alphamerge,setpts=PTS+{n_prev}/({fps}*TB)[{bm}]")
        self.lines.append(f"[{a}][{bm}]overlay=format=auto:eof_action=pass,format=yuv420p,"
                          f"trim=end_frame={n_prev + n},setpts=PTS-STARTPTS[{o}]")
        return o, n_prev + n

    def build(self) -> tuple[str, str]:
        W, H, fps, D = self.W, self.H, self.fps, self.duration
        vtracks = [t for t in self.p["tracks"] if t["kind"] == "video"]
        base = vtracks[0] if vtracks else None
        parts: list[str] = []
        t = 0.0
        clips = sorted(base["clips"], key=lambda c: c["start"]) if base else []

        def gap(d: float) -> str:
            g = self.lab("g")
            self.lines.append(f"color=c=black:s={W}x{H}:r={fps}:d={d:.4f},format=yuv420p,setsar=1[{g}]")
            return g

        audio_srcs: list[tuple[dict, str, int]] = []   # (clip, track_kind, input_idx)
        def tgap(d: float) -> str:        # đoạn trong suốt cho lớp người
            g = self.lab("tg")
            self.lines.append(f"color=c=black@0.0:s={W}x{H}:r={fps}:d={d:.4f},format=yuva420p,setsar=1[{g}]")
            return g

        any_matte = any(self.uses_matte(c) for c in clips)
        need_person = self.behind and any_matte
        # Mỗi đoạn của track nền có ĐÚNG số khung tới mép tiếp theo trên lưới khung hình (round(giây*fps)):
        # mép clip trên video luôn nằm đúng chỗ của nó trên timeline, không cộng dồn sai số làm lệch hình với tiếng.
        f_cur = 0

        def frames_to(sec: float) -> int:
            return int(round(sec * fps))

        def exact(lab: str, n: int) -> str:
            out = self.lab("q")
            self.lines.append(f"[{lab}]tpad=stop_mode=clone:stop={n},trim=end_frame={n},setpts=PTS-STARTPTS[{out}]")
            return out
        part_n: list[int] = []                         # số khung của từng đoạn trong parts
        part_clip: list[bool] = []                     # đoạn là clip (không phải khoảng trống)
        for c in clips:
            n_gap = frames_to(float(c["start"])) - f_cur
            if float(c["start"]) - t > 0.004 and n_gap > 0:
                parts.append(exact(gap(n_gap / fps), n_gap))
                part_n.append(n_gap)
                part_clip.append(False)
                if need_person:
                    self.person_parts.append(exact(tgap(n_gap / fps), n_gap))
                f_cur += n_gap
            n = max(1, frames_to(P.clip_end(c)) - f_cur)
            if self.uses_matte(c):
                v, pl = self.matte_segment(c)
                seg = exact(v, n)
                if need_person:
                    self.person_parts.append(exact(pl, n))
            else:
                seg = exact(self.video_segment(c), n)
                if need_person:
                    self.person_parts.append(exact(tgap(n / fps), n))
            tr = c.get("trans_in") or {}
            if is_xfade(tr.get("kind")):
                k = int(round(max(0.1, min(MAX_DUR, float(tr.get("duration", DEFAULT_XFADE)))) * fps))
                if parts and part_clip[-1] and k < part_n[-1] and k < n:
                    # chuyển cảnh giữa clip trước và clip này (giữ khung cuối clip trước -> timeline không co lại)
                    if is_luma(tr["kind"]):
                        seg = self.luma_xfade(parts.pop(), part_n.pop(), seg, n, tr, k)
                    else:
                        seg = self.xfade(parts.pop(), part_n.pop(), seg, n, XFADE[tr["kind"]][0], k)
                    part_clip.pop()
                    parts.append(seg[0])
                    part_n.append(seg[1])
                    part_clip.append(True)
                    f_cur += n
                    audio_srcs.append((c, "video", c["_idx"]))
                    t = P.clip_end(c)
                    continue
                sliced = c.get("_anim_s") is not None and float(c["start"]) < 1e-4   # đoạn xem trước cắt ngang
                if not float(c.get("_phase") or 0) and not sliced:  # clip đầu / sau khoảng trống: hiện dần từ đen
                    o = self.lab("xf")
                    col = "white" if tr["kind"] == "x_fadewhite" else "black"
                    self.lines.append(f"[{seg}]fade=t=in:st=0:d={min(k, n) / fps:.4f}:color={col}[{o}]")
                    seg = o
            parts.append(seg)
            part_n.append(n)
            part_clip.append(True)
            f_cur += n
            audio_srcs.append((c, "video", c["_idx"]))
            t = P.clip_end(c)
        n_end = frames_to(max(D, t)) - f_cur
        if (D - t > 0.004 and n_end > 0) or not parts:
            n_end = max(n_end, 1)
            parts.append(exact(gap(n_end / fps), n_end))
            if need_person:
                self.person_parts.append(exact(tgap(n_end / fps), n_end))
        cur = self.lab("base")
        if len(parts) == 1:
            self.lines.append(f"[{parts[0]}]null[{cur}]")
        else:
            self.lines.append("".join(f"[{x}]" for x in parts) + f"concat=n={len(parts)}:v=1:a=0[{cur}]")
        # chữ/đồ họa SAU người: vẽ lên nền rồi đặt lớp người lên trên
        if self.behind:
            nxt = self.lab("bh")
            self.lines.append(f"[{cur}]{self._ass_on()}ass=captions_behind.ass:fontsdir=fonts{self._ass_off()}[{nxt}]")
            cur = nxt
            if need_person:
                pt, nxt = self.lab("pt"), self.lab("bh")
                if len(self.person_parts) == 1:
                    self.lines.append(f"[{self.person_parts[0]}]null[{pt}]")
                else:
                    self.lines.append("".join(f"[{x}]" for x in self.person_parts) +
                                      f"concat=n={len(self.person_parts)}:v=1:a=0[{pt}]")
                self.lines.append(f"[{cur}][{pt}]overlay=format=auto:eof_action=pass[{nxt}]")
                cur = nxt
        # overlay (B-roll toan khung hinh hoac PIP)
        for tr in vtracks[1:]:
            for c in sorted(tr["clips"], key=lambda c: c["start"]):
                full = not c.get("pip")
                v = self.video_segment(c, full_frame=full, overlay=True)
                audio_srcs.append((c, "video", c["_idx"]))
                s, e = float(c["start"]), P.clip_end(c)
                sa = float(c.get("_anim_s", s))        # gốc thời gian hoạt ảnh (đoạn cắt: có thể âm)
                shifted = self.lab("o")
                self.lines.append(f"[{v}]setpts=PTS+{s:.4f}/TB[{shifted}]")
                nxt = self.lab("c")
                if full:
                    pos = "x=0:y=0"
                else:
                    pip = c["pip"]
                    cx, cy = float(pip.get("x", 0.78)), float(pip.get("y", 0.2))
                    pos = f"x='{cx:.4f}*W-w/2':y='{cy:.4f}*H-h/2'"
                    if c.get("anim") == "bounce":     # nhún nhảy
                        pos = f"x='{cx:.4f}*W-w/2':y='{cy:.4f}*H-h/2-abs(sin(2*PI*1.8*(t-{sa:.4f})))*H*0.03'"
                    elif c.get("anim") == "float":    # trôi lơ lửng
                        pos = f"x='{cx:.4f}*W-w/2+sin(2*PI*0.35*(t-{sa:.4f}))*W*0.01':y='{cy:.4f}*H-h/2+sin(2*PI*0.5*(t-{sa:.4f}))*H*0.012'"
                    if c.get("anim") == "slide":      # trượt từ dưới lên trong 0.3s
                        pos = f"x='{cx:.4f}*W-w/2':y='{cy:.4f}*H-h/2+max(0,1-(t-{sa:.4f})/0.3)*H*0.12'"
                self.lines.append(f"[{cur}][{shifted}]overlay={pos}:eof_action=pass:"
                                  f"enable='between(t,{s:.4f},{e:.4f})'[{nxt}]")
                cur = nxt
        # kenh am thanh tu cac clip audio
        for tr in self.p["tracks"]:
            if tr["kind"] == "audio" and self.with_audio:
                for c in tr["clips"]:
                    audio_srcs.append((c, "audio", self.add_input(c)))
        # chữ 3D Premium (track TEXT, kind text3d): ảnh vẽ từ thông số gốc ở đúng độ phân giải khung, đè lên hình
        cur = self.text3d_overlays(cur)
        # xuat hinh: scale cuoi + caption/text
        if (self.out_w, self.out_h) != (W, H):
            nxt = self.lab("z")
            if self.draft or (self.out_w * H == self.out_h * W):
                self.lines.append(f"[{cur}]scale={self.out_w}:{self.out_h}:flags=bilinear[{nxt}]")
            else:
                self.lines.append(f"[{cur}]scale={self.out_w}:{self.out_h}:force_original_aspect_ratio=decrease,"
                                  f"pad={self.out_w}:{self.out_h}:(ow-iw)/2:(oh-ih)/2:color=black[{nxt}]")
            cur = nxt
        tp = self.ass_source if self.ass_source is not None else self.p
        has_text = bool(tp["captions"]["items"]) or any(
            tr["kind"] == "text" and tr["clips"] and not tr.get("hidden") for tr in tp["tracks"])
        if has_text:
            nxt = self.lab("x")
            orig = f":original_size={W}x{H}" if (self.out_w, self.out_h) != (W, H) else ""
            self.lines.append(f"[{cur}]{self._ass_on()}ass=captions.ass{orig}:fontsdir=fonts{self._ass_off()}[{nxt}]")
            cur = nxt
        self.lines.append(f"[{cur}]format=yuv420p[vout]")
        if self.with_audio:
            self.build_audio(audio_srcs)
        return "vout", "aout"

    def text3d_overlays(self, cur: str) -> str:
        from . import text3d_clip as TC
        tp = self.ass_source if self.ass_source is not None else self.p
        off = self.ass_offset
        fps = self.fps
        for tr in tp["tracks"]:
            if tr["kind"] != "text" or tr.get("hidden"):
                continue
            for c in sorted(tr["clips"], key=lambda c: float(c["start"])):
                if not TC.is_t3d(c):
                    continue
                s0, e0 = float(c["start"]) - off, P.clip_end(c) - off
                if e0 <= 0 or s0 >= self.duration:
                    continue
                from . import text3d_anim as TA
                d = P.clip_duration(c)
                if TA.is_animated(c):                       # keyframe / hiệu ứng: chuỗi ảnh vẽ từng khung (cache)
                    pat, x0, y0, _n = TA.export_sequence(c, self.W, self.H, fps)
                    self.inputs.append(["-framerate", str(fps), "-start_number", "0", "-i", pat])
                else:
                    png, x0, y0 = TC.export_png(c, self.W, self.H)
                    self.inputs.append(["-loop", "1", "-framerate", str(fps), "-t", f"{d + 1.0 / fps:.4f}", "-i", str(png)])
                idx = len(self.inputs) - 1
                chain = ["format=rgba"]
                anim = c.get("anim") or "none"
                f = None
                if anim == "pop":
                    f = "if(lt(t,0.18),0.3+0.85*t/0.18,if(lt(t,0.3),1.15-0.15*(t-0.18)/0.12,1))"
                elif anim == "zoom_in":
                    f = "if(lt(t,0.4),0.6+0.4*t/0.4,1)"
                elif anim == "zoom_out":
                    f = "if(lt(t,0.4),1.4-0.4*t/0.4,1)"
                if f:
                    chain.append(f"scale=w='max(2,trunc(iw*{f}/2)*2)':h='max(2,trunc(ih*{f}/2)*2)':eval=frame")
                if anim != "none":
                    chain.append("fade=t=in:st=0:d=0.25:alpha=1")
                    if d > 0.6:
                        chain.append(f"fade=t=out:st={d - 0.22:.3f}:d=0.22:alpha=1")
                if s0 < 0:
                    chain.append(f"trim=start={-s0:.4f}")
                chain.append(f"setpts=PTS-STARTPTS+{max(s0, 0.0):.4f}/TB")
                src, nxt = self.lab("t3"), self.lab("c")
                self.lines.append(f"[{idx}:v:0]{','.join(chain)}[{src}]")
                if TA.is_animated(c):
                    cx, cy = None, None                     # chuỗi ảnh đã đúng vị trí từng khung: đặt theo góc
                else:
                    tf = TC.tf_of(c)
                    cx, cy = float(tf["x"]) * self.W, float(tf["y"]) * self.H
                if f and cx is None:                        # nảy / phóng trên chuỗi ảnh: quanh tâm hộp chuỗi
                    from PIL import Image as _Im
                    with _Im.open(pat % 0) as _im0:
                        cx, cy = x0 + _im0.width / 2.0, y0 + _im0.height / 2.0
                pos = f"x='{cx:.2f}-w/2':y='{cy:.2f}-h/2'" if f else f"x={x0}:y={y0}"
                self.lines.append(f"[{cur}][{src}]overlay={pos}:eof_action=pass:format=auto"
                                  f"{':eval=frame' if f else ''}:enable='between(t,{max(s0, 0):.4f},{e0:.4f})'[{nxt}]")
                cur = nxt
        return cur

    def _ass_on(self) -> str:
        return f"setpts=PTS+{self.ass_offset:.5f}/TB," if self.ass_offset > 1e-6 else ""

    def _ass_off(self) -> str:
        return ",setpts=PTS-STARTPTS" if self.ass_offset > 1e-6 else ""

    # ----------------------------------------------------------- audio
    def build_audio(self, srcs: list[tuple[dict, str, int]]) -> None:
        D = self.duration
        buses: dict[str, list[str]] = {"speech": [], "music": [], "sfx": []}
        for c, tk, idx in srcs:
            m = self.p["media"][c["media"]]
            if not m.get("has_audio") or m["kind"] == "image":
                continue
            if c.get("mute") or float(c.get("volume", 1.0)) <= 0:
                continue
            dur = P.clip_duration(c)
            sp = float(c.get("speed", 1.0))
            vol = float(c.get("volume", 1.0))
            fi, fo = float(c.get("fade_in", 0.0)), float(c.get("fade_out", 0.0))
            chain = ["asetpts=PTS-STARTPTS"]
            at = _atempo(sp)
            if at:
                chain.append(at)
            if abs(vol - 1.0) > 1e-3:
                chain.append(f"volume={vol:.4f}")
            if fi > 0:
                chain.append(f"afade=t=in:st=0:d={fi:.3f}")
            if fo > 0:
                chain.append(f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={fo:.3f}")
            ms = int(round(float(c["start"]) * 1000))
            chain += ["aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo", f"adelay={ms}|{ms}"]
            lab = self.lab("a")
            self.lines.append(f"[{idx}:a:0]{','.join(chain)}[{lab}]")
            role = c.get("role") or ("music" if tk == "audio" else "main")
            bus = "speech" if role in ("main", "voice", "speech") else ("sfx" if role == "sfx" else "music")
            buses[bus].append(lab)

        def mix(labels: list[str], name: str) -> str | None:
            """Trộn luôn kèm 1 nền im lặng dài đúng D, đặt LÀM ĐẦU VÀO ĐẦU TIÊN, bắt đầu từ 0.
            Sửa lỗi mất tiếng (FFmpeg 6 trên Windows): amix lấy mốc thời gian từ đầu vào đầu tiên; khi clip có tiếng
            đầu tiên không nằm ở 0 (vd. cảnh đầu là ẢNH, hoặc khoảng trống đầu timeline) thì mọi tiếng trước mốc đó bị
            cắt mất và cả bài lệch. Nền im lặng không đổi âm lượng (normalize=0)."""
            if not labels:
                return None
            base = self.lab("z")
            self.lines.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{D:.3f},asetpts=PTS-STARTPTS,"
                              f"aformat=sample_fmts=fltp:channel_layouts=stereo[{base}]")
            out = self.lab(name)
            self.lines.append(f"[{base}]" + "".join(f"[{l}]" for l in labels) +
                              f"amix=inputs={len(labels) + 1}:normalize=0:duration=longest[{out}]")
            return out

        speech, music, sfx = mix(buses["speech"], "sp"), mix(buses["music"], "mu"), mix(buses["sfx"], "sx")
        st = self.p["settings"]
        if speech and music and st.get("duck", True):
            s1, s2, md = self.lab("d"), self.lab("d"), self.lab("m")
            self.lines.append(f"[{speech}]asplit=2[{s1}][{s2}]")
            self.lines.append(f"[{music}][{s2}]sidechaincompress=threshold=0.03:ratio=8:attack=30:release=500[{md}]")
            speech, music = s1, md
        final = [x for x in (speech, music, sfx) if x]
        if not final:
            self.lines.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{D:.3f},asetpts=PTS-STARTPTS[aout]")
            return
        m = mix(final, "fm")
        tail = f"apad=whole_dur={D:.3f},atrim=0:{D:.3f}"
        lufs = st.get("loudness")
        if lufs is not None:
            tail += f",loudnorm=I={float(lufs):.1f}:TP=-1.5:LRA=11"
        self.lines.append(f"[{m}]{tail}[aout]")


def _is_behind_clip(c: dict) -> bool:
    return bool(c.get("behind") or (c.get("mg") or {}).get("behind"))


def has_behind(proj: dict) -> bool:
    if proj["captions"]["style"].get("behind") and proj["captions"]["items"]:
        return True
    return any(_is_behind_clip(c) for t in proj["tracks"] if t["kind"] == "text" for c in t["clips"])


def layer_project(proj: dict, which: str) -> dict:
    """Bản sao dự án chỉ giữ chữ của lớp 'behind' (sau người) hoặc 'front' (trước người)."""
    q = P.deep(proj)
    cap_behind = bool(q["captions"]["style"].get("behind"))
    if (which == "behind") != cap_behind:
        q["captions"]["items"] = []
    for t in q["tracks"]:
        if t["kind"] == "text":
            t["clips"] = [c for c in t["clips"] if _is_behind_clip(c) == (which == "behind")]
    return q


def _encoder_args(enc: str, preset: dict, draft: bool) -> list[str]:
    if draft:
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p"]
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(preset["cq"]),
                "-b:v", "0", "-maxrate", preset["maxrate"], "-bufsize", preset.get("bufsize", "32M"), "-profile:v", "high",
                "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(preset["cq"] - 1), "-profile:v", "high",
            "-pix_fmt", "yuv420p"]


def render(proj: dict, out: str | Path, *, preset: str = "tiktok", draft: bool = False,
           encoder: str | None = None, progress: Callable[[float], None] | None = None,
           force_script: bool = False, segment: dict | None = None, cancel=None, hwdec: bool | None = None) -> dict:
    """segment (chỉ dùng cho xem trước): {"duration": giây, "ass_source": dự án đầy đủ, "ass_offset": giây,
    "fps": n} -> dựng 1 đoạn CHỈ HÌNH, mã hóa nhanh, không thu nhỏ thêm. Xuất video bình thường không dùng."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not any(t["clips"] for t in proj["tracks"]) and not segment:
        raise RuntimeError("Timeline dang trong, chua co clip nao de xuat.")
    if not segment and _should_chunk(proj, draft):
        res = _render_chunked(proj, out, preset=preset, draft=draft, encoder=encoder, progress=progress, cancel=cancel)
        if res is not None:
            return res
    t0 = time.time()
    enc = "libx264" if (draft or segment) else pick_encoder(encoder)
    hw = hwdec_wanted(export=not segment) if hwdec is None else bool(hwdec)
    for attempt in range(3):
        if segment:
            g = Graph(P.deep(proj), preset=preset, with_audio=False, duration=segment["duration"],
                      ass_source=segment.get("ass_source"), ass_offset=segment.get("ass_offset", 0.0), hwdec=hw)
        else:
            g = Graph(P.deep(proj), draft=draft, preset=preset, hwdec=hw)
        v, a = g.build()
        graph = ";\n".join(g.lines)
        with tempfile.TemporaryDirectory(prefix="klacut_") as tmp:
            tp = g.ass_source if g.ass_source is not None else g.p
            asses = ({"captions_behind.ass": build_ass(layer_project(tp, "behind")),
                      "captions.ass": build_ass(layer_project(tp, "front"))} if g.behind
                     else {"captions.ass": build_ass(tp)})
            asses.update(g.tracking_ass)
            for name, txt in asses.items():
                (Path(tmp) / name).write_text(txt, encoding="utf-8")
            (Path(tmp) / "fonts").mkdir(exist_ok=True)
            stage_fonts(Path(tmp), *asses.values())        # font đã cài (kể cả font cài riêng cho người dùng)
            if g.lut_files:                                  # LUT màu: chép vào luts/ (đường dẫn tương đối, không lỗi ổ C:)
                (Path(tmp) / "luts").mkdir(exist_ok=True)
                for fn, src_f in g.lut_files.items():
                    shutil.copyfile(src_f, Path(tmp) / "luts" / fn)
            cmd = [find_binary("ffmpeg"), "-hide_banner", "-y", "-nostats", "-progress", "pipe:1"]
            for inp in g.inputs:
                cmd += inp
            if force_script or len(graph) > 6000:
                (Path(tmp) / "graph.txt").write_text(graph, encoding="utf-8")
                cmd += [filter_complex_script_flag(), "graph.txt"]
            else:
                cmd += ["-filter_complex", graph]
            if segment:
                fps = int(segment.get("fps") or g.fps)
                venc = segment.get("venc") or ["-c:v", "libx264", "-preset", "ultrafast", "-crf",
                                               str(int(segment.get("crf", 26))), "-pix_fmt", "yuv420p", "-g", str(fps)]
                cmd += ["-map", f"[{v}]", "-r", str(fps), *venc, "-an", "-t", f"{g.duration:.3f}", str(out)]
            else:
                fps = g.fps if not draft else min(g.fps, 24)
                cmd += ["-map", f"[{v}]", "-map", f"[{a}]", "-r", str(fps)]
                cmd += _encoder_args(enc, g.preset, draft)
                cmd += ["-c:a", "aac", "-b:a", g.preset["abr"] if not draft else "96k", "-ar", "48000",
                        "-t", f"{g.duration:.3f}", "-movflags", "+faststart", str(out)]
            proc = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=proc_flags(), text=True, encoding="utf-8", errors="replace")
            err_lines: list[str] = []
            import threading
            th = threading.Thread(target=lambda: err_lines.extend(proc.stderr.readlines()), daemon=True)
            th.start()
            for line in proc.stdout:
                if cancel is not None and cancel.is_set():   # việc xem trước đã cũ -> dừng FFmpeg ngay
                    proc.kill()
                    proc.wait()
                    th.join(timeout=2)
                    proc.stdout.close()
                    proc.stderr.close()
                    raise InterruptedError("Đã hủy")
                m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
                if m and progress:
                    progress(min(0.999, int(m.group(1)) / 1e6 / g.duration))
            proc.wait()
            th.join(timeout=2)
            proc.stdout.close()
            proc.stderr.close()
        if proc.returncode == 0:
            if progress:
                progress(1.0)
            res = {"out": str(out), "encoder": enc, "duration": round(g.duration, 2),
                   "size_mb": round(out.stat().st_size / 1e6, 2), "seconds": round(time.time() - t0, 1),
                   "resolution": f"{g.out_w}x{g.out_h}", "hwdec": len(g.hw_paths)}
            if g.missing_luts:
                res["warnings"] = [_missing_lut_msg(g.missing_luts)]
            return res
        tail = "".join(err_lines)[-1800:]
        if g.hw_paths:
            _HW_BAD.update(g.hw_paths)   # giải mã GPU lỗi -> làm lại bằng CPU (giữ bộ mã hóa), ghi lại lý do
            log.warning("Giải mã GPU lỗi, chuyển sang CPU cho %d file: %s", len(g.hw_paths), tail[-400:])
            hw = False
            continue
        if enc == "h264_nvenc" and attempt < 2:
            enc = "libx264"       # NVENC loi (driver cu, het VRAM...) -> thu lai bang CPU
            continue
        raise RuntimeError(f"FFmpeg xuat that bai:\n{tail}")
    raise RuntimeError("Xuat that bai")


CHUNK_INPUTS = 24          # Mốc 6: nhiều clip hình -> xuất theo đoạn. Đo thật: vlog 3 phút 60 cảnh HEVC 3K dựng một lượt
CHUNK_S = 20.0             # làm FFmpeg ăn hết 64 GB RAM ("Cannot allocate memory"); 4K 9 cảnh ~30 GB RAM.


CHUNK_PX = 3.5e6           # khung >= ~2K: mỗi khung đệm rất lớn -> chia đoạn ngắn hơn ngay cả khi ít clip


def _should_chunk(proj: dict, draft: bool) -> bool:
    n = visual_inputs(proj)
    px = int(proj["settings"]["width"]) * int(proj["settings"]["height"]) * (0.25 if draft else 1.0)
    return n > CHUNK_INPUTS or (px >= CHUNK_PX and n > 3) or (n > 8 and px >= 1.9e6)


def chunk_seconds(proj: dict, draft: bool) -> float:
    px = int(proj["settings"]["width"]) * int(proj["settings"]["height"]) * (0.25 if draft else 1.0)
    return CHUNK_S if px < CHUNK_PX else 8.0


def visual_inputs(proj: dict) -> int:
    return sum(1 for t in proj["tracks"] if t["kind"] == "video" and not t.get("hidden") for c in t["clips"]
               if c.get("media") and c.get("kind") not in ("text", "mg"))


def _render_chunked(proj: dict, out: Path, *, preset, draft: bool, encoder, progress, cancel) -> dict | None:
    """Xuất theo ĐOẠN (cùng cách dựng xem trước theo đoạn — đúng pha hiệu ứng / chuyển cảnh / chữ), tiếng dựng MỘT
    lần cho cả timeline (đúng bộ trộn, né nhạc, chuẩn hóa), ghép bằng concat -c copy. Trả None = dùng cách cũ."""
    from . import preview as PV
    t0 = time.time()
    g0 = Graph(P.deep(proj), draft=draft, preset=preset)
    if not draft and (g0.out_w, g0.out_h) != (g0.W, g0.H):
        return None                                    # preset cũ ép khung khác dự án: giữ đường xuất cũ
    base = PV.scaled(proj, 0.5) if draft else P.deep(proj)
    if draft:
        base["settings"]["width"], base["settings"]["height"] = g0.out_w, g0.out_h
    fps = g0.fps if not draft else min(g0.fps, 24)
    D = g0.duration
    n_frames = max(1, int(round(D * fps)))
    per = max(1, int(round(min(CHUNK_S, chunk_seconds(proj, draft)) * fps)))
    starts = list(range(0, n_frames, per))
    enc = "libx264" if draft else pick_encoder(encoder)
    hw_exp = hwdec_wanted(export=True)
    for attempt in range(2):
        venc = _encoder_args(enc, g0.preset, draft) + ["-g", str(fps * 2)]
        try:
            with tempfile.TemporaryDirectory(prefix="klacut_chunk_", dir=str(out.parent)) as tmp:
                parts = []
                for k, f0 in enumerate(starts):
                    nf = min(per, n_frames - f0)
                    a, w = f0 / fps, nf / fps
                    part = Path(tmp) / f"p{k:04d}.mp4"
                    sub = None if progress is None else (lambda x, k=k: progress(min(0.97, (k + x) / len(starts) * 0.95)))
                    render(PV.slice_project(base, a, w), part, cancel=cancel, progress=sub, hwdec=hw_exp,
                           segment={"duration": w, "ass_source": base, "ass_offset": a, "fps": fps, "venc": venc})
                    parts.append(part)
                aud = Path(tmp) / "tieng.m4a"
                render_audio(proj, aud, preset=preset, duration=D, cancel=cancel,
                             abr=g0.preset["abr"] if not draft else "96k")
                lst = Path(tmp) / "ds.txt"
                lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
                cmd = [find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                       "-i", "ds.txt", "-i", "tieng.m4a", "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                       "-t", f"{D:.3f}", "-movflags", "+faststart", str(out)]
                r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   creationflags=proc_flags())
                if r.returncode:
                    raise RuntimeError(f"Ghép các đoạn xuất thất bại:\n{r.stderr[-1500:]}")
        except InterruptedError:
            raise
        except RuntimeError:
            if enc == "h264_nvenc" and attempt == 0:
                enc = "libx264"                        # NVENC lỗi giữa chừng -> làm lại TOÀN BỘ bằng x264 (đồng nhất)
                continue
            raise
        if progress:
            progress(1.0)
        res = {"out": str(out), "encoder": enc, "duration": round(D, 2), "size_mb": round(out.stat().st_size / 1e6, 2),
               "seconds": round(time.time() - t0, 1), "resolution": f"{g0.out_w}x{g0.out_h}", "chunks": len(starts)}
        missing = missing_luts(proj)
        if missing:
            res["warnings"] = [_missing_lut_msg(missing)]
        return res
    return None


def missing_luts(proj: dict) -> set[str]:
    """LUT nhập ngoài mà clip đang dùng nhưng máy này không có (không có trong ~/.klacut/luts lẫn <dự án>/luts)."""
    from . import luts as LU
    out = set()
    for t in proj.get("tracks", []):
        for c in t.get("clips", []):
            for k in ("lut", "input_lut"):
                name = (c.get(k) or {}).get("name")
                if name and name.startswith("imported_") and not LU.is_available(name):
                    out.add(name)
    return out


def _missing_lut_msg(names) -> str:
    return (f"Bỏ qua {len(names)} LUT nhập ngoài không còn trên máy này (clip vẫn dựng, chỉ thiếu màu LUT). "
            "Mở Chỉnh màu > Nhập LUT… chọn lại file .cube / .3dl gốc để dùng lại.")


def render_audio(proj: dict, out: str | Path, *, preset: str = "tiktok", duration: float | None = None,
                 cancel=None, abr: str = "160k") -> dict:
    """Chỉ dựng TIẾNG của cả timeline (đúng bộ trộn khi xuất: mute/solo/âm lượng/fade/né nhạc/loudness).
    Dùng cho xem trước: hình dựng theo đoạn, tiếng dựng một lần cho cả timeline nên không bị lệch hay nấc."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    g = Graph(P.deep(proj), preset=preset, duration=duration)
    srcs: list[tuple[dict, str, int]] = []
    for tr in g.p["tracks"]:
        if tr["kind"] in ("video", "audio"):
            for c in tr["clips"]:
                if c.get("kind") in ("text", "mg") or not c.get("media"):
                    continue
                m = g.p["media"].get(c["media"], {})
                if m.get("kind") == "image" or not m.get("has_audio"):
                    continue
                srcs.append((c, tr["kind"], g.add_input(c)))
    g.build_audio(srcs)
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    for inp in g.inputs:
        cmd += inp
    graph = ";\n".join(g.lines)
    with tempfile.TemporaryDirectory(prefix="klacut_a_") as tmp:
        (Path(tmp) / "graph.txt").write_text(graph, encoding="utf-8")
        cmd += [filter_complex_script_flag(), "graph.txt", "-map", "[aout]", "-c:a", "aac", "-b:a", abr, "-ar", "48000",
                "-t", f"{g.duration:.3f}", str(out)]
        proc = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", creationflags=proc_flags())
        while True:
            try:
                _, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    raise InterruptedError("Đã hủy")
    if proc.returncode != 0:
        raise RuntimeError(f"Dựng tiếng xem trước thất bại:\n{err[-1500:]}")
    return {"out": str(out), "duration": round(g.duration, 3)}
