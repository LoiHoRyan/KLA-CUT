"""Từ dữ liệu đo được -> cảnh, cảnh báo che khuất, độ khó, phương pháp gợi ý cho từng cảnh.

Mọi kết luận ở đây là HEURISTIC dựa trên số đo (ghi rõ 'heuristic' trong dữ liệu), không phải mô hình AI.
"""
from __future__ import annotations

import numpy as np

from .tracking import overlap_ratio

PLAN_VERSION = "1"


def build_scenes(duration: float, cuts: list[dict], audio: list[dict], min_scene: float = 0.6,
                 max_scene: float = 15.0) -> list[dict]:
    """Cảnh quay (shot) từ điểm cắt; cảnh quay dài > max_scene được chia thành đoạn tại chỗ im lặng gần nhất."""
    bounds = [0.0]
    for c in sorted(cuts, key=lambda c: c["t"]):
        if c["t"] - bounds[-1] >= min_scene and duration - c["t"] >= min_scene:
            bounds.append(c["t"])
    bounds.append(duration)
    shots = list(zip(bounds, bounds[1:]))
    sil_mid = [((s["start"] + s["end"]) / 2) for s in audio if s["type"] == "silence"]
    scenes = []
    for si, (a, b) in enumerate(shots):
        parts = [a]
        if max_scene and b - a > max_scene:
            n = int(np.ceil((b - a) / max_scene))
            for k in range(1, n):
                target = a + (b - a) * k / n
                near = [m for m in sil_mid if abs(m - target) < max_scene * 0.35 and m - parts[-1] > min_scene * 2]
                cut = min(near, key=lambda m: abs(m - target)) if near else target
                if b - cut > min_scene * 2:
                    parts.append(round(cut, 3))
        parts.append(b)
        for k, (pa, pb) in enumerate(zip(parts, parts[1:])):
            scenes.append({"id": f"s{len(scenes) + 1:02d}", "shot": f"shot{si + 1:02d}", "start": round(pa, 4),
                           "end": round(pb, 4), "duration": round(pb - pa, 4),
                           "boundary_in": "start" if pa == 0 else ("cut" if k == 0 else "split_long_shot"),
                           "shot_type": "continuous" if len(parts) > 2 or len(shots) == 1 else "cut_shot"})
    return scenes


def _center(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def track_motion(points: list[dict], W: int, H: int) -> dict:
    if len(points) < 2:
        return {"speed": 0.0, "max_speed": 0.0, "scale_change": 1.0, "aspect_change": 0.0, "path_len": 0.0}
    diag = float(np.hypot(W, H))
    cs = np.array([_center(p["box"]) for p in points])
    ts = np.array([p["t"] for p in points])
    dt = np.clip(np.diff(ts), 1e-3, None)
    step = np.hypot(*np.diff(cs, axis=0).T) / diag
    sp = step / dt
    areas = np.array([(p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]) for p in points]) + 1e-6
    asp = np.array([(p["box"][2] - p["box"][0]) / max(1e-6, p["box"][3] - p["box"][1]) for p in points])
    return {"speed": round(float(np.median(sp)), 4), "max_speed": round(float(sp.max()), 4),
            "scale_change": round(float(np.sqrt(areas.max() / areas.min())), 3),
            "aspect_change": round(float((asp.max() - asp.min()) / max(1e-6, np.median(asp))), 3),
            "path_len": round(float(step.sum()), 4)}


def analyze_scene(sc: dict, tracks: list[dict], rois: list[dict], cam: dict, W: int, H: int,
                  frames_n: int, words: list[dict], audio: list[dict]) -> dict:
    """Gắn chuyển động, cảnh báo, độ khó, phương pháp vào cảnh."""
    # track "chắc chắn": đủ tin cậy + xuất hiện đủ lâu; track yếu (mảnh tay, bóng phản chiếu…) chỉ ghi số lượng
    def solid(t):
        return t["mean_score"] >= 0.5 and len(t["points"]) >= max(2, 0.15 * frames_n)
    persons = [t for t in tracks if t["label"] == "person" and solid(t)]
    products = [t for t in tracks if t.get("product_like") and solid(t)]
    weak = [t["id"] for t in tracks if (t["label"] == "person" or t.get("product_like")) and not solid(t)]
    main = max(persons, key=lambda t: len(t["points"]), default=None)
    warn: list[dict] = []
    motion = {"camera": cam, "person": None, "products": {}, "heuristic": True}
    if main:
        m = track_motion(main["points"], W, H)
        m["track"] = main["id"]
        m["large_motion"] = bool(m["max_speed"] > 0.6 or m["speed"] > 0.2 or m["scale_change"] > 1.6)
        m["viewpoint_change"] = bool(m["aspect_change"] > 0.45 or m["scale_change"] > 1.6)
        motion["person"] = m
        cover = len(main["points"]) / max(1, frames_n)
        if main.get("gaps"):
            warn.append({"code": "person_lost", "msg": f"Người bị mất dấu {len(main['gaps'])} lần (bị che / ra khỏi khung)",
                         "times": main["gaps"][:5]})
        if cover < 0.7 and frames_n >= 4:
            warn.append({"code": "person_partial", "msg": f"Chỉ thấy người ở {cover:.0%} số khung đã lấy mẫu"})
        edge = sum(1 for p in main["points"] if p["box"][0] <= 2 or p["box"][2] >= W - 2 or p["box"][1] <= 2
                   or p["box"][3] >= H - 2) / len(main["points"])
        if edge > 0.3:
            warn.append({"code": "person_cut_by_frame", "msg": f"Người chạm/bị cắt mép khung ở {edge:.0%} khung"})
        if m["large_motion"]:
            warn.append({"code": "large_motion", "msg": "Người chuyển động lớn / đổi khoảng cách nhiều"})
    if len(persons) >= 2:
        warn.append({"code": "multi_person", "msg": f"Có {len(persons)} track người trong cảnh"})
        for a in persons:
            for b in persons:
                if a is not b and a["id"] < b["id"]:
                    o = _max_overlap(a["points"], b["points"])
                    if o > 0.25:
                        warn.append({"code": "person_overlap", "msg": f"{a['id']} và {b['id']} chồng nhau {o:.0%}"})
    for pr in products + rois:
        pts = [p for p in pr["points"] if p.get("state", "tracked") == "tracked"]
        pm = track_motion(pts, W, H) if pts else None
        lost = 1 - len(pts) / max(1, len(pr["points"]))
        key = pr["id"]
        motion["products"][key] = {"label": pr["label"], "source": pr.get("source", "coco"), "lost_ratio": round(lost, 3),
                                   **(pm or {})}
        if lost > 0.2:
            warn.append({"code": "product_lost", "msg": f"Sản phẩm {key} ({pr['label']}) mất dấu {lost:.0%} khung (bị che/ra khung)"})
        if main and pts:
            o = _max_overlap(pts, main["points"])
            if o > 0.3:
                warn.append({"code": "product_person_overlap",
                             "msg": f"Sản phẩm {key} chồng lên vùng người {o:.0%} (tay cầm / che thân) — thay sản phẩm cần mask kỹ"})
        if pm and (pm["max_speed"] > 0.6 or pm["scale_change"] > 1.5):
            warn.append({"code": "product_motion", "msg": f"Sản phẩm {key} di chuyển / xoay / đổi cỡ nhiều"})
    if cam.get("mean_shift", 0) > 0.03:
        warn.append({"code": "camera_motion", "msg": "Máy quay di chuyển (lia/rung) — cần bám chuyển động"})
    speech_words = [w for w in words if sc["start"] <= (w["s"] + w["e"]) / 2 < sc["end"]]
    # ---- độ khó (heuristic, 0-100)
    score, why = 10, []
    def add(v, r):
        nonlocal score
        score += v
        why.append(f"+{v} {r}")
    if len(persons) > 1:
        add(min(30, 15 * (len(persons) - 1)), "nhiều người")
    if motion["person"] and motion["person"]["large_motion"]:
        add(20, "chuyển động lớn")
    if motion["person"] and motion["person"]["viewpoint_change"]:
        add(10, "đổi góc nhìn/khoảng cách")
    if cam.get("mean_shift", 0) > 0.03:
        add(15 if cam["mean_shift"] > 0.08 else 8, "máy quay di chuyển")
    occ = [w for w in warn if w["code"] in ("person_lost", "person_partial", "product_lost", "product_person_overlap",
                                            "person_overlap")]
    if occ:
        add(min(30, 10 * len(occ)), "che khuất")
    if sc["duration"] < 1.5:
        add(8, "cảnh rất ngắn")
    if main:
        area = np.median([(p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]) for p in main["points"]]) / (W * H)
        if area < 0.05:
            add(10, "người nhỏ trong khung")
    if speech_words and main:
        add(10, "có lời nói (thay người cần khớp khẩu hình)")
    score = int(min(100, score))
    level = "dễ" if score < 30 else "trung bình" if score < 55 else "khó" if score < 75 else "rất khó"
    # ---- phương pháp gợi ý
    methods, needs = [], []
    if main:
        methods.append("Thay nhân vật: video-to-video bám theo chuyển động người (Phase 5)")
        needs.append("mask người từng khung (segmentation, Phase 4-5)")
        if speech_words:
            methods.append("Đổi lời/giọng: TTS + lip-sync khuôn mặt (Phase 3)")
    if products or rois:
        good = [k for k, v in motion["products"].items() if v["lost_ratio"] <= 0.2]
        if good:
            methods.append("Thay sản phẩm: ghép ảnh sản phẩm mới theo track 2D + hòa màu/ánh sáng (Phase 4)")
        if any(w["code"] in ("product_person_overlap", "product_lost") for w in warn):
            needs.append("mask sản phẩm từng khung để xử lý tay che (Phase 4)")
    elif main:
        needs.append("chưa có vùng sản phẩm — khoanh tay nếu cần thay sản phẩm")
    if not main and not (products or rois):
        methods.append("Không thấy người/sản phẩm: giữ nguyên hoặc chỉ chỉnh màu/chữ")
    if score >= 75:
        methods.insert(0, "Khuyên quay lại cảnh này (thay tự động khó đạt chất lượng)")
    return {"motion": motion, "warnings": warn, "weak_tracks": weak,
            "solid_person_tracks": [t["id"] for t in persons], "solid_product_tracks": [t["id"] for t in products],
            "difficulty": {"score": score, "level": level, "reasons": why, "heuristic": True},
            "suggested_methods": methods, "requires": needs, "speech_word_count": len(speech_words)}


def _max_overlap(pa: list[dict], pb: list[dict]) -> float:
    bt = {round(p["t"], 3): p["box"] for p in pb}
    vals = [overlap_ratio(p["box"], bt[round(p["t"], 3)]) for p in pa if round(p["t"], 3) in bt]
    return float(np.percentile(vals, 75)) if vals else 0.0
