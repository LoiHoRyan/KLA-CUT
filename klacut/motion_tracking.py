"""Phân tích vùng theo thời gian nguồn, độc lập với Timeline và giao diện."""
import math
import re
from bisect import bisect_left

import numpy as np

from .remake.analysis.media_io import FrameStream, probe
from .remake.analysis.tracking import track_roi
from .subtitles import ass_color


TEXT_STYLE = {"font": "Arial", "font_size": 0, "color": "#FFFFFF", "outline": 2,
              "outline_color": "#201408", "neon": False, "neon_color": "#46E5FF"}


def validate_text_style(attachment):
    style = {key: attachment.get(key, default) for key, default in TEXT_STYLE.items()}
    style["font"] = str(style["font"]).strip()
    if not style["font"] or len(style["font"]) > 128 or re.search(r"[,\r\n{}\\]", style["font"]):
        raise ValueError("Tên font chữ không hợp lệ.")
    for key, lo, hi in (("font_size", 0, 500), ("outline", 0, 20)):
        value = float(style[key])
        if not lo <= value <= hi:
            raise ValueError("Cỡ chữ hoặc độ dày viền ngoài khoảng cho phép.")
        style[key] = round(value)
    for key in ("color", "outline_color", "neon_color"):
        value = str(style[key])
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError("Màu chữ, viền hoặc neon không hợp lệ.")
        style[key] = value.upper()
    style["neon"] = style["neon"] is True
    return style


def validate_tracks(tracks):
    """Chuẩn hóa dữ liệu đầu vào của lệnh lưu, trước khi sửa dự án."""
    def box(values):
        x1, y1, x2, y2 = map(float, values)
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            raise ValueError("Vùng theo dõi nằm ngoài khung hình hoặc quá nhỏ.")
        return [x1, y1, x2, y2]

    def point(value):
        t, score = float(value["t"]), float(value.get("score", 1))
        state = value["state"]
        if not (math.isfinite(t) and t >= 0 and math.isfinite(score) and state in ("tracked", "lost", "manual")):
            raise ValueError("Mốc theo dõi không hợp lệ.")
        return {"t": t, "box": box(value["box"]), "score": score, "state": state}

    result = []
    for target in tracks:
        anchor = float(target["anchor"])
        if not math.isfinite(anchor) or anchor < 0:
            raise ValueError("Thời gian vùng chọn không hợp lệ.")
        points = sorted((point(p) for p in target["points"]), key=lambda p: p["t"])
        if any(a["t"] == b["t"] for a, b in zip(points, points[1:])):
            raise ValueError("Có nhiều mốc theo dõi tại cùng thời gian.")
        clean = {"anchor": anchor, "box": box(target["box"]), "points": points}
        attachment = target.get("attachment")
        if attachment:
            kind = attachment["kind"]
            text = str(attachment.get("text", "")).strip()
            strength = float(attachment.get("strength", 60))
            if kind not in ("text", "gaussian", "mosaic") or not 1 <= strength <= 100:
                raise ValueError("Nội dung bám hoặc cường độ không hợp lệ.")
            if kind == "text" and (not text or len(text) > 160):
                raise ValueError("Nhập nội dung từ 1 đến 160 ký tự.")
            if not points:
                raise ValueError("Phân tích đối tượng hoặc đặt mốc trước khi áp dụng nội dung.")
            clean["attachment"] = {"kind": kind, "text": text, "strength": strength}
            for key, default, low, high in (("offset_x", 0, -100, 100), ("offset_y", 0, -100, 100),
                                             ("size", 100, 25, 300)):
                value = float(attachment.get(key, default))
                if not low <= value <= high:
                    raise ValueError("Vị trí hoặc kích thước nội dung bám ngoài khoảng cho phép.")
                if value != default:
                    clean["attachment"][key] = value
            if attachment.get("blur_when_lost") is True and kind != "text":
                clean["attachment"]["blur_when_lost"] = True
            if kind == "text":
                clean["attachment"].update({key: value for key, value in validate_text_style(attachment).items()
                                            if value != TEXT_STYLE[key]})
        result.append(clean)
    return result


def _ass_time(t):
    cs = max(0, math.floor(t * 100 + 1e-6))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def attachment_ass(target, clip, fps, width, height):
    """Mốc ASS theo PTS của video segment, chung cho preview và xuất."""
    phase = float(clip.get("_phase") or 0)
    speed = float(clip.get("speed", 1))
    source_in = float(clip["src_in"])
    duration = (float(clip["src_out"]) - source_in) / speed
    times = [p["t"] for p in target["points"]]
    attachment = target["attachment"]
    is_text = attachment["kind"] == "text"
    style = validate_text_style(attachment) if is_text else TEXT_STYLE
    offset_x = attachment.get("offset_x", 0) * width / 100
    offset_y = attachment.get("offset_y", 0) * height / 100
    size = attachment.get("size", 100) / 100
    font_size = max(6, round((style["font_size"] or height / 22) * size))
    glow = ""
    if style["neon"]:
        color = f"&H{ass_color(style['neon_color'])[4:]}&"
        glow = (rf"\1c{color}\3c{color}\bord{max(3, font_size // 11)}"
                rf"\blur{max(2, font_size // 14)}\alpha&H45&")
    text = attachment["text"].replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    text = "\\N".join(text.splitlines())
    events = []
    first = round(phase * fps)
    count = max(1, math.ceil(duration * fps - 1e-6))
    run_start = first
    previous = None
    gap_limit = max(0.12, (times[-1] - times[0]) / max(1, len(times) - 1) * 2.5) if times else 0.12
    for frame in range(first, first + count + 1):
        body = ""
        if frame < first + count:
            t = source_in + (frame / fps - phase) * speed
            i = bisect_left(times, t)
            nearby = target["points"][max(0, i - 1):i + 1]
            point = min(nearby, key=lambda p: abs(p["t"] - t), default=None)
            reliable = point and abs(point["t"] - t) <= gap_limit and point["state"] != "lost"
            if reliable or (not is_text and attachment.get("blur_when_lost") is True):
                box = point["box"] if reliable else (0, 0, 1, 1)
                x1, y1, x2, y2 = (round(v * s) for v, s in zip(box, (width, height) * 2))
                if is_text:
                    x = round((x1 + x2) / 2 + offset_x)
                    y = round(max(height // 16, y1 - height // 90) + offset_y)
                    body = r"{\an2\pos(" + f"{x},{y}" + ")}" + text
                else:
                    if reliable:
                        cx, cy = (x1 + x2) / 2 + offset_x, (y1 + y2) / 2 + offset_y
                        hw, hh = (x2 - x1) * size / 2, (y2 - y1) * size / 2
                        x1, y1, x2, y2 = map(round, (cx - hw, cy - hh, cx + hw, cy + hh))
                    body = (r"{\an7\pos(0,0)\bord0\shad0\p1}"
                            f"m {x1} {y1} l {x2} {y1} {x2} {y2} {x1} {y2}")
        if body != previous:
            if previous:
                timing = f"{_ass_time(run_start / fps)},{_ass_time(frame / fps)},Default,,0,0,0,,"
                if glow:
                    events.append(f"Dialogue: 0,{timing}{previous.replace('}', glow + '}', 1)}")
                events.append(f"Dialogue: {1 if glow else 0},{timing}{previous}")
            previous, run_start = body, frame
    return (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{style['font']},{font_size},{ass_color(style['color'])},&H00FFFFFF,"
        f"{ass_color(style['outline_color'])},&H00000000,"
        f"-1,0,0,0,100,100,0,0,1,{style['outline'] if is_text else 0},0,2,0,0,0,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(events) + "\n"
    )


def merge_analysis(previous, result, anchor, directions, start, end):
    """Giữ mốc tay và dữ liệu ngoài phạm vi chạy lại."""
    by_time = {
        round(p["t"], 6): p for p in previous
        if p["state"] == "manual" or not start <= p["t"] < end
        or (p["t"] < anchor and "backward" not in directions)
        or (p["t"] > anchor and "forward" not in directions)
    }
    for p in result:
        time = round(p["t"], 6)
        if by_time.get(time, {}).get("state") != "manual":
            by_time[time] = p
    return [by_time[t] for t in sorted(by_time)]


def _tracking_plane(bgr, channel=None):
    blue, green, red = (plane.astype(np.int32) for plane in bgr.transpose(2, 0, 1))
    gray = (29 * blue + 150 * green + 77 * red) >> 8
    if channel is None:
        return gray.astype(np.uint8)
    first, second = channel
    color = bgr[:, :, first].astype(np.int16) - bgr[:, :, second].astype(np.int16)
    return (128 + (3 * color + gray - 128) // 10).astype(np.uint8)


def _color_channel(frame, bounds):
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = (round(v * s) for v, s in zip(bounds, (width, height) * 2))
    roi = frame[y1:y2, x1:x2]
    if roi.size == 0:
        return None
    pairs = ((2, 1), (2, 0), (0, 1))
    scores = [(roi[:, :, a].astype(np.int16) - roi[:, :, b]).std() for a, b in pairs]
    best = int(np.argmax(scores))
    if scores[best] >= max(16, 0.65 * _tracking_plane(roi).std()):
        return pairs[best]
    return None


def analyze(path, start, end, anchor, bounds, directions, precise, checkpoint, follow_size=False):
    info = probe(path)
    fps = info["video"]["fps"] or 30
    fps = min(fps, 30 if precise else 12, 1200 / max(end - start, 1))
    frames = []
    long_side = 640 if precise else 320
    interval = max(0.12, 1 / fps)
    with FrameStream(path, info, fps=fps, start=max(start, anchor - interval),
                     end=min(end, anchor + interval), long_side=long_side) as stream:
        reference = min(stream, key=lambda sample: abs(sample[0] - anchor), default=None)
    channel = _color_channel(reference[1], bounds) if reference is not None else None
    with FrameStream(path, info, fps=fps, start=start, end=end, long_side=long_side) as stream:
        for time, bgr in stream:
            checkpoint(min(49, int(50 * (time - start) / (end - start))))
            frames.append((time, _tracking_plane(bgr, channel)))
        scale = (stream.w, stream.h) * 2
    if not frames:
        raise ValueError("Không đọc được khung hình trong phạm vi clip.")
    scales = (0.75, 0.85, 0.95, 1, 1.05, 1.15, 1.3) if follow_size else (1,)
    points = track_roi(frames, anchor, [a * s for a, s in zip(bounds, scale)],
                       scales=scales, anchor_scale=True,
                       directions=directions, checkpoint=lambda count: checkpoint(50 + 49 * count // len(frames)))
    for point in points:
        point["box"] = [value / s for value, s in zip(point["box"], scale)]
    return points
