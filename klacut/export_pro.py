"""Mốc 6 – XUẤT CHUYÊN NGHIỆP: đa tỷ lệ / độ phân giải / FPS, preset nền tảng, xuất hàng loạt, kiểm tra file sau xuất.

Dùng LẠI bộ dựng hiện có (render.render — NVENC, tự lùi x264). Không có Export Engine thứ hai.
Mỗi cấu hình xuất -> một DỰ ÁN DẪN XUẤT trong bộ nhớ (đổi khung W×H, FPS, reframe từng clip) -> render() -> file
tạm *.dang_xuat.mp4 -> KIỂM TRA FILE (verify) -> đổi tên nguyên tử thành file đích. Không ghi đè nếu chưa xác nhận.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import project as P
from . import reframe as RF
from .util import find_binary, home_dir

try:
    from .util import CREATE_NO_WINDOW
except Exception:                          # pragma: no cover
    CREATE_NO_WINDOW = 0

ASPECTS = ("9:16", "16:9", "1:1", "4:5")
RESOLUTIONS = {"720p": 720, "1080p": 1080, "2k": 1440, "4k": 2160}
RES_LABEL = {"720p": "720p (HD)", "1080p": "1080p (Full HD)", "2k": "2K (1440p)", "4k": "4K (2160p)"}
FPS_CHOICES = (24, 25, 30, 60)
QUALITY = {"cao": -2, "chuan": 0, "nhe": 3}
QUALITY_LABEL = {"cao": "Cao", "chuan": "Chuẩn", "nhe": "Nhẹ (file nhỏ)"}
# trần bitrate (Mbps) cho fps chuẩn — dựa theo khuyến nghị upload của YouTube (support.google.com/youtube/answer/1722171:
# 1080p 8 / 1440p 16 / 2160p 35–45 Mbps, fps cao ×1,5); KLACUT để trần cao hơn ~1,5–2× vì là bản master tải lên.
MAXRATE = {720: 8, 1080: 16, 1440: 30, 2160: 60}
ABR = {720: "160k", 1080: "192k", 1440: "256k", 2160: "320k"}

PLATFORMS = {
    "project": {"label": "Như dự án (khung hiện tại)", "aspect": None, "res": None, "fps": None,
                "source": "Giữ đúng khung và FPS của dự án — như cách xuất trước Mốc 6."},
    "tiktok": {"label": "TikTok", "aspect": "9:16", "res": "1080p", "fps": 30,
               "source": "TikTok: 9:16 khuyến nghị, tối thiểu 540×960 (trang thông số In-Feed của TikTok); 1080×1920 là "
                         "mức phổ biến (ManyPixels). Không gắn giới hạn dung lượng/thời lượng (thay đổi theo loại quảng cáo)."},
    "reels": {"label": "Facebook / Instagram Reels", "aspect": "9:16", "res": "1080p", "fps": 30,
              "source": "Meta Reels: 9:16 (Hootsuite tổng hợp thông số Meta; quảng cáo khuyến nghị 1440×2560 → chọn 2K nếu cần)."},
    "fb_feed": {"label": "Facebook Feed", "aspect": "4:5", "res": "1080p", "fps": 30,
                "source": "Meta Feed: 4:5 cho di động hoặc 1:1 (Hootsuite tổng hợp; quảng cáo khuyến nghị 1440×1800)."},
    "youtube": {"label": "YouTube", "aspect": "16:9", "res": "1080p", "fps": 30,
                "source": "YouTube: MP4 H.264 High, AAC 48 kHz, fps theo nguồn; bitrate 1080p 8 Mbps / 1440p 16 / 2160p "
                          "35–45 (support.google.com/youtube/answer/1722171)."},
    "shorts": {"label": "YouTube Shorts", "aspect": "9:16", "res": "1080p", "fps": 30,
               "source": "YouTube Shorts: video dọc 9:16; mã hóa theo khuyến nghị upload YouTube."},
    "custom": {"label": "Tùy chỉnh", "aspect": None, "res": "1080p", "fps": None, "source": "Người dùng tự đặt."},
}
VERIFIED_ON = "2026-11-15"


class ExportError(RuntimeError):
    pass


def dims(aspect: str, res: str) -> tuple[int, int]:
    if aspect not in ASPECTS:
        raise ExportError(f"Tỷ lệ không hỗ trợ: {aspect}. Có: {', '.join(ASPECTS)}")
    if res not in RESOLUTIONS:
        raise ExportError(f"Độ phân giải không hỗ trợ: {res}. Có: {', '.join(RESOLUTIONS)}")
    s = RESOLUTIONS[res]
    ev = lambda v: int(round(v / 2)) * 2
    return {"9:16": (s, ev(s * 16 / 9)), "16:9": (ev(s * 16 / 9), s), "1:1": (s, s), "4:5": (s, ev(s * 5 / 4))}[aspect]


def project_aspect(p: dict) -> str | None:
    return RF.aspect_of(int(p["settings"]["width"]), int(p["settings"]["height"]))


def normalize(cfg: dict, p: dict) -> dict:
    """Điền mặc định & kiểm hợp lệ một cấu hình xuất."""
    c = dict(cfg or {})
    if c.get("platform") == "project":                 # "Như dự án": đúng khung / FPS hiện tại (cách xuất cũ)
        W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
        c.update(aspect=project_aspect(p) or f"{W}:{H}", res=c.get("res") or "project", fps=int(p["settings"].get("fps") or 30),
                 reframe="keep", w=W, h=H)
        c.setdefault("quality", "chuan")
        c.setdefault("encoder", "auto")
        c.setdefault("overwrite", False)
        if c["quality"] not in QUALITY:
            raise ExportError(f"Chất lượng lạ: {c['quality']}")
        return c
    pl = PLATFORMS.get(c.get("platform") or "custom") or PLATFORMS["custom"]
    c.setdefault("platform", "custom")
    c["aspect"] = c.get("aspect") or pl["aspect"] or project_aspect(p) or "9:16"
    c["res"] = c.get("res") or pl["res"]
    c["fps"] = int(c.get("fps") or pl["fps"] or int(p["settings"].get("fps") or 30))
    if c["fps"] not in FPS_CHOICES:
        raise ExportError(f"FPS không hỗ trợ: {c['fps']}. Có: {FPS_CHOICES}")
    c["quality"] = c.get("quality") or "chuan"
    if c["quality"] not in QUALITY:
        raise ExportError(f"Chất lượng lạ: {c['quality']}")
    c["encoder"] = c.get("encoder") or "auto"
    c["reframe"] = c.get("reframe") or "smart"
    if c["reframe"] not in RF.MODES:
        raise ExportError(f"Reframe lạ: {c['reframe']}")
    c["w"], c["h"] = dims(c["aspect"], c["res"])
    c.setdefault("overwrite", False)
    return c


def encode_params(c: dict) -> dict:
    s = min(c["w"], c["h"])
    mr = MAXRATE.get(s, 16) * (1.5 if c["fps"] >= 48 else 1.0)
    cq = 21 + QUALITY[c["quality"]]
    if s >= 1440:
        cq -= 1
    return {"w": c["w"], "h": c["h"], "fps": c["fps"], "cq": cq, "maxrate": f"{int(mr)}M",
            "bufsize": f"{int(mr * 2)}M", "abr": ABR.get(s, "192k")}


def estimate_mb(c: dict, duration: float) -> float:
    """ƯỚC TÍNH dung lượng (MB): ~55% trần bitrate hình + bitrate tiếng. Chỉ để tham khảo."""
    e = encode_params(c)
    v = float(e["maxrate"].rstrip("M")) * 1e6 * 0.55
    a = float(e["abr"].rstrip("k")) * 1e3
    return round((v + a) * max(duration, 0) / 8 / 1e6, 1)


# ------------------------------------------------------------------ năng lực bộ mã hóa (đo thật, có đệm)
_CAP: dict = {}


def capability(w: int, h: int, fps: int, encoder: str = "auto") -> dict:
    """Mã hóa thử 3 khung đúng kích thước bằng NVENC / x264 -> biết tổ hợp có chạy được không (không đoán)."""
    from .render import nvenc_ok
    res = {}
    for enc in ("h264_nvenc", "libx264"):
        key = (enc, w, h, fps)
        if key not in _CAP:
            if enc == "h264_nvenc" and not nvenc_ok():
                _CAP[key] = {"ok": False, "error": "máy không có NVENC"}
            else:
                cmd = [find_binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", f"color=c=gray:s={w}x{h}:r={fps}:d=0.2",
                       "-frames:v", "3", "-c:v", enc, "-profile:v", "high", "-pix_fmt", "yuv420p", "-f", "null", "-"]
                try:
                    r = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
                    _CAP[key] = {"ok": r.returncode == 0,
                                 "error": r.stderr.decode("utf-8", "replace").strip()[-200:] if r.returncode else ""}
                except (OSError, subprocess.TimeoutExpired) as e:
                    _CAP[key] = {"ok": False, "error": str(e)}
        res[enc] = _CAP[key]
    want = {"nvenc": "h264_nvenc", "x264": "libx264"}.get(encoder)
    if want:
        chosen = want if res[want]["ok"] else None
    else:
        chosen = "h264_nvenc" if res["h264_nvenc"]["ok"] else ("libx264" if res["libx264"]["ok"] else None)
    return {"w": w, "h": h, "fps": fps, "encoders": res, "chosen": chosen, "ok": chosen is not None,
            "fallback": encoder in ("auto", "nvenc") and chosen == "libx264"}


# ------------------------------------------------------------------ dự án dẫn xuất
def derive(p: dict, c: dict) -> tuple[dict, list[str]]:
    """Bản sao dự án ở khung c['w']×c['h'], fps c['fps'], áp reframe. Không sửa p."""
    q = P.deep(p)
    W0, H0 = int(q["settings"]["width"]), int(q["settings"]["height"])
    W, H = c["w"], c["h"]
    notes = []
    q["settings"]["width"], q["settings"]["height"], q["settings"]["fps"] = W, H, int(c["fps"])
    same_aspect = abs(W0 / H0 - W / H) < 0.01
    if not same_aspect and c.get("reframe") != "keep":
        params = ((p.get("meta") or {}).get("reframe") or {}).get(c["aspect"])
        have = set((params or {}).get("clips") or {})
        need = {cc["id"] for _, cc in RF.fullframe_clips(p)}
        if params is None or not need <= have or params.get("mode") != c["reframe"]:
            params = RF.compute(p, c["aspect"], W, H, c["reframe"])
            notes.append("Reframe tính lúc xuất (chưa lưu vào dự án) — dùng 'Xem khung theo tỷ lệ' để xem/chỉnh trước")
        notes += RF.apply(q, params, W, H)
        cs = q["captions"]["style"]
        if cs.get("position", "bottom") == "bottom" and cs.get("pos_y") is None:
            safe = 0.17 if H > W * 1.2 else 0.08
            want = (safe + 0.02) * H * 1080.0 / min(W, H)          # margin_v theo đơn vị 1080 cạnh ngắn
            old = float(cs.get("margin_v", 340))
            if H > W * 1.2:
                cs["margin_v"] = max(old, want) if (H0 > W0 * 1.2) else want
            else:
                cs["margin_v"] = want
            if abs(cs["margin_v"] - old) > 1:
                notes.append(f"Phụ đề: lề dưới {old:.0f} → {cs['margin_v']:.0f} (vùng an toàn {c['aspect']})")
    return q, notes


# ------------------------------------------------------------------ kiểm tra file sau khi xuất
def _run(cmd, timeout=1800):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)


def _caption_points(q: dict, n: int = 5) -> list[float]:
    """Thời điểm đo phụ đề: giữa một TỪ đủ dài (tránh lúc đổi từ / hiệu ứng nảy chữ 0,2 s đầu), lượng tử theo khung."""
    D = P.timeline_duration(q)
    fps = int(q["settings"].get("fps") or 30)
    cand = []
    for it in q["captions"]["items"]:
        a, b = float(it["start"]), float(it["end"])
        if not str(it.get("text", "")).strip() or b - a < 0.5 or b > D - 0.2:
            continue
        ws = [w for w in (it.get("words") or []) if float(w.get("e", 0)) - float(w.get("s", 0)) >= 0.35]
        if it.get("words") and not ws:
            continue
        if ws:
            w = max(ws, key=lambda w: float(w["e"]) - float(w["s"]))
            t = float(w["s"]) + max(0.25, (float(w["e"]) - float(w["s"])) * 0.6)
            t = min(t, float(w["e"]) - 0.06)
        else:
            t = (a + b) / 2
        cand.append((math.floor(t * fps) + 0.5) / fps)
    if not cand:
        return []
    idx = sorted({int(round(k * (len(cand) - 1) / max(n - 1, 1))) for k in range(min(n, len(cand)))})
    return [round(cand[i], 4) for i in idx]


def captions_visible(video: Path, q: dict, times: list[float]) -> list[dict]:
    """Chữ phụ đề có thật trên khung xuất không: vẽ riêng lớp chữ (libass) -> điểm ảnh màu chữ -> so với khung xuất."""
    import numpy as np
    from .qc.measure import grab
    from .subtitles import build_ass
    from .fonts import stage
    W, H = int(q["settings"]["width"]), int(q["settings"]["height"])
    h = 360
    w = int(round(W * h / H / 2)) * 2
    out = []
    with tempfile.TemporaryDirectory(prefix="klacut_vcap_") as tmp:
        txt = build_ass(q)
        (Path(tmp) / "t.ass").write_text(txt, encoding="utf-8")
        (Path(tmp) / "fonts").mkdir(exist_ok=True)
        stage(Path(tmp), txt)
        for t in times:
            # 07/12: vẽ đúng khung t (setpts) thay vì dựng lại cả đoạn 0..t
            r = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                                f"color=c=0x00FF00:s={W}x{H}:r=25:d=0.08", "-vf",
                                f"setpts=PTS+{t:.3f}/TB,ass=t.ass:fontsdir=fonts,scale={w}:{h}:flags=area",
                                "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                               capture_output=True, cwd=tmp, timeout=120, creationflags=CREATE_NO_WINDOW)
            if r.returncode or len(r.stdout) < w * h * 3:
                out.append({"t": t, "visible": None, "why": "không vẽ được lớp chữ"})
                continue
            lay = np.frombuffer(r.stdout[: w * h * 3], dtype=np.uint8).reshape(h, w, 3).astype(np.int16)
            # ruột nét chữ (khác xa nền xanh, bỏ viền 1 px) — không phụ thuộc màu kiểu phụ đề (2 tầng, phát sáng…)
            core = (np.abs(lay[..., 0]) + np.abs(lay[..., 1] - 255) + np.abs(lay[..., 2])) > 200
            inner = core.copy()
            inner[1:, :] &= core[:-1, :]
            inner[:-1, :] &= core[1:, :]
            inner[:, 1:] &= core[:, :-1]
            inner[:, :-1] &= core[:, 1:]
            if inner.sum() >= 30:
                core = inner
            if core.sum() < 30:
                out.append({"t": t, "visible": None, "why": "lớp chữ không có nét đủ rõ để đo"})
                continue
            fr = grab(str(video), t, h, gray=False)
            if fr is None or fr.shape[:2] != (h, w):
                out.append({"t": t, "visible": False, "why": "không đọc được khung xuất"})
                continue
            d = np.abs(fr.astype(np.int16)[core] - lay[core]).sum(-1)
            hit = float((d < 90).mean())
            out.append({"t": t, "visible": hit > 0.5, "match": round(hit, 3)})
    return out


def verify(video: str | Path, q: dict, c: dict, *, expect_audio: bool | None = None, deep_qc: bool = True) -> dict:
    """Kiểm tra file MP4 sau xuất — mã thoát 0 của FFmpeg CHƯA đủ. Trả {ok, checks[], qc}."""
    from .qc.probe import ProbeError, probe
    from .qc.measure import audible_intervals, grab
    v = Path(video)
    checks = []

    def ck(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
        return ok

    if not ck("File tồn tại và có dữ liệu", v.exists() and v.stat().st_size > 1000, f"{v.stat().st_size if v.exists() else 0} byte"):
        return {"ok": False, "checks": checks}
    try:
        info = probe(v)
    except (ProbeError, OSError) as e:
        ck("Đọc được container (ffprobe)", False, e)
        return {"ok": False, "checks": checks}
    ck("Đọc được container (ffprobe)", True, info["format"].get("format_name", ""))
    vs, a = info.get("video"), info.get("audio")
    ck("Có luồng hình", vs is not None)
    if vs is None:
        return {"ok": False, "checks": checks}
    ck("Codec H.264", vs.get("codec_name") == "h264", vs.get("codec_name"))
    ck("Độ phân giải đúng", (info.get("width"), info.get("height")) == (c["w"], c["h"]),
       f"{info.get('width')}x{info.get('height')} (cần {c['w']}x{c['h']})")
    ck("FPS đúng", abs(float(info.get("fps") or 0) - c["fps"]) < 0.02 * c["fps"], f"{info.get('fps', 0):.3f} (cần {c['fps']})")
    ck("Điểm ảnh vuông (không kéo méo)", (info.get("sar") or "1:1") in ("1:1", "0:1", "N/A"), info.get("sar"))
    ck("Định dạng màu yuv420p (phát được mọi nơi)", vs.get("pix_fmt") == "yuv420p", vs.get("pix_fmt"))
    D = P.timeline_duration(q)
    tol = max(0.15, 3.0 / c["fps"])
    ck("Thời lượng đúng", abs(float(info.get("duration") or 0) - D) <= tol,
       f"{float(info.get('duration') or 0):.3f}s (timeline {D:.3f}s, sai số cho phép {tol:.2f}s)")
    if expect_audio is None:
        expect_audio = bool(audible_intervals(q))
    if expect_audio:
        ck("Có luồng tiếng AAC 48 kHz", a is not None and a.get("codec_name") == "aac" and str(a.get("sample_rate")) == "48000",
           f"{(a or {}).get('codec_name')} {(a or {}).get('sample_rate')}")
    # khung đầu / giữa / cuối giải mã được
    for lab, t in (("đầu", 0.05), ("giữa", D / 2), ("cuối", max(0.0, D - 0.25))):
        fr = grab(str(v), t, 180)
        ck(f"Giải mã được khung {lab} ({t:.2f}s)", fr is not None)
    # moov ở đầu file (faststart) — để phát ngay trên web / điện thoại
    with v.open("rb") as f:
        head = f.read(1 << 16)
    ck("Chỉ mục 'moov' ở đầu file (faststart)", head.find(b"moov") != -1 and (head.find(b"mdat") == -1 or head.find(b"moov") < head.find(b"mdat")))
    # giải mã toàn bộ (≤ 3 phút) hoặc chỉ khung khóa (dài hơn) để bắt lỗi container
    args = ["-v", "error"] + (["-skip_frame", "nokey"] if D > 180 else []) + ["-i", str(v), "-f", "null", "-"]
    r = _run([find_binary("ffmpeg"), "-hide_banner", "-nostdin", *args])
    errs = [x for x in r.stderr.decode("utf-8", "replace").splitlines() if x.strip()]
    ck("Giải mã không lỗi" + (" (khung khóa)" if D > 180 else " (toàn bộ)"), r.returncode == 0 and not errs, "; ".join(errs[:2]))
    pts = _caption_points(q)
    cap = []
    if pts:
        cap = captions_visible(v, q, pts)
        shown = [x for x in cap if x.get("visible")]
        unknown = [x for x in cap if x.get("visible") is None]
        measured = len(cap) - len(unknown)
        if measured == 0:                          # không mốc nào đo được -> không kết luận trượt (ghi rõ để xem tay)
            ck("Phụ đề có trên khung xuất", True, f"không đo được {len(cap)} mốc — nên xem tay vài chỗ có phụ đề")
        else:
            ck("Phụ đề có trên khung xuất", len(shown) >= max(1, measured * 2 // 3),
               f"{len(shown)}/{measured} thời điểm thấy chữ" + (f", {len(unknown)} không đo được" if unknown else ""))
    qc = None
    if deep_qc:
        from .qc import measure
        from .qc.findings import Report
        from .qc import static
        rep = Report(target="export")
        # khoảng trống CÓ SẴN trên timeline (QC tĩnh đã cảnh báo) không phải do xuất gây ra
        tl = Report()
        static.check_timeline(tl, q)
        gaps = [(f["t0"], f["t1"]) for f in tl.findings if f["code"] in ("gap", "tail_gap") and f["t0"] is not None]
        has_gap = lambda a, b: any(min(b, g1) - max(a, g0) > 0.02 for g0, g1 in gaps)  # noqa: E731
        with tempfile.TemporaryDirectory(prefix="klacut_vqc_") as tmp:
            for name, fn in (("Khung đen / đứng hình", lambda: measure.check_black_freeze(rep, q, v, has_gap=has_gap)),
                             ("Âm thanh", lambda: measure.check_audio(rep, q, v, Path(tmp)))):
                try:
                    fn()
                except Exception as e:                       # phép đo hỏng -> ghi lỗi (không coi là đạt)
                    rep.ran(name, "QC08", "error", f"{type(e).__name__}: {e}")
        qc = rep.to_dict()
        bad = [f for f in qc["findings"] if f["code"] in ("black_frames", "audio_dropout", "no_audio", "silent_output")
               and f["severity"] in ("ERROR", "BLOCKER")]
        ck("Không có khung đen / mất tiếng do xuất", not bad and qc["overall"] != "QC_LOI",
           "; ".join(f"{f['title']} @{f['t0']}" for f in bad[:3]) or ("QC đo lỗi" if qc["overall"] == "QC_LOI" else ""))
    return {"ok": all(x["ok"] for x in checks), "checks": checks, "captions": cap, "qc": qc,
            "timeline_gaps": gaps if deep_qc else None,
            "probe": {"w": info.get("width"), "h": info.get("height"), "fps": info.get("fps"),
                      "duration": info.get("duration"), "vcodec": vs.get("codec_name"),
                      "acodec": (a or {}).get("codec_name"), "size_mb": round(v.stat().st_size / 1e6, 2)}}


# ------------------------------------------------------------------ preset người dùng
def presets_path() -> Path:
    return home_dir() / "export_presets.json"


def load_presets() -> dict:
    p = presets_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def save_preset(name: str, cfg: dict) -> dict:
    name = (name or "").strip()
    if not name:
        raise ExportError("Đặt tên preset")
    keep = {k: cfg[k] for k in ("platform", "aspect", "res", "fps", "quality", "encoder", "reframe") if k in cfg}
    allp = load_presets()
    allp[name] = {**keep, "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmp = presets_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(allp, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, presets_path())
    return allp[name]


def duplicate_preset(name: str, new: str) -> dict:
    allp = load_presets()
    if name in PLATFORMS:
        base = {k: v for k, v in PLATFORMS[name].items() if k in ("aspect", "res", "fps")} | {"platform": name}
    elif name in allp:
        base = allp[name]
    else:
        raise ExportError(f"Không có preset {name}")
    return save_preset(new, base)


def delete_preset(name: str) -> None:
    allp = load_presets()
    allp.pop(name, None)
    tmp = presets_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(allp, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, presets_path())


# ------------------------------------------------------------------ hàng đợi xuất (batch) + nhật ký khôi phục
def default_name(p: dict, c: dict) -> str:
    safe = re.sub(r'[\\/:*?"<>|]+', "_", p.get("name") or "video").strip() or "video"
    return f"{safe}_{c['w']}x{c['h']}_{c['fps']}fps.mp4"


def _keep_bad(part: Path, out: Path) -> Path:
    """Đổi tên file chưa đạt kiểm tra thành *.LOI_kiem_tra.mp4. File cùng tên cũ đang mở (Windows khóa) -> dùng tên
    có giờ, không bao giờ làm mất file vừa xuất."""
    bad = out.with_name(out.stem + ".LOI_kiem_tra.mp4")
    try:
        os.replace(part, bad)
        return bad
    except OSError:
        pass
    alt = out.with_name(out.stem + time.strftime("_%H%M%S") + ".LOI_kiem_tra.mp4")
    try:
        os.replace(part, alt)
        return alt
    except OSError:
        return part                                     # không đổi được tên: giữ nguyên file đang xuất


def journal_path(sess_dir) -> Path:
    d = Path(sess_dir) / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d / "jobs.json"


def _load_journal(sess_dir) -> dict:
    p = journal_path(sess_dir)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            bad = p.with_name(f"jobs.hong_{int(time.time())}.json")
            shutil.copy2(p, bad)
            return {"jobs": [], "_broken": str(bad)}
    return {"jobs": []}


_JLOCK = threading.Lock()


def _save_job(sess_dir, job: dict) -> None:
    job["beat"] = round(time.time(), 1)
    with _JLOCK:
        j = _load_journal(sess_dir)
        keep = {k: v for k, v in job.items() if not k.startswith("_")}
        for i, x in enumerate(j["jobs"]):
            if x["id"] == job["id"]:
                j["jobs"][i] = keep
                break
        else:
            j["jobs"].append(keep)
        j["jobs"] = j["jobs"][-200:]
        p = journal_path(sess_dir)
        tmp = p.with_name(f"jobs.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(j, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)


def jobs(sess_dir) -> list[dict]:
    return _load_journal(sess_dir).get("jobs", [])


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259
        except OSError:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def interrupted(sess_dir) -> list[dict]:
    """Job còn ghi 'queued'/'running'/'verifying' mà tiến trình ghi nó KHÔNG còn chạy -> bị gián đoạn.
    Job của chính phiên này hoặc của một cửa sổ KLACUT khác còn sống thì không tính."""
    out = []
    for jb in jobs(sess_dir):
        if jb.get("status") not in ("running", "queued", "verifying"):
            continue
        pid = int(jb.get("pid") or 0)
        stale = jb["status"] != "queued" and time.time() - float(jb.get("beat") or 0) > 180   # PID có thể bị dùng lại
        if pid == os.getpid() or (_pid_alive(pid) and not stale):
            continue
        part = Path(jb.get("part") or "")
        out.append(dict(jb, part_exists=part.exists(), part_size=part.stat().st_size if part.exists() else 0))
    return out


def mark_interrupted(sess_dir, job_id: str, status: str = "interrupted", note: str = "") -> None:
    for jb in jobs(sess_dir):
        if jb["id"] == job_id:
            jb["status"], jb["error"] = status, note or jb.get("error")
            jb["ended"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            _save_job(sess_dir, jb)
            return


class ExportQueue:
    """Hàng đợi xuất tuần tự (mỗi lúc MỘT job mã hóa — không chạy GPU chồng). Hủy từng job. Ghi nhật ký jobs.json."""

    def __init__(self, sess, on_update=None):
        self.sess = sess
        self.on_update = on_update or (lambda job: None)
        self.items: list[dict] = []
        self._cancel: dict[str, threading.Event] = {}
        self._thread = None
        self._lock = threading.Lock()

    def add(self, cfg: dict, out: str | Path | None = None, proj: dict | None = None) -> dict:
        from .license import require            # bản cài hết dùng thử: khóa xuất video
        require("export")
        p = proj or self.sess.load()
        c = normalize(cfg, p)
        out = Path(out) if out else self.sess.dir / "exports" / default_name(p, c)
        if not out.is_absolute():
            out = self.sess.dir / out
        if out.suffix.lower() != ".mp4":
            out = out.with_suffix(".mp4")
        with self._lock:
            busy = [j for j in self.items if j["status"] in ("queued", "running", "verifying")
                    and os.path.normcase(j["out"]) == os.path.normcase(str(out))]
            if busy:
                raise ExportError(f"Đã có job đang ghi vào {out.name} — không ghi hai job vào cùng file")
            if out.exists() and not c.get("overwrite"):
                raise ExportError(f"Đã có file {out} — chọn tên khác hoặc xác nhận ghi đè")
            jid = time.strftime("x%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
            job = {"id": jid, "cfg": c, "out": str(out), "part": str(out.with_name(out.stem + ".dang_xuat.mp4")),
                   "status": "queued", "progress": 0.0, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "started": None, "ended": None, "seconds": None, "speed": None, "encoder": None, "error": None,
                   "notes": [], "verify": None, "revision": p.get("revision"), "pid": os.getpid(),
                   "_proj": P.deep(p)}
            self.items.append(job)
            self._cancel[jid] = threading.Event()
        _save_job(self.sess.dir, job)
        self.on_update(job)
        return job

    def cancel(self, jid: str) -> bool:
        ev = self._cancel.get(jid)
        if ev is None:
            return False
        ev.set()
        for j in self.items:
            if j["id"] == jid and j["status"] == "queued":
                j["status"], j["ended"] = "cancelled", time.strftime("%Y-%m-%dT%H:%M:%S")
                _save_job(self.sess.dir, j)
                self.on_update(j)
        return True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="klacut-export")
        self._thread.start()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def busy(self) -> bool:
        return any(j["status"] in ("queued", "running", "verifying") for j in self.items)

    def _loop(self):
        while True:
            with self._lock:
                job = next((j for j in self.items if j["status"] == "queued"), None)
            if job is None:
                return
            self._run(job)

    def _run(self, job: dict) -> None:
        from .render import render
        ev = self._cancel[job["id"]]
        c, out, part = job["cfg"], Path(job["out"]), Path(job["part"])
        job.update(status="running", started=time.strftime("%Y-%m-%dT%H:%M:%S"), pid=os.getpid())
        _save_job(self.sess.dir, job)
        self.on_update(job)
        t0 = time.time()
        try:
            cap = capability(c["w"], c["h"], c["fps"], c["encoder"])
            if not cap["ok"]:
                raise ExportError(f"Bộ mã hóa không hỗ trợ {c['w']}x{c['h']}@{c['fps']}: "
                                  f"{cap['encoders']['h264_nvenc'].get('error') or ''} {cap['encoders']['libx264'].get('error') or ''}")
            enc = {"h264_nvenc": "nvenc", "libx264": "x264"}[cap["chosen"]]
            if cap["fallback"]:
                job["notes"].append("NVENC không chạy được tổ hợp này — dùng x264 (CPU)")
            q, notes = derive(job["_proj"], c)
            job["notes"] += notes
            dur = P.timeline_duration(q)
            out.parent.mkdir(parents=True, exist_ok=True)

            def prog(x):
                job["progress"] = round(float(x), 4)
                el = time.time() - t0
                job["speed"] = round(x * dur / el, 2) if el > 0.5 and x > 0 else None
                if time.time() - float(job.get("beat") or 0) > 5:
                    _save_job(self.sess.dir, job)
                self.on_update(job)

            r = render(q, part, preset=encode_params(c), encoder=enc, progress=prog, cancel=ev)
            job["encoder"] = r.get("encoder")
            if ev.is_set():
                raise InterruptedError("Đã hủy")
            job.update(status="verifying")
            _save_job(self.sess.dir, job)
            self.on_update(job)
            vr = verify(part, q, c)
            job["verify"] = {"ok": vr["ok"], "checks": vr["checks"], "probe": vr.get("probe"),
                             "captions": vr.get("captions"),
                             "qc": None if not vr.get("qc") else {"overall": vr["qc"]["overall"], "counts": vr["qc"]["counts"],
                                                                 "findings": vr["qc"]["findings"][:30]}}
            if not vr["ok"]:
                bad = _keep_bad(part, out)
                raise ExportError("Kiểm tra file sau xuất KHÔNG đạt: " +
                                  "; ".join(x["name"] + (f" ({x['detail']})" if x["detail"] else "")
                                            for x in vr["checks"] if not x["ok"]) + f" — file giữ tại {bad.name}")
            if out.exists() and not c.get("overwrite"):
                raise ExportError(f"Trong lúc xuất đã xuất hiện file {out.name} — không ghi đè (file mới giữ tại {part.name})")
            os.replace(part, out)
            job.update(status="done", progress=1.0)
        except InterruptedError:
            job.update(status="cancelled", error="Người dùng hủy")
            if part.exists():
                part.unlink()
        except Exception as e:                           # job lỗi: ghi lại lỗi, KHÔNG dừng hàng đợi
            job.update(status="failed", error=f"{type(e).__name__}: {e}"[:1500])
            if part.exists() and job.get("status") == "failed" and "giữ tại" not in str(e):
                part.unlink()
        job.update(ended=time.strftime("%Y-%m-%dT%H:%M:%S"), seconds=round(time.time() - t0, 1))
        _save_job(self.sess.dir, job)
        self.on_update(job)
