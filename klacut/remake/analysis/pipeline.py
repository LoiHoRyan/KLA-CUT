"""Phân tích video bằng AI chạy trên máy (Phase 2) — điều phối các bước, bộ nhớ đệm, đo tốc độ/VRAM.

Thứ tự (KHÔNG chạy 2 việc GPU cùng lúc):
  probe -> điểm cắt cảnh -> im lặng/có tiếng -> Whisper (GPU, giải phóng xong mới sang) -> YOLOX (GPU, giới hạn VRAM)
  + bám vùng (CPU) + chuyển động (CPU) -> kế hoạch remake từng cảnh.
Video gốc chỉ được ĐỌC. Kết quả ghi vào thư mục phiên bản riêng: versions/<vid>/analysis/.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from .. import sysinfo
from . import media_io, models, planner, speech
from .detector import COCO_VI, PRODUCT_LIKE
from .tracking import IoUTracker, camera_shift, track_roi

SCHEMA = "klacut.remake.analysis/1"
PIPELINE_VERSION = "2.2"
DEFAULTS = {"sample_fps": 4.0, "det_conf": 0.35, "nms": 0.45, "scene_threshold": 0.32, "min_scene": 0.6,
            "max_scene": 15.0, "use_gpu": True, "asr": True, "detect": True, "vram_limit_mb": 1536,
            "long_side": 640, "language": None, "whisper_model": None, "no_cache": False,
            "asr_prompt": None}
WEIGHTS = {"probe": 0.02, "cuts": 0.10, "audio": 0.04, "asr": 0.36, "vision": 0.43, "plan": 0.05}


class Cancelled(Exception):
    pass


def _atomic_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


class VramMonitor:
    """Đo VRAM theo tổng đã dùng của GPU (Windows WDDM không cho số theo tiến trình) -> peak - baseline."""

    def __init__(self, interval: float = 0.5):
        self.interval, self.samples, self._stop = interval, [], threading.Event()
        g = sysinfo.gpu_info()
        self.gpu = g
        self.baseline = g["used_mb"] if g else None
        self.stage = "init"
        self.by_stage: dict[str, int] = {}
        self._th = threading.Thread(target=self._loop, daemon=True) if g else None
        if self._th:
            self._th.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            g = sysinfo.gpu_info()
            if g:
                self.samples.append(g["used_mb"])
                self.by_stage[self.stage] = max(self.by_stage.get(self.stage, 0), g["used_mb"])

    def free_mb(self) -> int | None:
        g = sysinfo.gpu_info()
        return g["free_mb"] if g else None

    def stop(self) -> dict:
        self._stop.set()
        if self._th:
            self._th.join(timeout=3)
        if not self.gpu:
            return {"available": False, "note": "Không có GPU NVIDIA / nvidia-smi — không đo VRAM"}
        peak = max(self.samples) if self.samples else self.baseline
        return {"available": True, "gpu": self.gpu["name"], "total_mb": self.gpu["total_mb"],
                "baseline_used_mb": self.baseline, "peak_used_mb": peak, "peak_delta_mb": peak - self.baseline,
                "by_stage_delta_mb": {k: v - self.baseline for k, v in self.by_stage.items()},
                "samples": len(self.samples),
                "note": "Đo bằng nvidia-smi theo TỔNG VRAM đã dùng của card (gồm cả ứng dụng khác đang chạy)"}


def _gray(bgr: np.ndarray, long_side: int) -> np.ndarray:
    g = (bgr[..., 0] * 0.114 + bgr[..., 1] * 0.587 + bgr[..., 2] * 0.299).astype(np.uint8)
    h, w = g.shape
    s = long_side / max(h, w)
    if s >= 1:
        return g
    from PIL import Image
    return np.asarray(Image.fromarray(g).resize((max(1, int(w * s)), max(1, int(h * s))), Image.BILINEAR))


def _save_jpg(bgr: np.ndarray, path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(bgr[..., ::-1]).save(path, quality=85)


def run(src: str, out_dir: Path, cache_dir: Path, *, src_sha: str, params: dict | None = None,
        rois: list[dict] | None = None, force_scene: str | None = None, report=None, cancelled=None) -> dict:
    """Chạy toàn bộ phân tích. Trả về dict tóm tắt (manifest + scenes rút gọn). Ném Cancelled khi bị hủy."""
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in (params or {}).items() if k in DEFAULTS and v is not None})
    from ...util import load_config
    ucfg = load_config()
    cfg["language"] = cfg["language"] or ucfg.get("whisper_language") or "vi"
    cfg["whisper_model"] = cfg["whisper_model"] or ucfg.get("whisper_model") or "large-v3-turbo"
    rois = list(rois or [])
    out = Path(out_dir) / "analysis"
    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    report = report or (lambda p, m="": None)
    cancelled = cancelled or (lambda: False)
    done = [0.0]
    stages: dict[str, dict] = {}
    t_all = time.perf_counter()
    mon = VramMonitor()

    def prog(stage, frac, msg=""):
        report(min(0.99, done[0] + WEIGHTS[stage] * max(0.0, min(1.0, frac))), msg)

    def finish(stage, **info):
        done[0] += WEIGHTS[stage]
        stages[stage] = {**stages.get(stage, {}), **info}
        report(min(0.99, done[0]), info.get("msg", ""))

    def check():
        if cancelled():
            raise Cancelled()

    def cached(name, key):
        if cfg["no_cache"]:                          # đo tốc độ thật: không đọc bộ đệm (vẫn ghi)
            return None
        f = cache_dir / f"{name}_{key}.json"
        if f.exists():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def store(name, key, obj):
        try:
            _atomic_json(cache_dir / f"{name}_{key}.json", obj)
        except Exception:
            pass

    try:
        # ---------------- 1. thông số
        mon.stage = "probe"
        t = time.perf_counter()
        prog("probe", 0, "Đọc thông số video")
        info = media_io.probe(src)
        dur = float(info["duration"])
        DW, DH = info["video"]["display_width"], info["video"]["display_height"]
        finish("probe", status="ok", seconds=round(time.perf_counter() - t, 3), msg="Đã đọc thông số")
        check()
        # ---------------- 2. điểm cắt cảnh
        mon.stage = "cuts"
        t = time.perf_counter()
        prog("cuts", 0, "Dò điểm cắt cảnh")
        k = _key(src_sha, "cuts", cfg["scene_threshold"], PIPELINE_VERSION)
        cuts = cached("cuts", k)
        hit = cuts is not None
        if not hit:
            cuts = media_io.scene_cuts(src, cfg["scene_threshold"], stop=cancelled)
            check()
            store("cuts", k, cuts)
        finish("cuts", status="ok", seconds=round(time.perf_counter() - t, 3), cached=hit, count=len(cuts),
               method="FFmpeg scene score (ảnh 192px)", msg=f"{len(cuts)} điểm cắt")
        # ---------------- 3. im lặng / có tiếng
        mon.stage = "audio"
        t = time.perf_counter()
        if info["audio"]:
            prog("audio", 0, "Dò khoảng im lặng")
            k = _key(src_sha, "audio", PIPELINE_VERSION)
            audio = cached("audio", k)
            hit = audio is not None
            if not hit:
                audio = speech.audio_segments(src, dur)
                store("audio", k, audio)
            finish("audio", status="ok", seconds=round(time.perf_counter() - t, 3), cached=hit,
                   method="FFmpeg silencedetect -35 dB (năng lượng, không phân biệt nhạc/lời)")
        else:
            audio = []
            finish("audio", status="not_run", reason="Video không có âm thanh")
        check()
        scenes = planner.build_scenes(dur, cuts, audio, cfg["min_scene"], cfg["max_scene"])
        # ---------------- 4. nhận dạng lời nói
        mon.stage = "asr"
        t = time.perf_counter()
        transcript = {"status": "not_run", "reason": "Đã tắt", "segments": []}
        if cfg["asr"] and info["audio"]:
            prog("asr", 0, f"Nhận dạng lời nói ({cfg['whisper_model']})")
            k = _key(src_sha, "asr", cfg["whisper_model"], cfg["language"], PIPELINE_VERSION,
                     *([cfg["asr_prompt"]] if cfg["asr_prompt"] else []))
            tr = cached("asr", k)
            if tr is not None:
                transcript = {**tr, "cached": True}
            else:
                try:
                    transcript = speech.transcribe(src, dur, cfg["language"], cfg["whisper_model"], cfg["use_gpu"],
                                                   mon.free_mb(), report=lambda f: prog("asr", f, "Nhận dạng lời nói"),
                                                   cancelled=cancelled, initial_prompt=cfg["asr_prompt"])
                except InterruptedError:
                    raise Cancelled()
                if transcript.get("status") == "ok":
                    store("asr", k, transcript)
        elif not info["audio"]:
            transcript = {"status": "not_run", "reason": "Video không có âm thanh", "segments": []}
        words = [w for s in transcript.get("segments", []) for w in s.get("words", [])]
        finish("asr", status=transcript.get("status"), reason=transcript.get("reason", ""),
               seconds=round(time.perf_counter() - t, 3), cached=bool(transcript.get("cached")),
               device=transcript.get("device"), model=transcript.get("model"), msg="Xong nhận dạng lời nói")
        check()
        # ---------------- 5. người / vật thể / bám vùng / chuyển động (từng cảnh)
        mon.stage = "vision"
        t = time.perf_counter()
        mstat = models.verify() if cfg["detect"] else {"ok": False, "reason": "Đã tắt"}
        model_sha = models.YOLOX_S["sha256"] if mstat["ok"] else None
        detector = None
        det_stats = None
        vision: dict[str, dict] = {}
        n_sc = len(scenes)
        seeds: dict[str, list[dict]] = {sc["id"]: [] for sc in scenes}
        for r in rois:                                # vùng khoanh tay -> cảnh chứa thời điểm khoanh
            rt = float(r["t"])
            sc = next((x for x in scenes if x["start"] <= rt < x["end"]), scenes[-1] if rt >= scenes[-1]["start"] else None)
            if sc:
                seeds[sc["id"]].append({k: r[k] for k in ("id", "label", "t", "box_norm") if k in r})
        # thứ tự xử lý: cảnh có vùng khoanh trước, rồi lan dần sang các đoạn kề CÙNG cảnh quay (chuyển tiếp vị trí)
        order, pending = [], [sc for sc in scenes if seeds[sc["id"]]]
        idx = {sc["id"]: i for i, sc in enumerate(scenes)}
        while pending:
            sc = pending.pop(0)
            if sc not in order:
                order.append(sc)
        rest = [sc for sc in scenes if sc not in order]
        done_n = 0

        def process(sc):
            nonlocal detector, done_n
            i = idx[sc["id"]]
            sc_rois = seeds[sc["id"]]
            vk = _key(src_sha, "vision", sc["start"], sc["end"], cfg["sample_fps"], cfg["det_conf"], cfg["nms"],
                      cfg["long_side"], model_sha, sc_rois, PIPELINE_VERSION)
            v = None if force_scene == sc["id"] else cached("vision", vk)
            if v is not None:
                v["cached"] = True
                for kf in v["keyframes"]:            # ảnh khóa nằm trong cache -> chép sang phiên bản mới
                    srcj = cache_dir / "keyframes" / f"{vk}_{Path(kf['path']).name}"
                    if srcj.exists():
                        shutil.copy2(srcj, out / kf["path"])
                done_n += 1
                prog("vision", done_n / n_sc, f"Cảnh {i + 1}/{n_sc} (dùng lại kết quả đã lưu)")
            else:
                if detector is None and mstat["ok"]:
                    from .detector import Detector
                    detector = Detector(mstat["path"], prefer_gpu=cfg["use_gpu"], vram_limit_mb=int(cfg["vram_limit_mb"]))
                base = done_n
                v = _scene_vision(src, info, sc, cfg, detector, sc_rois, out, DW, DH,
                                  lambda f, m="": prog("vision", (base + f) / n_sc, m), check, i, n_sc)
                v["cached"] = False
                (cache_dir / "keyframes").mkdir(exist_ok=True)
                for kf in v["keyframes"]:
                    shutil.copy2(out / kf["path"], cache_dir / "keyframes" / f"{vk}_{Path(kf['path']).name}")
                store("vision", vk, v)
                done_n += 1
            vision[sc["id"]] = v
            # chuyển vị trí vùng sang đoạn kề cùng cảnh quay (chỉ khi mép đoạn còn bám được)
            for nb_i, edge in ((i + 1, -1), (i - 1, 0)):
                if not (0 <= nb_i < n_sc) or scenes[nb_i]["shot"] != sc["shot"] or scenes[nb_i]["id"] in vision:
                    continue
                nb = scenes[nb_i]
                for rt in v["roi_tracks"]:
                    if not rt["points"] or any(x["id"] == rt["id"] for x in seeds[nb["id"]]):
                        continue
                    p = rt["points"][edge]
                    if p.get("state") != "tracked":
                        continue
                    b = p["box"]
                    seeds[nb["id"]].append({"id": rt["id"], "label": rt["label"], "t": nb["start"] if edge == -1
                                            else max(nb["start"], nb["end"] - 1e-3),
                                            "box_norm": [round(b[0] / DW, 4), round(b[1] / DH, 4), round(b[2] / DW, 4),
                                                         round(b[3] / DH, 4)], "propagated_from": sc["id"]})
                if seeds[nb["id"]]:
                    queue.append(nb)

        queue = list(order)
        while queue:
            sc = queue.pop(0)
            if sc["id"] not in vision:
                process(sc)
        for sc in rest:
            if sc["id"] not in vision:
                process(sc)
                while queue:
                    q = queue.pop(0)
                    if q["id"] not in vision:
                        process(q)
        if detector is not None:
            det_stats = detector.stats()
            detector.close()
        det_status = "ok" if mstat["ok"] else "not_run"
        finish("vision", status=det_status, reason=mstat.get("reason", ""), seconds=round(time.perf_counter() - t, 3),
               detector=det_stats, model=models.YOLOX_S["id"] if mstat["ok"] else None,
               roi_tracking="NCC template matching (CPU)" if rois else "không có vùng khoanh tay",
               msg="Xong phân tích hình")
        check()
        # ---------------- 6. kế hoạch remake từng cảnh
        mon.stage = "plan"
        t = time.perf_counter()
        plan_scenes, all_dets, all_tracks, all_motion = [], [], [], []
        for sc in scenes:
            v = vision[sc["id"]]
            sw = [w for w in words if sc["start"] <= (w["s"] + w["e"]) / 2 < sc["end"]]
            segs = [s for s in transcript.get("segments", []) if s["end"] > sc["start"] and s["start"] < sc["end"]]
            au = [{"start": max(a["start"], sc["start"]), "end": min(a["end"], sc["end"]), "type": a["type"]}
                  for a in audio if a["end"] > sc["start"] and a["start"] < sc["end"]]
            pl = planner.analyze_scene(sc, v["tracks"], v["roi_tracks"], v["camera"], DW, DH, v["frames"], words, au)
            persons = [tr for tr in v["tracks"] if tr["label"] == "person"]
            prods = [tr for tr in v["tracks"] if tr.get("product_like")]
            item = {**sc, "keyframes": v["keyframes"], "sampled_frames": v["frames"],
                    "transcript": {"text": " ".join(w["w"] for w in sw).strip(), "words": sw,
                                   "segments": [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in segs],
                                   "status": transcript.get("status")},
                    "audio_segments": au,
                    "speech_seconds": round(sum(a["end"] - a["start"] for a in au if a["type"] == "sound"), 3),
                    "persons": [_track_summary(tr) for tr in persons if tr["id"] in pl["solid_person_tracks"]],
                    "products": [_track_summary(tr) for tr in prods if tr["id"] in pl["solid_product_tracks"]]
                    + [_track_summary(tr) for tr in v["roi_tracks"]],
                    "other_objects": sorted({tr["label"] for tr in v["tracks"]
                                             if tr["label"] != "person" and not tr.get("product_like")}),
                    "segmentation_prep": {"status": "not_run",
                                          "note": "Đã chuẩn bị prompt hộp (box) cho mô hình phân vùng ở Phase 4",
                                          "box_prompts": _box_prompts(v)},
                    **pl, "vision_cached": v.get("cached", False)}
            plan_scenes.append(item)
            all_dets.append({"scene": sc["id"], "frames": v["detections"]})
            all_tracks.append({"scene": sc["id"], "tracks": v["tracks"], "roi_tracks": v["roi_tracks"]})
            all_motion.append({"scene": sc["id"], "camera": v["camera"], **pl["motion"]})
        finish("plan", status="ok", seconds=round(time.perf_counter() - t, 3), method="heuristic", msg="Lập kế hoạch")
    finally:
        vram = mon.stop()
    total = time.perf_counter() - t_all
    manifest = {
        "schema": SCHEMA, "pipeline_version": PIPELINE_VERSION, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "is_ai": True, "is_mock": False,
        "ai_parts": {"asr": transcript.get("status") == "ok", "detection": stages["vision"]["status"] == "ok"},
        "source": {"path": src, "sha256": src_sha, "probe": info, "read_only": True},
        "config": cfg, "rois": rois, "force_scene": force_scene,
        "models": {"detector": {**models.YOLOX_S, "verified": mstat.get("ok", False),
                                "runtime": stages["vision"].get("detector")},
                   "asr": {"name": cfg["whisper_model"], "status": transcript.get("status"),
                           "device": transcript.get("device"), "compute_type": transcript.get("compute_type"),
                           "language": transcript.get("language"), "reason": transcript.get("reason", "")}},
        "stages": stages, "vram": vram,
        "speed": {"total_seconds": round(total, 2), "video_seconds": dur,
                  "realtime_factor": round(dur / total, 2) if total > 0 else None},
        "counts": {"scenes": len(plan_scenes), "cuts": len(cuts), "words": len(words),
                   "sampled_frames": sum(s["sampled_frames"] for s in plan_scenes)},
        "limits": ["Phát hiện vật thể = COCO 80 lớp chung; KHÔNG nhận diện thương hiệu/SKU",
                   "Vị trí sản phẩm cụ thể cần khoanh vùng thủ công rồi bám bằng template matching (không xoay 3D)",
                   "Che khuất / độ khó / phương pháp là heuristic từ số đo",
                   "Chưa có phân vùng (mask) từng khung — Phase 4"],
    }
    _atomic_json(out / "transcript.json", transcript)
    _atomic_json(out / "detections.json", {"frame_size": [DW, DH], "coords": "px theo khung hiển thị gốc",
                                           "scenes": all_dets})
    _atomic_json(out / "tracks.json", {"frame_size": [DW, DH], "scenes": all_tracks})
    _atomic_json(out / "motion.json", {"heuristic": True, "scenes": all_motion})
    _atomic_json(out / "scenes.json", [{k: s[k] for k in ("id", "shot", "start", "end", "duration", "boundary_in",
                                                           "shot_type", "keyframes")} for s in plan_scenes])
    _atomic_json(out / "remake_plan.json", {"schema": SCHEMA, "frame_size": [DW, DH], "scenes": plan_scenes})
    _atomic_json(out / "manifest.json", manifest)
    return {"manifest": manifest, "scenes": plan_scenes, "dir": str(out)}


def _track_summary(tr: dict) -> dict:
    pts = [p for p in tr["points"] if p.get("state", "tracked") == "tracked"] or tr["points"]
    mid = pts[len(pts) // 2] if pts else None
    return {"id": tr["id"], "label": tr["label"], "label_vi": COCO_VI.get(tr["label"], tr["label"]),
            "source": tr.get("source", "coco"), "start": tr.get("start"), "end": tr.get("end"),
            "points": len(tr["points"]), "mean_score": tr.get("mean_score"),
            "box_mid": mid["box"] if mid else None, "t_mid": mid["t"] if mid else None}


def _suppress_nested(ds: list[dict], thr: float = 0.8) -> list[dict]:
    """Bỏ hộp nằm gọn (>=80%) trong hộp cùng lớp có điểm cao hơn (lỗi hay gặp: nửa người trên bị tách thành người thứ 2)."""
    from .tracking import overlap_ratio
    keep = []
    for d in sorted(ds, key=lambda x: -x["score"]):
        if any(k["label"] == d["label"] and overlap_ratio(d["box"], k["box"]) >= thr for k in keep):
            continue
        keep.append(d)
    return keep


def _box_prompts(v: dict) -> list[dict]:
    out = []
    for kf in v["keyframes"]:
        boxes = []
        for tr in v["tracks"] + v["roi_tracks"]:
            near = min(tr["points"], key=lambda p: abs(p["t"] - kf["t"]), default=None)
            if near and abs(near["t"] - kf["t"]) < 0.3 and near.get("state", "tracked") == "tracked":
                boxes.append({"track": tr["id"], "label": tr["label"], "box": near["box"]})
        out.append({"t": kf["t"], "keyframe": kf["path"], "boxes": boxes})
    return out


def _scene_vision(src, info, sc, cfg, detector, sc_rois, out: Path, DW, DH, prog, check, idx, n) -> dict:
    """Một lượt đọc khung của cảnh: phát hiện + gom ảnh xám nhỏ cho bám vùng/chuyển động + ảnh khóa."""
    dur = sc["end"] - sc["start"]
    targets = [("start", sc["start"] + min(0.15, dur / 4)), ("mid", sc["start"] + dur / 2),
               ("end", sc["end"] - min(0.15, dur / 4))]
    best_kf = {r: (1e9, None, None) for r, _ in targets}
    trk = IoUTracker(prefix=f"{sc['id']}_T")
    dets_out, grays, cams = [], [], []
    prev_small = None
    sx = sy = None
    i = 0
    with media_io.FrameStream(src, info, fps=cfg["sample_fps"], start=sc["start"], end=sc["end"],
                              long_side=int(cfg["long_side"])) as fs:
        for t, frame in fs:
            check()
            if t < sc["start"] - 1e-3 or t >= sc["end"] - 1e-4:
                continue
            h, w = frame.shape[:2]
            sx, sy = DW / w, DH / h
            ds = []
            if detector is not None:
                for d in detector(frame, conf=cfg["det_conf"], nms_thr=cfg["nms"]):
                    b = d["box"]
                    d = {**d, "box": [round(b[0] * sx, 1), round(b[1] * sy, 1), round(b[2] * sx, 1), round(b[3] * sy, 1)]}
                    d["product_like"] = d["label"] in PRODUCT_LIKE
                    ds.append(d)
                ds = _suppress_nested(ds)
            trk.update(i, t, ds)
            dets_out.append({"t": t, "dets": ds})
            g = _gray(frame, 320)
            grays.append((t, g))
            small = _gray(frame, 160)
            if prev_small is not None and prev_small.shape == small.shape:
                dx, dy, peak, _n = camera_shift(prev_small, small)
                diff = float(np.abs(small.astype(np.int16) - prev_small.astype(np.int16)).mean() / 255)
                cams.append({"t": t, "dx": dx / small.shape[1], "dy": dy / small.shape[0], "peak": peak,
                             "diff": diff, "dt": t - cams[-1]["t"] if cams else 1.0 / cfg["sample_fps"]})
            prev_small = small
            for role, tt in targets:
                if abs(t - tt) < best_kf[role][0]:
                    best_kf[role] = (abs(t - tt), t, frame.copy())
            i += 1
            if i % 4 == 0:
                prog(min(0.95, (t - sc["start"]) / max(dur, 1e-3)), f"Cảnh {idx + 1}/{n}: khung {t:.1f}s")
    keyframes = []
    for role, _ in targets:
        _, t, fr = best_kf[role]
        if fr is None or any(k["t"] == t for k in keyframes):
            continue
        rel = f"keyframes/{sc['id']}_{role}_{int(round(t * 1000)):07d}.jpg"
        _save_jpg(fr, out / rel)
        keyframes.append({"role": role, "t": t, "path": rel, "size": [fr.shape[1], fr.shape[0]]})
    tracks = trk.result(min_points=2 if len(dets_out) > 3 else 1)
    for tr in tracks:
        tr["product_like"] = tr["label"] in PRODUCT_LIKE
        tr["source"] = "coco"
    # vùng khoanh tay -> bám bằng NCC trên ảnh xám 320px
    roi_tracks = []
    if grays and sc_rois:
        gh, gw = grays[0][1].shape
        for r in sc_rois:
            bn = r["box_norm"]
            box = [bn[0] * gw, bn[1] * gh, bn[2] * gw, bn[3] * gh]
            try:
                pts = track_roi(grays, float(r["t"]), box)
            except ValueError as e:
                roi_tracks.append({"id": r["id"], "label": r.get("label") or "sản phẩm (khoanh tay)", "source": "manual_roi",
                                   "points": [], "error": str(e)})
                continue
            fx, fy = DW / gw, DH / gh
            for p in pts:
                b = p["box"]
                p["box"] = [round(b[0] * fx, 1), round(b[1] * fy, 1), round(b[2] * fx, 1), round(b[3] * fy, 1)]
            roi_tracks.append({"id": r["id"], "label": r.get("label") or "sản phẩm (khoanh tay)", "source": "manual_roi",
                               "method": "NCC template matching (CPU)", "points": pts,
                               "start": pts[0]["t"] if pts else None, "end": pts[-1]["t"] if pts else None,
                               "mean_score": round(float(np.mean([p["score"] for p in pts if p["score"] >= 0] or [0])), 3)})
    reliable = [c for c in cams if c["peak"] > 0]
    per_s = [np.hypot(c["dx"], c["dy"]) / max(c["dt"], 1e-3) for c in reliable]
    camera = {"mean_shift": round(float(np.median(per_s)), 4) if per_s else 0.0,
              "max_shift": round(float(np.max(per_s)), 4) if per_s else 0.0,
              "activity": round(float(np.mean([c["diff"] for c in cams])), 4) if cams else 0.0,
              "unit": "tỉ lệ bề ngang khung / giây", "method": "phase correlation 4 dải viền, 160px (heuristic)",
              "series": [{"t": c["t"], "dx": round(c["dx"], 4), "dy": round(c["dy"], 4), "diff": round(c["diff"], 4)}
                         for c in cams]}
    del grays
    return {"frames": len(dets_out), "detections": dets_out, "tracks": tracks, "roi_tracks": roi_tracks,
            "camera": camera, "keyframes": keyframes}
