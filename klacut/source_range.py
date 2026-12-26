"""SOURCE MONITOR — phần logic THUẦN (không cần Qt): điểm In/Out theo THỜI GIAN NGUỒN, khớp đúng khung hình.
Dùng chung cho lệnh source_place (đặt lên timeline) và giao diện Source Monitor, để hai bên luôn cùng một kết quả."""
from __future__ import annotations

import math

SOURCE_MIME = "application/x-klacut-source"      # {"media", "in", "out", "what"} kéo từ Source Monitor
WHAT = ("av", "video", "audio")            # Hình + Tiếng | Chỉ hình | Chỉ tiếng
WHAT_LABEL = {"av": "Hình + Tiếng", "video": "Chỉ hình", "audio": "Chỉ tiếng"}


def media_fps(m: dict, fallback: float = 30.0) -> float:
    f = float(m.get("fps") or 0.0)
    return f if f > 1.0 else float(fallback)


def to_frame(t: float, fps: float) -> int:
    return int(math.floor(float(t) * fps + 1e-6 + 0.5))


def snap(t: float, fps: float) -> float:
    """Thời điểm -> đầu khung gần nhất (giây, làm tròn 6 số lẻ để lưu JSON ổn định)."""
    return round(to_frame(t, fps) / fps, 6)


def last_frame_time(duration: float, fps: float) -> float:
    """Điểm Out lớn nhất = hết khung cuối cùng của file."""
    return round(max(1, int(math.floor(float(duration) * fps + 1e-6))) / fps, 6)


def timecode(t: float, fps: float) -> str:
    """HH:MM:SS:FF (FF = số khung trong giây, như Premiere)."""
    n = max(0, to_frame(t, fps))
    f = int(round(fps))
    s, ff = divmod(n, max(1, f))
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{s:02d}:{ff:02d}"


def normalize(m: dict, src_in, src_out, fps: float | None = None) -> tuple[float, float]:
    """(In, Out) hợp lệ, khớp khung: thiếu In = đầu file, thiếu Out = hết file, In < Out ít nhất 1 khung."""
    fps = fps or media_fps(m)
    dur = float(m.get("duration") or 0.0)
    end = last_frame_time(dur, fps)
    a = 0.0 if src_in is None else snap(min(max(0.0, float(src_in)), end), fps)
    b = end if src_out is None else snap(min(max(0.0, float(src_out)), end), fps)
    if b < a:
        a, b = b, a
    if b - a < 1.0 / fps - 1e-6:
        raise ValueError("Đoạn chọn phải dài ít nhất 1 khung hình (đặt In trước Out)")
    return a, b


class Marks:
    """In/Out của MỘT media (thời gian nguồn). None = chưa đặt."""

    def __init__(self, duration: float, fps: float):
        self.duration, self.fps = float(duration), float(fps)
        self.src_in: float | None = None
        self.src_out: float | None = None

    @property
    def end(self) -> float:
        return last_frame_time(self.duration, self.fps)

    def set_in(self, t: float) -> None:
        t = snap(min(max(0.0, t), self.end), self.fps)
        self.src_in = t
        if self.src_out is not None and self.src_out <= t:
            self.src_out = None                       # In vượt Out -> bỏ Out (như Premiere), chọn lại Out

    def set_out(self, t: float) -> None:
        t = snap(min(max(0.0, t), self.end), self.fps)
        if t <= 0:
            t = snap(1.0 / self.fps, self.fps)
        self.src_out = t
        if self.src_in is not None and self.src_in >= t:
            self.src_in = None

    def clear(self, which: str = "both") -> None:
        if which in ("in", "both"):
            self.src_in = None
        if which in ("out", "both"):
            self.src_out = None

    def range(self) -> tuple[float, float]:
        a = 0.0 if self.src_in is None else self.src_in
        b = self.end if self.src_out is None else self.src_out
        if b - a < 1.0 / self.fps - 1e-6:
            raise ValueError("Đoạn chọn phải dài ít nhất 1 khung hình")
        return a, b

    def duration_sel(self) -> float:
        try:
            a, b = self.range()
        except ValueError:
            return 0.0
        return b - a

    def frames_sel(self) -> int:
        try:
            a, b = self.range()
        except ValueError:
            return 0
        return to_frame(b, self.fps) - to_frame(a, self.fps)

    def to_dict(self) -> dict:
        return {"in": self.src_in, "out": self.src_out}
