"""Thanh đo âm lượng (Audio Meter) stereo L/R kiểu Premiere, bên phải timeline.

Tín hiệu THẬT: lấy đúng các khối âm thanh mà trình phát khung Chương trình (QMediaPlayer) đang giải mã từ file xem
trước — file này đã trộn AUDIO / giọng đọc / SFX / nhạc nền theo Mute, Solo, âm lượng từng clip (như khi xuất). Không
chạy thêm FFmpeg, không dữ liệu giả lập. Mỗi khối có mốc thời gian media -> cột đo hiển thị đúng khối đang phát (theo
vị trí trình phát), không chạy trước tiếng.

- Thang -60 … 0 dBFS, màu xanh (< -18), vàng (-18 … -6), đỏ (> -6).
- Peak Hold: vạch đỉnh giữ 2 giây rồi rơi dần.
- Cảnh báo clipping (mẫu chạm 0 dBFS): ô đỏ trên đầu mỗi cột, giữ tới khi bấm vào để xóa.
- Dừng phát: cột rơi dần về trạng thái nghỉ rồi ngừng vẽ (không tốn CPU)."""
from __future__ import annotations

import math
from collections import deque

import numpy as np

FLOOR_DB = -60.0
YELLOW_DB, RED_DB = -18.0, -6.0
RELEASE_DB_S = 24.0            # tốc độ rơi của cột (dB/giây)
HOLD_S = 2.0                   # giữ vạch đỉnh
HOLD_FALL_DB_S = 18.0
CLIP_LEVEL = 0.999             # biên độ coi là chạm 0 dBFS
MIN_W, MAX_W, DEFAULT_W = 44, 120, 60


def to_db(a: float) -> float:
    return FLOOR_DB if a <= 10 ** (FLOOR_DB / 20) else max(FLOOR_DB, 20.0 * math.log10(a))


def levels_from_bytes(raw: bytes, fmt: str, channels: int) -> tuple[list[float], list[bool]]:
    """Biên độ đỉnh (0–1) và cờ chạm 0 dBFS của kênh L, R từ dữ liệu PCM xen kẽ.
    fmt: 'u8' | 's16' | 's32' | 'f32'. Mono -> L = R."""
    ch = max(1, int(channels))
    if fmt == "s16":
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif fmt == "s32":
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif fmt == "f32":
        x = np.frombuffer(raw, dtype="<f4").astype(np.float32)
    elif fmt == "u8":
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"định dạng mẫu chưa hỗ trợ: {fmt}")
    n = (len(x) // ch) * ch
    if n == 0:
        return [0.0, 0.0], [False, False]
    x = np.abs(x[:n].reshape(-1, ch))
    pk = x.max(axis=0)
    l_, r_ = float(pk[0]), float(pk[1] if ch > 1 else pk[0])
    return [l_, r_], [l_ >= CLIP_LEVEL, r_ >= CLIP_LEVEL]


class MeterModel:
    """Phần tính toán (không cần Qt): nhận khối âm thanh có mốc thời gian, cho mức hiển thị theo vị trí phát."""

    def __init__(self):
        self.blocks: deque = deque(maxlen=600)      # (bắt đầu ms, kết thúc ms, [pk L, R], [clip L, R])
        self.level = [FLOOR_DB, FLOOR_DB]           # dB đang hiển thị
        self.hold = [FLOOR_DB, FLOOR_DB]
        self.hold_age = [0.0, 0.0]
        self.clip = [False, False]

    def push(self, start_ms: float, dur_ms: float, peaks: list[float], clips: list[bool]) -> None:
        if self.blocks and start_ms < self.blocks[-1][0] - 1.0:    # tua lại / đổi file: bỏ khối cũ
            self.blocks.clear()
        self.blocks.append((float(start_ms), float(start_ms) + max(1.0, float(dur_ms)), peaks, clips))

    def reset(self) -> None:
        self.blocks.clear()

    def reset_clip(self) -> None:
        self.clip = [False, False]

    def target_at(self, pos_ms: float, window_ms: float = 50.0) -> tuple[list[float], list[bool]] | None:
        """Đỉnh của các khối phủ [pos - window, pos]; None nếu chưa có khối nào ở đó."""
        pk, cl, hit = [0.0, 0.0], [False, False], False
        a = pos_ms - window_ms
        for s, e, p, c in self.blocks:
            if e >= a and s <= pos_ms:
                hit = True
                for i in (0, 1):
                    pk[i] = max(pk[i], p[i])
                    cl[i] = cl[i] or c[i]
        return (pk, cl) if hit else None

    def tick(self, dt: float, playing: bool, pos_ms: float) -> bool:
        """Cập nhật mức hiển thị sau dt giây. Trả False khi đã nghỉ hẳn (dừng phát, mọi cột ở đáy)."""
        tg = self.target_at(pos_ms) if playing else None
        for i in (0, 1):
            want = to_db(tg[0][i]) if tg else FLOOR_DB
            if tg and tg[1][i]:
                self.clip[i] = True
            if want >= self.level[i]:
                self.level[i] = want                                  # lên ngay (đỉnh)
            else:
                self.level[i] = max(want, self.level[i] - RELEASE_DB_S * dt)
            if self.level[i] >= self.hold[i]:
                self.hold[i], self.hold_age[i] = self.level[i], 0.0
            else:
                self.hold_age[i] += dt
                if self.hold_age[i] > HOLD_S:
                    self.hold[i] = max(self.level[i], self.hold[i] - HOLD_FALL_DB_S * dt)
        idle = (not playing and all(v <= FLOOR_DB + 1e-6 for v in self.level)
                and all(h <= FLOOR_DB + 1e-6 for h in self.hold))
        return not idle


def scale_ticks(height: float) -> list[int]:
    """Vạch chia dB theo chiều cao (không chồng chữ): 3 dB như Premiere khi đủ cao, thưa dần khi thấp."""
    step = 3 if height >= 320 else 6 if height >= 160 else 12
    return list(range(0, int(FLOOR_DB) - 1, -step))


def db_to_frac(db: float) -> float:
    return (max(FLOOR_DB, min(0.0, db)) - FLOOR_DB) / -FLOOR_DB


# ---------------------------------------------------------------- phần Qt
try:
    from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
    from PySide6.QtWidgets import QWidget
except ImportError:                                    # máy không có Qt: chỉ dùng phần tính toán
    QWidget = object


def buffer_levels(buf) -> tuple[list[float], list[bool]]:
    """QAudioBuffer -> (đỉnh L, R; cờ clip). Đọc thẳng dữ liệu PCM của khối."""
    from PySide6.QtMultimedia import QAudioFormat
    f = buf.format()
    sf = f.sampleFormat()
    SF = QAudioFormat.SampleFormat
    fmt = {SF.UInt8: "u8", SF.Int16: "s16", SF.Int32: "s32", SF.Float: "f32"}.get(sf)
    if fmt is None:
        raise ValueError(f"định dạng mẫu chưa hỗ trợ: {sf}")
    data = buf.constData()
    n = int(buf.byteCount())
    try:
        raw = bytes(memoryview(data))[:n]
    except TypeError:                                  # shiboken VoidPtr (con trỏ C) -> đọc đúng n byte
        import shiboken6
        raw = shiboken6.VoidPtr(data, n, False).toBytes()
    return levels_from_bytes(raw, fmt, f.channelCount())


class AudioMeter(QWidget):
    """Cột đo L / R. attach(player) để đo trình phát khung Chương trình."""
    clipReset = Signal() if QWidget is not object else None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model = MeterModel()
        self.player = None
        self.buf_out = None
        self.setMinimumWidth(MIN_W)
        self.setMaximumWidth(MAX_W)
        self.setToolTip("Thanh đo âm lượng (dBFS) — tín hiệu thật của khung Chương trình sau khi trộn AUDIO, giọng "
                        "đọc, SFX, nhạc nền (đã tính Mute / Solo / âm lượng). Ô đỏ trên cùng = chạm 0 dBFS (clipping), "
                        "bấm vào để xóa.")
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.clock = QElapsedTimer()
        self.errors = 0

    # -------------------------------------------------- nguồn tín hiệu
    def attach(self, player) -> bool:
        """Gắn vào QMediaPlayer: nhận bản sao các khối âm thanh đã giải mã (không đổi đường phát tiếng / hình)."""
        from PySide6.QtMultimedia import QAudioBufferOutput
        self.player = player
        self.buf_out = QAudioBufferOutput(self)
        self.buf_out.audioBufferReceived.connect(self.on_buffer)
        player.setAudioBufferOutput(self.buf_out)
        player.playbackStateChanged.connect(lambda _s: self.wake())
        player.sourceChanged.connect(lambda _u: (self.model.reset(), self.wake()))
        return True

    def on_buffer(self, buf) -> None:
        if not self.isVisible():
            return
        try:
            pk, cl = buffer_levels(buf)
        except (ValueError, TypeError, RuntimeError) as e:
            self.errors += 1
            if self.errors <= 3:
                print(f"[KLACUT] Thanh đo âm lượng: bỏ qua khối âm thanh ({e})")
            return
        self.model.push(buf.startTime() / 1000.0, buf.duration() / 1000.0, pk, cl)
        self.wake()

    def _playing(self) -> bool:
        from PySide6.QtMultimedia import QMediaPlayer
        return self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def wake(self) -> None:
        if self.isVisible() and not self.timer.isActive():
            self.clock.start()
            self.timer.start()

    def _tick(self) -> None:
        dt = self.clock.restart() / 1000.0 if self.clock.isValid() else 0.033
        pos = float(self.player.position()) if self.player is not None else 0.0
        if not self.model.tick(min(dt, 0.2), self._playing(), pos):
            self.timer.stop()
        self.update()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.wake()

    # -------------------------------------------------- vẽ (theo bố cục Premiere: 2 cột + thang dB bên phải)
    def geometry_parts(self):
        w, h = float(self.width()), float(self.height())
        top, bottom = 14.0, 18.0
        label_w = 22.0 if w >= 52 else 0.0
        bars_w = w - label_w - 8.0
        bw = max(4.0, (bars_w - 3.0) / 2.0)
        x0 = 4.0
        return {"top": top, "h": max(10.0, h - top - bottom), "x": [x0, x0 + bw + 3.0], "bw": bw,
                "label_x": x0 + 2 * bw + 6.0, "label_w": label_w}

    def clip_rects(self):
        g = self.geometry_parts()
        return [QRectF(x, 2.0, g["bw"], 9.0) for x in g["x"]]

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141518"))
        g = self.geometry_parts()
        top, hh, bw = g["top"], g["h"], g["bw"]
        f = QFont(p.font()); f.setPixelSize(9); f.setWeight(QFont.Weight.Normal)
        p.setFont(f)
        grad = QLinearGradient(0, top + hh, 0, top)
        grad.setColorAt(0.0, QColor("#1F9D3A"))
        grad.setColorAt(db_to_frac(YELLOW_DB) - 0.001, QColor("#39D353"))
        grad.setColorAt(db_to_frac(YELLOW_DB), QColor("#E8D34A"))
        grad.setColorAt(db_to_frac(RED_DB) - 0.001, QColor("#F2B233"))
        grad.setColorAt(db_to_frac(RED_DB), QColor("#E5484D"))
        grad.setColorAt(1.0, QColor("#FF3B3B"))
        for i, x in enumerate(g["x"]):
            col = QRectF(x, top, bw, hh)
            p.fillRect(col, QColor("#0C0D10"))
            fr = db_to_frac(self.model.level[i])
            if fr > 0:
                p.fillRect(QRectF(x, top + hh * (1 - fr), bw, hh * fr), grad)
            hf = db_to_frac(self.model.hold[i])
            if hf > 0:
                p.fillRect(QRectF(x, top + hh * (1 - hf) - 1, bw, 2), QColor("#F5F5F5"))
            cr = self.clip_rects()[i]
            p.fillRect(cr, QColor("#FF2D2D") if self.model.clip[i] else QColor("#2A2C31"))
        if g["label_w"]:
            p.setPen(QColor("#8B8F98"))
            for d in scale_ticks(hh):
                y = top + hh * (1 - db_to_frac(d))
                p.drawLine(int(g["label_x"]) - 2, int(y), int(g["label_x"]), int(y))
                p.drawText(QRectF(g["label_x"] + 1, y - 6, g["label_w"], 12),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(d))
            p.drawText(QRectF(g["label_x"] + 1, top + hh + 2, g["label_w"], 12), Qt.AlignmentFlag.AlignLeft, "dB")
        p.setPen(QColor("#8B8F98"))
        for i, x in enumerate(g["x"]):
            p.drawText(QRectF(x, top + hh + 2, bw, 12), Qt.AlignmentFlag.AlignCenter, "LR"[i])
        p.end()

    def mousePressEvent(self, e):
        pos = e.position()
        for r in self.clip_rects():
            if r.adjusted(-2, -2, 2, 4).contains(pos):
                self.model.reset_clip()
                self.update()
                if self.clipReset is not None:
                    self.clipReset.emit()
                return
        super().mousePressEvent(e)
