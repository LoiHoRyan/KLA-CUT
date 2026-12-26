"""Quét nguồn chuyên sâu (Mốc 2B) — đọc hiểu tư liệu bằng các công cụ CHẠY TRÊN MÁY, không gọi API trả phí.

Hai tầng:
1) QUÉT NHANH (vài giây / clip, chạy nền): thông số + máy quay (metadata ffprobe), fps cao -> dùng làm chậm, độ nghiêng
   khung hình (hướng cạnh ảnh), khuôn mặt (YuNet ONNX qua onnxruntime), lời nói (Silero VAD đi kèm faster-whisper),
   vai trò A-roll / B-roll, điểm chất lượng 0–100 + dải chất lượng theo thời gian (từ analyze.py), nhóm take quay liền
   nhau, bảng nhận xét tổng hợp.
2) ĐỌC HIỂU NỘI DUNG (chậm hơn, chạy nền, có thể dừng / chạy tiếp): Qwen3-VL qua Ollama trên máy -> mô tả tiếng Việt,
   chủ thể, hành động, bối cảnh, chữ trên hình, số người, góc máy, tag; lời thoại bằng Whisper (đã có trong KLACUT)
   cho clip có tiếng nói.

Mọi kết quả lưu đệm theo vân tay file (~/.klacut/cache/qe_deep) -> lần sau mở lại không quét lại.
Địa chỉ Ollama / tên model đọc từ cấu hình (~/.klacut/config.json -> "quick_edit": {"ollama_url", "vl_model"}),
có kiểm tra kết nối, timeout, báo lỗi rõ; không hardcode máy khác.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

from ..util import find_binary, home_dir, run

VERSION = 2
VL_VERSION = 2
DEFAULT_OLLAMA = "http://127.0.0.1:11434"
DEFAULT_VL = "qwen3-vl:8b-instruct"


class DeepError(RuntimeError):
    pass


# ============================================================================ cấu hình
def settings() -> dict:
    cfg = {}
    p = home_dir() / "config.json"
    if p.is_file():
        try:
            cfg = (json.loads(p.read_text(encoding="utf-8")) or {}).get("quick_edit") or {}
        except ValueError:
            cfg = {}
    return {"ollama_url": (cfg.get("ollama_url") or os.environ.get("KLACUT_OLLAMA_URL") or DEFAULT_OLLAMA).rstrip("/"),
            "vl_model": cfg.get("vl_model") or DEFAULT_VL, "vl_timeout": float(cfg.get("vl_timeout") or 180),
            "transcribe": bool(cfg.get("transcribe", True)),
            "vl_frames": int(os.environ.get("KLACUT_QE_VL_FRAMES") or cfg.get("vl_frames") or 3),
            "vl_height": int(os.environ.get("KLACUT_QE_VL_HEIGHT") or cfg.get("vl_height") or 448)}


# ============================================================================ tiện ích
def _cache(fp: str, kind: str) -> Path:
    return home_dir() / "cache" / "qe_deep" / f"{fp}_{kind}_v{VERSION if kind == 'scan' else VL_VERSION}.json"


def _load(fp: str, kind: str):
    p = _cache(fp, kind)
    if fp and p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return None
    return None


def _save(fp: str, kind: str, data: dict) -> None:
    if not fp:
        return
    p = _cache(fp, kind)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def fold(s: str) -> str:
    """bỏ dấu tiếng Việt + chữ thường (để tìm kiếm)."""
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _probe_tags(path: str) -> dict:
    p = run([find_binary("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            check=False)
    try:
        return json.loads((p.stdout or b"{}").decode("utf-8", "replace"))
    except ValueError:
        return {}


def camera_info(src: dict) -> dict:
    """Máy quay, thời điểm quay, fps cao, hướng khung, nhãn độ phân giải — từ metadata thật."""
    d = _probe_tags(src["path"])
    fmt_tags = {k.lower(): v for k, v in ((d.get("format") or {}).get("tags") or {}).items()}
    cam = None
    for k in ("com.apple.quicktime.model", "model", "encoder", "com.android.manufacturer", "make"):
        v = fmt_tags.get(k)
        if v and not re.match(r"^(lavf|lavc|ffmpeg|isom|handbrake)", str(v).lower()):
            cam = str(v).strip()
            break
    for st in d.get("streams", []):
        hn = ((st.get("tags") or {}).get("handler_name") or "")
        if not cam and "dji" in hn.lower():
            cam = "DJI"
    created = fmt_tags.get("creation_time") or fmt_tags.get("com.apple.quicktime.creationdate")
    m = re.search(r"(20\d{2})(\d{2})(\d{2})_?(\d{2})(\d{2})(\d{2})", src["name"])
    if not created and m:
        created = "{}-{}-{}T{}:{}:{}".format(*m.groups())
    w, h, fps = int(src.get("width") or 0), int(src.get("height") or 0), float(src.get("fps") or 0)
    long_side = max(w, h)
    res = ("4K" if long_side >= 3800 else "2.7K" if long_side >= 2600 else "1080p" if long_side >= 1900
           else "720p" if long_side >= 1270 else f"{min(w, h)}p" if w else "")
    orient = "" if not w else ("dọc 9:16" if h > w * 1.2 else "ngang 16:9" if w > h * 1.2 else "vuông")
    return {"camera": cam, "created": created, "fps": round(fps, 2), "slowmo": fps >= 47.0,
            "slowmo_max": 0.25 if fps >= 95 else 0.5 if fps >= 47 else 1.0,
            "res": res, "orient": orient}


def _frames(path: str, times: list, height: int = 360) -> list:
    """Khung hình xám giữ đúng tỉ lệ (để đo nghiêng) tại các thời điểm."""
    out = []
    for t in times:
        p = run([find_binary("ffmpeg"), "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1",
                 "-vf", f"scale=-2:{height}:flags=area,format=gray", "-pix_fmt", "gray", "-f", "image2pipe",
                 "-vcodec", "pgm", "-"],
                check=False)
        b = p.stdout or b""
        mm = re.match(rb"P5\s+(\d+)\s+(\d+)\s+(\d+)\s", b)
        if not mm or mm.group(3) != b"255":
            continue
        w, h = int(mm.group(1)), int(mm.group(2))
        data = np.frombuffer(b[mm.end():mm.end() + w * h], dtype=np.uint8)
        if data.size == w * h:
            out.append(data.reshape(h, w).astype(np.float32) / 255.0)
    return out


def _frames_bgr(path: str, times: list, height: int = 640) -> list:
    out = []
    for t in times:
        p = run([find_binary("ffmpeg"), "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1",
                 "-vf", f"scale=-2:{height}:flags=area", "-pix_fmt", "rgb24", "-f", "image2pipe", "-vcodec", "ppm",
                 "-"], check=False)
        b = p.stdout or b""
        mm = re.match(rb"P6\s+(\d+)\s+(\d+)\s+(\d+)\s", b)
        if not mm or mm.group(3) != b"255":
            continue
        w, h = int(mm.group(1)), int(mm.group(2))
        data = np.frombuffer(b[mm.end():mm.end() + w * h * 3], dtype=np.uint8)
        if data.size == w * h * 3:
            out.append(data.reshape(h, w, 3)[:, :, ::-1].copy())      # RGB -> BGR (YuNet)
    return out


# ============================================================================ nghiêng khung hình
def _tilt_one(f: np.ndarray) -> tuple[float | None, float]:
    f = (f[:-2, :-2] + f[:-2, 1:-1] + f[:-2, 2:] + f[1:-1, :-2] + f[1:-1, 1:-1] + f[1:-1, 2:]
         + f[2:, :-2] + f[2:, 1:-1] + f[2:, 2:]) / 9.0                   # làm mịn: bớt răng cưa điểm ảnh
    gx = f[1:-1, 2:] - f[1:-1, :-2]
    gy = f[2:, 1:-1] - f[:-2, 1:-1]
    mag = np.hypot(gx, gy)
    thr = np.percentile(mag, 97)
    sel = mag >= max(thr, 0.08)
    if sel.sum() < 200:
        return None, 0.0
    ang = np.degrees(np.arctan2(gy[sel], gx[sel]))                     # hướng gradient
    dev = ((ang + 45) % 90) - 45                                       # lệch so với trục ngang / dọc gần nhất
    keep = np.abs(dev) < 12
    a, w = dev[keep], mag[sel][keep]
    if a.size < 150:
        return None, 0.0
    hist, edges = np.histogram(a, bins=96, range=(-12, 12), weights=w)
    k = int(np.argmax(np.convolve(hist, np.ones(3) / 3, mode="same")))
    peak = (edges[k] + edges[k + 1]) / 2
    near = np.abs(a - peak) < 1.5
    est = float(np.average(a[near], weights=w[near])) if near.any() else float(peak)
    return -est, float(w[near].sum() / max(w.sum(), 1e-9))


def tilt_degrees(frames: list) -> tuple[float | None, float]:
    """Góc gợi ý xoay (độ) để khung hình thẳng, từ các cạnh gần ngang / dọc mạnh nhất.
    Chỉ trả về khi CÁC KHUNG ĐỒNG THUẬN (lệch nhau <= 1.2°) — tránh báo nhầm với cảnh có nhiều đường chéo.
    Trả về (góc | None, độ tin cậy 0..1)."""
    est = [e for e in (_tilt_one(f) for f in frames) if e[0] is not None]
    if not est:
        return None, 0.0
    if len(est) == 1:
        return round(est[0][0], 2), round(est[0][1], 3)
    vals = np.array([e[0] for e in est])
    confs = np.array([e[1] for e in est])
    med = float(np.median(vals))
    agree = np.abs(vals - med) <= 1.2
    if agree.sum() < 2:
        return None, 0.0
    return round(float(np.average(vals[agree], weights=confs[agree])), 2), round(float(confs[agree].mean()), 3)


# ============================================================================ khuôn mặt (YuNet)
_YUNET = {}


def yunet_path() -> Path | None:
    cfg_p = os.environ.get("KLACUT_YUNET")
    if cfg_p and Path(cfg_p).is_file():
        return Path(cfg_p)
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    for p in sorted(hub.glob("models--opencv--face_detection_yunet/snapshots/*/face_detection_yunet_2023mar*.onnx")):
        return p
    return None


def _yunet():
    p = yunet_path()
    if p is None:
        return None
    if str(p) not in _YUNET:
        import onnxruntime as ort
        # YuNet rất nhẹ (~0.2 MB): chạy CPU cho chắc, để GPU cho Qwen3-VL / Whisper
        _YUNET[str(p)] = ort.InferenceSession(str(p), providers=["CPUExecutionProvider"])
    return _YUNET[str(p)]


def _nms(boxes: np.ndarray, scores: np.ndarray, thr: float = 0.3) -> list:
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
        iou = inter / (area(boxes[i]) + area(boxes[order[1:]]) - inter + 1e-9)
        order = order[1:][iou < thr]
    return keep


def detect_faces(bgr: np.ndarray, score_thr: float = 0.6) -> list:
    """Khuôn mặt [(x, y, w, h, điểm)] theo tọa độ ảnh gốc. YuNet 2023mar: đầu vào cố định 640x640 (đệm giữ tỉ lệ)."""
    sess = _yunet()
    if sess is None:
        raise DeepError("Không thấy model YuNet (opencv/face_detection_yunet) trong bộ đệm Hugging Face")
    S = 640
    h, w = bgr.shape[:2]
    sc = S / max(h, w)
    nh, nw = int(round(h * sc)), int(round(w * sc))
    ys = (np.arange(nh) / sc).astype(int).clip(0, h - 1)
    xs = (np.arange(nw) / sc).astype(int).clip(0, w - 1)
    canvas = np.zeros((S, S, 3), dtype=np.float32)
    canvas[:nh, :nw] = bgr[ys][:, xs]
    blob = canvas.transpose(2, 0, 1)[None]
    outs = dict(zip([o.name for o in sess.get_outputs()], sess.run(None, {sess.get_inputs()[0].name: blob})))
    boxes, scores = [], []
    for s in (8, 16, 32):
        cols = S // s
        cls = np.clip(outs[f"cls_{s}"][0, :, 0], 0, 1)
        obj = np.clip(outs[f"obj_{s}"][0, :, 0], 0, 1)
        sc_ = np.sqrt(cls * obj)
        idx = np.where(sc_ > score_thr)[0]
        if not idx.size:
            continue
        bb = outs[f"bbox_{s}"][0, idx]
        r, c = idx // cols, idx % cols
        cx = (c + bb[:, 0]) * s
        cy = (r + bb[:, 1]) * s
        ww = np.exp(bb[:, 2]) * s
        hh = np.exp(bb[:, 3]) * s
        boxes.append(np.stack([cx - ww / 2, cy - hh / 2, cx + ww / 2, cy + hh / 2], 1))
        scores.append(sc_[idx])
    if not boxes:
        return []
    boxes = np.concatenate(boxes)
    scores = np.concatenate(scores)
    out = []
    for i in _nms(boxes, scores):
        x1, y1, x2, y2 = boxes[i] / sc
        out.append((float(x1), float(y1), float(x2 - x1), float(y2 - y1), float(scores[i])))
    return out


# ============================================================================ lời nói (Silero VAD)
def speech_info(path: str, duration: float) -> dict:
    from ..analysis import read_pcm
    try:
        x = read_pcm(path, 0.0, None, 16000)
    except Exception as e:
        return {"speech_ratio": 0.0, "segments": [], "error": str(e)[:200]}
    if x.size < 16000 * 0.3:
        return {"speech_ratio": 0.0, "segments": []}
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    except ImportError as e:
        return {"speech_ratio": None, "segments": [], "error": f"thiếu faster-whisper: {e}"}
    segs = get_speech_timestamps(x.astype(np.float32), VadOptions(min_silence_duration_ms=400,
                                                                   min_speech_duration_ms=300))
    out = [(round(s["start"] / 16000, 2), round(s["end"] / 16000, 2)) for s in segs]
    total = sum(b - a for a, b in out)
    return {"speech_ratio": round(total / max(len(x) / 16000, 1e-6), 3), "segments": out}


# ============================================================================ quét nhanh 1 nguồn
def scan_source(src: dict, analysis: dict | None = None) -> dict:
    """Quét nhanh (không dùng model ngôn ngữ). Lưu đệm theo vân tay."""
    hit = _load(src.get("fp", ""), "scan")
    if hit is not None:
        return hit
    dur = float(src.get("duration") or 0)
    res = {"version": VERSION, "name": src["name"], "kind": src["kind"], **camera_info(src)}
    times = [0.0] if src["kind"] == "image" else [dur * f for f in (0.2, 0.5, 0.8)]
    gray = _frames(src["path"], times)
    res["tilt"], res["tilt_conf"] = tilt_degrees(gray)
    faces = []
    try:
        for f in _frames_bgr(src["path"], times):
            fs = detect_faces(f)
            area = max((fw * fh for _x, _y, fw, fh, _s in fs), default=0.0) / float(f.shape[0] * f.shape[1])
            faces.append({"n": len(fs), "max_area": round(area, 4)})
        res["faces"] = faces
    except DeepError as e:
        res["faces_error"] = str(e)
    except Exception as e:                                              # thiếu onnxruntime / lỗi model
        res["faces_error"] = f"không chạy được YuNet: {e}"
    if src["kind"] == "video" and src.get("has_audio"):
        res["speech"] = speech_info(src["path"], dur)
    else:
        res["speech"] = {"speech_ratio": 0.0, "segments": []}
    _save(src.get("fp", ""), "scan", res)
    return res


def classify(scan: dict) -> dict:
    """Vai trò + thẻ (giống cách người dựng phân loại tư liệu)."""
    faces = scan.get("faces") or []
    with_face = sum(1 for f in faces if f["n"] > 0)
    big_face = sum(1 for f in faces if f["max_area"] >= 0.008)
    people = int(np.median([f["n"] for f in faces])) if faces else 0
    sr = (scan.get("speech") or {}).get("speech_ratio") or 0.0
    talking = sr >= 0.25
    a_roll = bool(faces) and big_face >= max(1, len(faces) // 2 + (len(faces) % 2)) and (talking or big_face == len(faces))
    tags = ["A-roll" if a_roll else "B-roll"]
    if talking:
        tags.append("Thoại")
    if scan.get("slowmo"):
        tags.append(f"{int(round(scan['fps']))}p slow-mo")
    if people:
        tags.append(f"{people} người")
    t = scan.get("tilt")
    tilted = t is not None and 1.0 <= abs(t) <= 8 and scan.get("tilt_conf", 0) >= 0.3
    if tilted:
        tags.append(f"nghiêng {t:+.1f}°")
    for k in ("res", "orient", "camera"):
        if scan.get(k):
            tags.append(scan[k])
    return {"role": "A-roll" if a_roll else "B-roll", "talking": talking, "speech_ratio": sr, "people": people,
            "faces_frames": with_face, "tilt": t if tilted else None,
            "tags": tags}


# ============================================================================ chất lượng 0–100 + dải theo thời gian
def quality(analysis: dict | None) -> dict:
    if not analysis or analysis.get("kind") not in ("video", "image"):
        return {"score": None, "bar": [], "usable_s": None}
    segs = analysis.get("segments") or []
    score = int(round(100 * (np.mean(sorted([g["score"] for g in segs])[-3:]) if segs else 0)))
    bar, usable = [], None
    cv = analysis.get("curves")
    if analysis["kind"] == "video" and cv and segs:
        dur = float(analysis.get("duration") or 0)
        nb = max(1, min(40, int(dur)))
        for i in range(nb):
            t0, t1 = dur * i / nb, dur * (i + 1) / nb
            ov = [g["score"] for g in segs if g["start"] < t1 and g["end"] > t0]
            bar.append(round(float(max(ov)) if ov else 0.0, 2))
        usable = round(sum(1 for b in bar if b >= 0.5) * dur / nb, 1)
    return {"score": score, "bar": bar, "usable_s": usable}


# ============================================================================ nhóm take
def group_takes(items: list, sig_thr: float = 0.06, gap_s: float = 120.0) -> list:
    """items: [{"id", "created"(ISO), "duration", "sig"(list), "score"}] -> danh sách nhóm (>=2 take) [{ids, best}].
    Take liền nhau = quay cách nhau ngắn VÀ hình gần giống."""
    def ts(x):
        c = x.get("created")
        if not c:
            return None
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", c)
        return None if not m else time.mktime(tuple(int(v) for v in m.groups()) + (0, 0, -1))
    seq = sorted((x for x in items if ts(x) is not None), key=ts)
    groups, cur = [], []
    for x in seq:
        if cur:
            prev = cur[-1]
            close = ts(x) - (ts(prev) + float(prev.get("duration") or 0)) <= gap_s
            sim = (prev.get("sig") and x.get("sig") and len(prev["sig"]) == len(x["sig"])
                   and float(np.mean(np.abs(np.array(prev["sig"]) - np.array(x["sig"])))) < sig_thr)
            if close and sim:
                cur.append(x)
                continue
            if len(cur) >= 2:
                groups.append(cur)
        cur = [x]
    if len(cur) >= 2:
        groups.append(cur)
    return [{"ids": [x["id"] for x in g], "best": max(g, key=lambda x: x.get("score") or 0)["id"]} for g in groups]


# ============================================================================ đọc hiểu bằng Qwen3-VL (Ollama)
VL_PROMPT = (
    "Bạn là trợ lý dựng phim. Đây là {n} khung hình lấy từ CÙNG MỘT clip video ({dur:.1f} giây). "
    "Hãy mô tả nội dung clip bằng TIẾNG VIỆT, chính xác, không bịa. Trả về JSON đúng các khóa:\n"
    '{{"mo_ta": "1-2 câu mô tả cảnh", "chu_the": ["người/vật chính"], "hanh_dong": "đang làm gì", '
    '"boi_canh": "ở đâu, trong nhà/ngoài trời, ánh sáng", "chu_tren_hinh": "chữ / logo đọc được, rỗng nếu không có", '
    '"so_nguoi": 0, "goc_may": "toàn/trung/cận/flycam/POV…", "cam_xuc": "không khí cảnh", '
    '"tags": ["5-10 từ khóa ngắn tiếng Việt"]}}')


def ollama_check(url: str | None = None, timeout: float = 4.0) -> dict:
    st = settings()
    url = (url or st["ollama_url"]).rstrip("/")
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=timeout) as r:
            models = [m["name"] for m in json.loads(r.read()).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "url": url, "error": f"Không kết nối được Ollama tại {url}: {e}"}
    want = st["vl_model"]
    return {"ok": want in models or any(m.split(":")[0] == want.split(":")[0] for m in models), "url": url,
            "models": models, "model": want,
            "error": None if models else "Ollama chạy nhưng chưa có model nào"}


def _jpeg(path: str, t: float, height: int = 448) -> bytes:
    p = run([find_binary("ffmpeg"), "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1", "-vf",
             f"scale=-2:{height}:flags=area", "-pix_fmt", "yuvj420p", "-q:v", "4", "-f", "image2pipe", "-vcodec",
             "mjpeg", "-"], check=False)
    return p.stdout or b""


def clean_text(v) -> str:
    """Chuỗi hiển thị: danh sách -> 'a, b'; chuỗi dạng "['a', 'b']" (bản lưu đệm cũ) -> 'a, b'."""
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x).strip() for x in v if str(x).strip())
    s = str(v or "").strip()
    if s.startswith("[") and s.endswith("]"):
        import ast
        try:
            x = ast.literal_eval(s)
            if isinstance(x, (list, tuple)):
                return ", ".join(str(i).strip() for i in x if str(i).strip())
        except (ValueError, SyntaxError):
            pass
    return s


def _parse_vl_json(txt: str) -> dict:
    """JSON của model; bị cắt cụt / lẫn chữ thì lấy từng trường bằng biểu thức (không trả về JSON thô làm mô tả)."""
    try:
        j = json.loads(txt)
        if isinstance(j, dict):
            return j
    except ValueError:
        pass
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except ValueError:
            pass
    out = {}
    for k in ("mo_ta", "hanh_dong", "boi_canh", "chu_tren_hinh", "goc_may", "cam_xuc"):
        mm = re.search(rf'"{k}"\s*:\s*"((?:[^"\\]|\\.)*)"', txt)
        if mm:
            out[k] = mm.group(1).replace('\\"', '"')
    for k in ("chu_the", "tags"):
        mm = re.search(rf'"{k}"\s*:\s*\[(.*?)\]', txt, re.S)
        if mm:
            out[k] = re.findall(r'"((?:[^"\\]|\\.)*)"', mm.group(1))
    mm = re.search(r'"so_nguoi"\s*:\s*(\d+)', txt)
    if mm:
        out["so_nguoi"] = int(mm.group(1))
    if not out and not txt.lstrip().startswith("{"):
        out["mo_ta"] = txt[:400]
    return out


def describe_source(src: dict, cancel=None, use_cache: bool = True, frames: int | None = None, progress=None) -> dict:
    """Mô tả nội dung 1 nguồn bằng Qwen3-VL (Ollama, chạy trên máy). Lưu đệm theo vân tay.
    Số khung / cỡ ảnh lấy từ cấu hình quick_edit.vl_frames (mặc định 3) / vl_height (mặc định 448)."""
    hit = _load(src.get("fp", ""), "vl") if use_cache else None
    if hit is not None:
        return hit
    from .. import gpu_guard as G
    with G.slot("vl", need_mb=0 if ollama_loaded() else None, cancel=cancel, progress=progress):  # hàng đợi GPU
        return _describe_uncached(src, frames, use_cache)


def ollama_loaded() -> bool:
    """Model VL đã nằm trong VRAM chưa (API /api/ps của Ollama) — đã nạp thì không cần chờ thêm VRAM."""
    st = settings()
    try:
        with urllib.request.urlopen(f"{st['ollama_url']}/api/ps", timeout=4) as r:
            names = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return any(n == st["vl_model"] or n.split(":")[0] == st["vl_model"].split(":")[0] for n in names)


def _describe_uncached(src: dict, frames: int | None = None, use_cache: bool = True) -> dict:
    from ..license import require                # bản cài hết dùng thử: khóa AI (Qwen3-VL)
    require("ai")
    st = settings()
    dur = float(src.get("duration") or 0)
    nf = max(1, min(4, int(frames or st.get("vl_frames", 3))))
    fr = {1: (0.5,), 2: (0.3, 0.7), 3: (0.15, 0.5, 0.85), 4: (0.12, 0.38, 0.62, 0.88)}[nf]
    times = [0.0] if src["kind"] == "image" else [dur * f for f in fr]
    imgs = [b for b in (_jpeg(src["path"], t, int(st.get("vl_height", 448))) for t in times) if b]
    if not imgs:
        raise DeepError(f"{src['name']}: không lấy được khung hình")
    body = {"model": st["vl_model"], "stream": False, "format": "json", "keep_alive": "10m",
            "prompt": VL_PROMPT.format(n=len(imgs), dur=dur),
            "images": [base64.b64encode(b).decode() for b in imgs],
            "options": {"temperature": 0.2, "num_predict": 700}}
    req = urllib.request.Request(f"{st['ollama_url']}/api/generate", json.dumps(body).encode("utf-8"),
                                 {"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=st["vl_timeout"]) as r:
            d = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise DeepError(f"Ollama lỗi / quá thời gian ({st['ollama_url']}, {st['vl_model']}): {e}") from e
    txt = (d.get("response") or "").strip()
    j = _parse_vl_json(txt)
    def lst(v):
        return [str(x).strip() for x in (v if isinstance(v, list) else [v] if v else []) if str(x).strip()][:12]
    out = {"version": VL_VERSION, "model": st["vl_model"], "seconds": round(time.time() - t0, 1),
           "mo_ta": clean_text(j.get("mo_ta"))[:600], "chu_the": lst(j.get("chu_the")),
           "hanh_dong": clean_text(j.get("hanh_dong"))[:200], "boi_canh": clean_text(j.get("boi_canh"))[:200],
           "chu_tren_hinh": clean_text(j.get("chu_tren_hinh"))[:200],
           "so_nguoi": int(j.get("so_nguoi") or 0) if str(j.get("so_nguoi") or "0").strip().isdigit() else 0,
           "goc_may": clean_text(j.get("goc_may"))[:60], "cam_xuc": clean_text(j.get("cam_xuc"))[:80],
           "tags": lst(j.get("tags"))}
    if not out["mo_ta"]:
        raise DeepError(f"{src['name']}: model không trả mô tả")
    if use_cache:
        _save(src.get("fp", ""), "vl", out)
    return out


def transcript_of(src: dict, speech: dict) -> str:
    """Lời thoại (Whisper của KLACUT, có lưu đệm). Chỉ chạy khi clip có tiếng nói."""
    if not (speech or {}).get("segments"):
        return ""
    from ..transcribe import transcribe_range
    words = transcribe_range(src["path"], 0.0, float(src.get("duration") or 0))
    return " ".join(w["w"] for w in words).strip()


# ============================================================================ tìm kiếm theo câu chữ
def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", str(s or "").lower())


def _words(s: str) -> list:
    return [w for w in re.split(r"[^\w]+", s) if w]


def search(content: dict, sources: list, query: str, limit: int = 30) -> list:
    """Tìm nguồn theo mô tả / tag / chữ trên hình / lời thoại / ghi chú / tên file.
    So khớp NGUYÊN TỪ. Câu có dấu -> so khớp có dấu (áo đỏ ≠ áo đó); câu gõ không dấu -> so khớp không dấu.
    Ưu tiên nguồn khớp ĐỦ mọi từ và khớp cả cụm."""
    accented = fold(query) != _norm(query)
    conv = _norm if accented else fold
    q = [w for w in _words(conv(query)) if len(w) >= 2 or w.isdigit()]
    if not q:
        return []
    phrase = " ".join(q)
    fields = {"mo_ta": 3.0, "tags": 3.0, "chu_the": 2.5, "hanh_dong": 2.0, "boi_canh": 2.0, "chu_tren_hinh": 2.5,
              "transcript": 1.5, "tags_scan": 1.0, "name": 0.5, "note": 3.0}
    res = []
    for s in sources:
        c = content.get(s["id"]) or {}
        score, hits = 0.0, set()
        for k, wgt in fields.items():
            v = s["name"] if k == "name" else c.get(k)
            if isinstance(v, list):
                v = " ".join(map(str, v))
            v = conv(v or "")
            if not v:
                continue
            ws = set(_words(v))
            found = [w for w in q if w in ws]
            if found:
                score += wgt * len(found)
                hits.update(found)
                if len(q) > 1 and phrase in " ".join(_words(v)):
                    score += wgt * 2                                    # khớp nguyên cụm
        if not hits:
            continue
        cover = len(hits) / len(q)
        if len(q) > 1 and cover < 1.0:
            score *= 0.25 * cover                                       # thiếu từ: xếp sau, vẫn hiện
        res.append({"id": s["id"], "name": s["name"], "score": round(score, 2), "matched": sorted(hits),
                    "full": cover >= 1.0, "mo_ta": c.get("mo_ta", "")})
    res.sort(key=lambda r: (not r["full"], -r["score"]))
    return res[:limit]


# ============================================================================ nhận xét tổng hợp
def insights(sources: list, content: dict, groups: list) -> list:
    vids = [s for s in sources if s["kind"] == "video" and s["status"] == "ok"]
    out = []
    no_desc = [s for s in vids if not (content.get(s["id"]) or {}).get("mo_ta")]
    if no_desc:
        out.append(("info", f"{len(no_desc)} clip chưa có mô tả AI — bấm 'Đọc hiểu bằng AI' (Qwen3-VL trên máy)."))
    shaky = [s for s in vids if "rung" in ((content.get(s["id"]) or {}).get("flags") or [])]
    slow = [s for s in shaky if (content.get(s["id"]) or {}).get("slowmo")]
    if slow:
        out.append(("info", f"{len(slow)} clip 50/60p hơi rung nhưng dùng được khi làm chậm ≤50%."))
    tilt = [s for s in vids if (content.get(s["id"]) or {}).get("tilt") is not None]
    if tilt:
        out.append(("warn", f"{len(tilt)} clip bị nghiêng — gợi ý xoay: " + ", ".join(
            f"{s['name']} {content[s['id']]['tilt']:+.1f}°" for s in tilt[:4]) + ("…" if len(tilt) > 4 else "")))
    if groups:
        out.append(("info", f"{len(groups)} nhóm take quay liền nhau — khi dựng mỗi nhóm lấy 1 take tốt nhất."))
    talk = [s for s in vids if (content.get(s["id"]) or {}).get("talking")]
    if talk:
        no_tr = [s for s in talk if not (content.get(s["id"]) or {}).get("transcript")]
        out.append(("info", f"{len(talk)} clip có lời nói" + (f", {len(no_tr)} chưa chép lời." if no_tr else ".")))
    sc = [(content.get(s["id"]) or {}).get("score") for s in vids]
    sc = [x for x in sc if x is not None]
    if sc:
        us = sum((content.get(s["id"]) or {}).get("usable_s") or 0 for s in vids)
        tot = sum(float(s.get("duration") or 0) for s in vids)
        out.append(("ok", f"Chất lượng trung bình {np.mean(sc):.0f}/100 · {us / 60:.0f}:{us % 60:02.0f} hình dùng được "
                          f"/ {tot / 60:.0f}:{tot % 60:02.0f}."))
    return out


# ============================================================================ điều phối (dùng chung GUI / lệnh)
CONTENT_KEEP = ("mo_ta", "chu_the", "hanh_dong", "boi_canh", "chu_tren_hinh", "so_nguoi", "goc_may", "cam_xuc", "tags",
                "vl_model", "transcript", "note", "edited")


def merge_scan(old: dict | None, scan: dict, analysis: dict | None) -> dict:
    """Bản ghi nội dung 1 nguồn = quét nhanh + phân loại + chất lượng; GIỮ phần đọc hiểu / ghi chú đã có."""
    c = {k: v for k, v in (old or {}).items() if k in CONTENT_KEEP}
    cl = classify(scan)
    q = quality(analysis)
    flags = sorted({b for g in (analysis or {}).get("segments", []) for b in g.get("bad", [])})
    c.update(role_scan=cl["role"], talking=cl["talking"], speech_ratio=cl["speech_ratio"], people=cl["people"],
             tilt=cl["tilt"], tags_scan=cl["tags"], camera=scan.get("camera"), created=scan.get("created"),
             fps=scan.get("fps"), slowmo=scan.get("slowmo"), slowmo_max=scan.get("slowmo_max"), res=scan.get("res"),
             orient=scan.get("orient"), score=q["score"], bar=q["bar"], usable_s=q["usable_s"], flags=flags,
             speech=(scan.get("speech") or {}).get("segments", [])[:200],
             faces_error=scan.get("faces_error"), scanned=True)
    c["role"], c["role_why"] = refine_role(c) if c.get("mo_ta") else (cl["role"], "theo khuôn mặt / lời nói")
    return c


def scan_all(state: dict, progress=None, cancel=None) -> tuple[dict, list, list]:
    """Quét nhanh mọi video / ảnh dùng được. Trả về (content mới, nhóm take, lỗi). Không sửa state."""
    from . import analyze as AN
    srcs = [s for s in state["sources"] if s["status"] == "ok" and s["kind"] in ("video", "image")]
    an, errs = AN.analyze_all(srcs, progress=(lambda i, n, nm: progress(i / max(n, 1) * 0.5,
                                                                        f"Đo chất lượng {i + 1}/{n}: {nm}" if nm
                                                                        else "Tổng hợp…")) if progress else None,
                              cancelled=cancel)
    content = {k: dict(v) for k, v in (state.get("content") or {}).items()}
    items = []
    for i, s in enumerate(srcs):
        if cancel and cancel():
            break
        if progress:
            progress(0.5 + 0.5 * i / max(len(srcs), 1), f"Quét chuyên sâu {i + 1}/{len(srcs)}: {s['name']}")
        try:
            sc = scan_source(s, an.get(s["id"]))
        except Exception as e:                                          # 1 file lỗi không làm hỏng cả lô
            errs.append({"id": s["id"], "name": s["name"], "error": str(e)[:300]})
            continue
        content[s["id"]] = merge_scan(content.get(s["id"]), sc, an.get(s["id"]))
        segs = (an.get(s["id"]) or {}).get("segments") or []
        sig = list(np.mean([g["sig"] for g in segs], axis=0)) if segs else None
        items.append({"id": s["id"], "created": content[s["id"]].get("created"), "duration": s.get("duration"),
                      "sig": sig, "score": content[s["id"]].get("score")})
    groups = group_takes(items)
    for g in groups:
        for sid in g["ids"]:
            content[sid]["take_group"] = groups.index(g) + 1
            content[sid]["best_take"] = sid == g["best"]
    grouped = {sid for g in groups for sid in g["ids"]}
    for sid in content:
        if sid not in grouped:
            content[sid].pop("take_group", None)
            content[sid].pop("best_take", None)
    if progress:
        progress(1.0, "Xong quét nhanh")
    return content, groups, errs


def ollama_unload() -> None:
    """Giải phóng VRAM của model VL (để Whisper chạy nhanh trên card 8 GB). Lỗi thì bỏ qua có báo."""
    st = settings()
    body = json.dumps({"model": st["vl_model"], "keep_alive": 0}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(f"{st['ollama_url']}/api/generate", body,
                                                      {"Content-Type": "application/json"}), timeout=15).read()
    except (urllib.error.URLError, OSError) as e:
        print(f"[KLACUT] Không giải phóng được model Ollama: {e}", flush=True)


A_ROLL_HINTS = ("nói chuyện", "giới thiệu", "nhìn vào máy quay", "nhìn vào camera", "nhìn thẳng", "trò chuyện",
                "chào", "phỏng vấn", "hướng dẫn", "trình bày", "nói vào", "selfie", "review")
B_ROLL_HINTS = ("toàn cảnh", "flycam", "trận", "thi đấu", "đường phố", "khung cảnh", "cận cảnh sản phẩm", "bãi xe")


def refine_role(c: dict) -> tuple[str, str]:
    """Vai trò sau khi có mô tả AI: kết hợp khuôn mặt + lời nói + nội dung mô tả. Trả về (vai trò, lý do)."""
    txt = fold(" ".join(str(c.get(k) or "") for k in ("mo_ta", "hanh_dong", "goc_may")))
    a = [h for h in A_ROLL_HINTS if fold(h) in txt]
    b = [h for h in B_ROLL_HINTS if fold(h) in txt]
    base = c.get("role_scan") or c.get("role") or "B-roll"
    if c.get("talking") and a and (c.get("people") or c.get("so_nguoi")) and len(a) >= len(b):
        return "A-roll", f"có lời nói + mô tả '{a[0]}'"
    if b and not a and base == "A-roll" and not c.get("talking"):
        return "B-roll", f"mô tả '{b[0]}'"
    return base, "theo khuôn mặt / lời nói"


def understand_one(src: dict, content: dict, do_transcript: bool = True, do_vl: bool = True,
                   frames: int | None = None, progress=None, cancel=None) -> dict:
    """Đọc hiểu 1 nguồn: Qwen3-VL (nếu chưa có / không bị người dùng sửa) + lời thoại (nếu có tiếng nói).
    Nên chạy 2 lượt: lượt 1 do_vl cho mọi clip, giải phóng model, lượt 2 do_transcript (tránh tràn VRAM 8 GB)."""
    c = dict(content.get(src["id"]) or {})
    if do_vl and not c.get("mo_ta") and not c.get("edited"):
        d = describe_source(src, frames=frames, progress=progress, cancel=cancel)
        c.update({k: d[k] for k in ("mo_ta", "chu_the", "hanh_dong", "boi_canh", "chu_tren_hinh", "so_nguoi",
                                    "goc_may", "cam_xuc", "tags")}, vl_model=d["model"], vl_seconds=d.get("seconds"))
        c.setdefault("role_scan", c.get("role"))
        c["role"], c["role_why"] = refine_role(c)
    if do_transcript and c.get("talking") and not c.get("transcript"):
        from .. import gpu_guard as G
        with G.slot("whisper", progress=progress, cancel=cancel):          # hàng đợi GPU (Mốc 3)
            c["transcript"] = transcript_of(src, {"segments": c.get("speech") or [[0, 1]]})[:4000]
    return c
