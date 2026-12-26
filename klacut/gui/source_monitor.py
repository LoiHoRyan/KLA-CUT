"""SOURCE MONITOR (kiểu Premiere Pro): xem / tua MỘT video nguồn độc lập với timeline, đặt In (I) / Out (O) theo
THỜI GIAN NGUỒN khớp từng khung, rồi kéo 'Hình + Tiếng' | 'Chỉ hình' | 'Chỉ tiếng' xuống timeline (hoặc bấm
Chèn ( , ) / Ghi đè ( . ) tại playhead).
- Phát bằng QMediaPlayer riêng: KHÔNG dựng lại timeline, KHÔNG tạo tiến trình FFmpeg (bộ phát của Qt tự dùng giải mã
  phần cứng khi có, tự về CPU khi không).
- Tua nhanh: chỉ giữ vị trí tua MỚI NHẤT (bỏ các yêu cầu cũ), gửi tối đa ~40 lần/giây.
- Dạng sóng / ảnh thu nhỏ lấy từ bộ đệm nền có sẵn (MediaCache)."""
from __future__ import annotations

import json

from PySide6.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QSlider,
                               QToolButton, QVBoxLayout, QWidget)

from .. import source_range as SR
from . import theme as T
from .icons import icon

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAS_MEDIA = True
except Exception:  # pragma: no cover
    HAS_MEDIA = False

SOURCE_MIME = SR.SOURCE_MIME
ZOOMS = [("Vừa khung", 0.0), ("25%", 0.25), ("50%", 0.5), ("75%", 0.75), ("100%", 1.0), ("150%", 1.5), ("200%", 2.0)]
WHAT_ICON = {"av": "film", "video": "video", "audio": "wave"}
WHAT_TIP = {"av": "Hình + Tiếng: kéo xuống track V (tiếng gốc tự vào track 'Âm thanh gốc', liên kết đồng bộ)",
            "video": "Chỉ hình: kéo xuống track V (không lấy tiếng nguồn)",
            "audio": "Chỉ tiếng: kéo xuống track A"}


def source_mime(payload: dict) -> QMimeData:
    md = QMimeData()
    md.setData(SOURCE_MIME, json.dumps(payload).encode("utf-8"))
    return md


class SourceBar(QWidget):
    """Thanh thời gian NGUỒN: dạng sóng, vùng In–Out, kéo tay nắm In/Out, bấm/kéo để tua."""
    scrub = Signal(float, bool)          # (giây, thả chuột = True)
    marksDragged = Signal()

    HANDLE_PX = 7

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(34)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)                # 24/11: 46 -> 34 (khung Nguồn thấp được, kéo được timeline)
        self.marks: SR.Marks | None = None
        self.pos_s = 0.0
        self.wave = None
        self._drag: str | None = None      # 'in' | 'out' | 'scrub'

    def set_marks(self, mk):
        self.marks = mk
        self.update()

    def set_pos(self, t: float):
        self.pos_s = t
        self.update()

    def set_wave(self, w):
        self.wave = w
        self.update()

    # ---- toạ độ
    def _x0(self) -> float:
        return 8.0

    def _w(self) -> float:
        return max(10.0, self.width() - 16.0)

    def t2x(self, t: float) -> float:
        d = self.marks.duration if self.marks else 1.0
        return self._x0() + max(0.0, min(1.0, t / max(d, 1e-6))) * self._w()

    def x2t(self, x: float) -> float:
        d = self.marks.duration if self.marks else 1.0
        return max(0.0, min(d, (x - self._x0()) / self._w() * d))

    def _handle_at(self, x: float) -> str | None:
        mk = self.marks
        if not mk:
            return None
        for name, v in (("out", mk.src_out), ("in", mk.src_in)):
            if v is not None and abs(self.t2x(v) - x) <= self.HANDLE_PX:
                return name
        return None

    # ---- vẽ
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        C = T.C
        p.fillRect(self.rect(), QColor(C["bg1"]))
        x0, w, h = self._x0(), self._w(), self.height()
        p.fillRect(QRectF(x0, 6, w, h - 12), QColor(C["bg0"]))
        mk = self.marks
        if mk is None:
            p.end()
            return
        if self.wave is not None and len(self.wave):          # dạng sóng (đỉnh mỗi 25 ms)
            import numpy as np
            n = int(w)
            wv = np.asarray(self.wave, dtype=float)
            idx = (np.arange(n) / max(1, n) * len(wv)).astype(int).clip(0, len(wv) - 1)
            peak = max(1e-6, float(wv.max()))
            p.setPen(QPen(QColor(91, 209, 139, 150), 1))
            mid = h / 2
            for i, k in enumerate(idx):
                a = float(wv[k]) / peak * (h / 2 - 8)
                p.drawLine(QPointF(x0 + i, mid - a), QPointF(x0 + i, mid + a))
        try:
            a, b = mk.range()
        except ValueError:
            a = b = None
        if a is not None and (mk.src_in is not None or mk.src_out is not None):
            p.fillRect(QRectF(self.t2x(a), 6, self.t2x(b) - self.t2x(a), h - 12), QColor(59, 130, 246, 70))
        for name, v in (("in", mk.src_in), ("out", mk.src_out)):
            if v is None:
                continue
            x = self.t2x(v)
            p.setPen(QPen(QColor("#3B82F6"), 2))
            p.drawLine(QPointF(x, 3), QPointF(x, h - 3))
            p.setFont(QFont(T.FONT_MONO, 7))
            p.drawText(QPointF(x + (3 if name == "in" else -10), 12), "{" if name == "in" else "}")
        x = self.t2x(self.pos_s)
        p.setPen(QPen(QColor("#F5D90A"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, h))
        p.end()

    # ---- chuột
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.marks:
            return
        x = e.position().x()
        self._drag = self._handle_at(x) or "scrub"
        if self._drag == "scrub":
            self.scrub.emit(self.x2t(x), False)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if not self._drag:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._handle_at(x) else Qt.CursorShape.ArrowCursor)
            return
        t = self.x2t(x)
        if self._drag == "in":
            self.marks.set_in(min(t, (self.marks.src_out or self.marks.end) - 1.0 / self.marks.fps))
            self.marksDragged.emit()
            self.scrub.emit(self.marks.src_in or 0.0, False)
        elif self._drag == "out":
            self.marks.set_out(max(t, (self.marks.src_in or 0.0) + 1.0 / self.marks.fps))
            self.marksDragged.emit()
            self.scrub.emit(self.marks.src_out or 0.0, False)
        else:
            self.scrub.emit(t, False)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag == "scrub":
            self.scrub.emit(self.x2t(e.position().x()), True)
        self._drag = None


class DragChip(QToolButton):
    """Biểu tượng kéo được: Hình + Tiếng / Chỉ hình / Chỉ tiếng. Bấm = chọn kiểu cho nút Chèn / Ghi đè."""

    def __init__(self, what: str, owner: "SourceMonitor"):
        super().__init__()
        self.what, self.owner = what, owner
        self.setCheckable(True)
        self.setIcon(icon(WHAT_ICON[what]))
        self.setIconSize(QSize(20, 20))
        self.setText(SR.WHAT_LABEL[what])
        self.setAccessibleName(SR.WHAT_LABEL[what])
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)    # 24/11: chỉ icon (gọn như Premiere)
        self.setToolTip(f"{SR.WHAT_LABEL[what]} — " + WHAT_TIP[what].split(": ", 1)[-1]
                        + "\nKéo xuống timeline · Bấm để chọn kiểu cho nút Chèn ( , ) / Ghi đè ( . )")
        self._press = None

    def mousePressEvent(self, e):
        self._press = e.position()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton):
            return
        if (e.position() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        pl = self.owner.payload(self.what)
        if pl is None:
            return
        self.setDown(False)
        drag = QDrag(self)
        drag.setMimeData(source_mime(pl))
        drag.setPixmap(icon(WHAT_ICON[self.what], "#FFFFFF").pixmap(28, 28))
        drag.exec(Qt.DropAction.CopyAction)


class SourceMonitor(QWidget):
    placeRequested = Signal(dict)        # {media, in, out, what, mode} -> app đặt tại playhead timeline
    snapshotRequested = Signal(dict)     # {media, t} -> app chụp khung gốc của file nguồn
    playStarted = Signal()               # để app dừng khung Chương trình (không phát 2 tiếng cùng lúc)
    message = Signal(str)

    def __init__(self, cache=None, parent=None):
        super().__init__(parent)
        self.setObjectName("sourceMonitor")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cache = cache
        self.mid: str | None = None
        self.m: dict | None = None
        self.marks: SR.Marks | None = None
        self._all_marks: dict[str, SR.Marks] = {}       # In/Out nhớ theo từng media trong phiên
        self.pos_s = 0.0
        self._pending: float | None = None
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(25)
        self._seek_timer.timeout.connect(self._flush_seek)
        self.what = "av"
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.info = QLabel("Nhấp đúp một video trong Media để mở ở đây")
        self.info.setObjectName("hint")
        self.info.setContentsMargins(10, 4, 10, 2)
        from PySide6.QtWidgets import QSizePolicy as _SP0
        self.info.setSizePolicy(_SP0.Policy.Ignored, _SP0.Policy.Preferred)
        self.info.setMinimumWidth(0)
        v.addWidget(self.info)
        self.area = QScrollArea()
        self.area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.area.setStyleSheet("QScrollArea { background: black; border: none; }")
        self.area.setWidgetResizable(True)
        # 24/11: vùng video tối thiểu cố định 40 px — khung Nguồn không chặn thanh ngăn timeline ở 1366 @125%
        self.area.setMinimumHeight(28)
        if HAS_MEDIA:
            self.video = QVideoWidget()
            self.video.setMinimumSize(160, 60)           # 24/11: 120 -> 60 (khung Nguồn thấp được hơn)
            self.video.setStyleSheet("background:black;")
            self.player = QMediaPlayer(self)
            from .audio_device import follow_default
            self.audio_out = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio_out)
            self.player.setVideoOutput(self.video)
            self.player.positionChanged.connect(self._on_pos)
            self.player.playbackStateChanged.connect(self._sync_play)
            self.area.setWidget(self.video)
            from .video_rebind import VideoRebinder      # đổi chỗ / hiện lại -> gắn lại hình (chống khung đen)
            self.video_rebinder = VideoRebinder(self.video, self.rebind_video, lambda: bool(self.mid))
        else:
            self.player = None
            self.video = QLabel("Thiếu QtMultimedia")
            self.area.setWidget(self.video)
        v.addWidget(self.area, 1)
        self.bar = SourceBar()
        self.bar.scrub.connect(self._on_scrub)
        self.bar.marksDragged.connect(self._marks_changed)
        bw = QWidget()
        bl = QHBoxLayout(bw)
        bl.setContentsMargins(4, 4, 4, 0)
        bl.addWidget(self.bar)
        v.addWidget(bw)
        # --- hàng thời gian
        row1 = QWidget()
        r1 = QHBoxLayout(row1)
        r1.setContentsMargins(10, 2, 10, 0)
        self.tc = QLabel("00:00:00:00")
        self.tc.setObjectName("timecode")
        self.tc.setToolTip("Vị trí trong file nguồn (giờ:phút:giây:khung)")
        self.dur = QLabel("/ 00:00:00:00")
        self.dur.setObjectName("timecodeDim")
        self.sel = QLabel("")
        self.sel.setObjectName("timecodeDim")
        self.sel.setToolTip("Đoạn In–Out đã chọn")
        from PySide6.QtWidgets import QSizePolicy as _SP
        self.sel.setSizePolicy(_SP.Policy.Ignored, _SP.Policy.Preferred)   # hẹp thì cắt bớt chữ, không ép rộng panel
        self.sel.setMinimumWidth(0)
        self.sel.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        r1.addWidget(self.tc)
        r1.addWidget(self.dur)
        r1.addStretch(1)
        v.addWidget(row1)
        # 24/11: đoạn In→Out xuống DÒNG RIÊNG — khung Nguồn hẹp (màn dọc @150%) vẫn đọc được, không bị co về 0
        row1b = QWidget()
        r1b = QHBoxLayout(row1b)
        r1b.setContentsMargins(10, 0, 10, 0)
        self.sel.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        r1b.addWidget(self.sel, 1)
        v.addWidget(row1b)
        # --- hàng điều khiển
        # 24/11/2026: hàng nút CO GIÃN — hẹp thì các mục cuối tự gom vào nút » (trước đây ép panel rộng >= 991 px)
        items: list = []

        def tb(ic, tip, fn, txt=""):
            b = QToolButton()
            b.setIcon(icon(ic))
            b.setToolTip(tip)
            if txt:
                b.setText(txt)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.clicked.connect(fn)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            items.append(b)
            return b
        tb("prev", "Về đầu (Home)", lambda: self.seek(0.0, final=True))
        tb("back", "Lùi 1 khung (←)  ·  Shift+← lùi 10 khung", lambda: self.step(-1))
        self.b_play = tb("play", "Phát / dừng nguồn (Space)", self.toggle_play)
        tb("fwd", "Tới 1 khung (→)  ·  Shift+→ tới 10 khung", lambda: self.step(1))
        tb("next", "Tới cuối (End)", lambda: self.seek(self.marks.end if self.marks else 0.0, final=True))
        self.b_snap = tb("camera", "Chụp khung nguồn (Ctrl+Alt+E): ảnh PNG đúng độ phân giải gốc của file → lưu vào "
                                   "anh_chup trong dự án và thêm vào Media", self.request_snapshot)
        items.append("|")
        tb("mark_in", "Đặt điểm In  {  (phím I)", self.mark_in)
        tb("mark_out", "Đặt điểm Out  }  (phím O)", self.mark_out)
        tb("trash", "Xóa In/Out (Alt+X) · Ctrl+Shift+I xóa In · Ctrl+Shift+O xóa Out", lambda: self.clear_marks("both"))
        items.append("|")
        self.chips = {w: DragChip(w, self) for w in SR.WHAT}
        for w, c in self.chips.items():
            c.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            c.clicked.connect(lambda _=False, w=w: self.set_what(w))
            items.append(c)
        items.append("|")
        tb("plus", "Chèn đoạn đã chọn tại playhead timeline, đẩy clip phía sau ( , )",
           lambda: self.request_place("insert"))
        tb("rectangle", "Ghi đè đoạn đã chọn tại playhead timeline ( . )",
           lambda: self.request_place("overwrite"))
        items.append("~")
        self.zoom = QComboBox()
        for lab, _z in ZOOMS:
            self.zoom.addItem(lab)
        self.zoom.setToolTip("Phóng to hình nguồn (giữ đúng tỷ lệ 9:16 / 16:9)")
        self.zoom.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom.currentIndexChanged.connect(self._apply_zoom)
        items.append(self.zoom)
        self.b_mute = QToolButton()
        self.b_mute.setIcon(icon("speaker"))
        self.b_mute.setCheckable(True)
        self.b_mute.setToolTip("Tắt tiếng khi xem nguồn (không ảnh hưởng timeline)")
        self.b_mute.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        items.append(self.b_mute)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(100)
        self.vol.setFixedWidth(70)
        self.vol.setToolTip("Âm lượng khi xem nguồn (không ảnh hưởng timeline / video xuất)")
        self.vol.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        items.append(self.vol)
        if HAS_MEDIA:
            self.vol.valueChanged.connect(lambda x: self.audio_out.setVolume(x / 100.0))
            self.b_mute.toggled.connect(self.audio_out.setMuted)
        from .shell import elastic_bar
        self.ctl_bar = elastic_bar(items, "sourceCtlBar")
        row2 = QWidget()
        r2 = QHBoxLayout(row2)
        r2.setContentsMargins(8, 2, 8, 6)
        r2.addWidget(self.ctl_bar)
        v.addWidget(row2)
        self.set_what("av")
        if cache is not None and hasattr(cache, "updated"):
            cache.updated.connect(self._refresh_wave)

    def set_cache(self, cache) -> None:
        self.cache = cache
        if cache is not None and hasattr(cache, "updated"):
            cache.updated.connect(self._refresh_wave)

    # ------------------------------------------------------------ nạp media
    def load(self, mid: str, m: dict) -> bool:
        if not m or m.get("kind") not in ("video", "audio"):
            return False
        self.stop()
        self.mid, self.m = mid, dict(m)
        fps = SR.media_fps(m)
        mk = self._all_marks.get(mid)
        if mk is None or abs(mk.duration - float(m.get("duration") or 0)) > 1e-3:
            mk = SR.Marks(float(m.get("duration") or 0.0), fps)
            self._all_marks[mid] = mk
        self.marks = mk
        self.bar.set_marks(mk)
        self.pos_s = 0.0
        self.bar.set_pos(0.0)
        res = f"{m.get('width')}×{m.get('height')}" if m.get("kind") == "video" else "âm thanh"
        fr = f"{fps:.3f}".rstrip("0").rstrip(".")
        self.info.setText(f"<b>{m.get('name', mid)}</b>  ·  {res}  ·  {fr if m.get('kind') == 'video' else '—'} fps"
                          f"  ·  {SR.timecode(mk.duration, fps)}" + ("" if m.get("has_audio") or m.get("kind") == "audio"
                                                                   else "  ·  không có tiếng"))
        self.info.setToolTip(m.get("path", ""))
        self.dur.setText("/ " + SR.timecode(mk.duration, fps))
        self.chips["video"].setEnabled(m.get("kind") == "video")
        self.chips["av"].setEnabled(m.get("kind") == "video" and bool(m.get("has_audio")))
        self.chips["audio"].setEnabled(m.get("kind") == "audio" or bool(m.get("has_audio")))
        if not self.chips[self.what].isEnabled():
            self.set_what(next(w for w in SR.WHAT if self.chips[w].isEnabled()))
        if self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(m["path"]))
            self.player.pause()
        self._apply_zoom()
        self._refresh_wave()
        self._labels()
        return True

    def _refresh_wave(self):
        if self.cache is not None and self.m is not None and hasattr(self.cache, "wave_for"):
            self.bar.set_wave(self.cache.wave_for(self.m))

    def _apply_zoom(self, *_):
        if not HAS_MEDIA:
            return
        z = ZOOMS[max(0, self.zoom.currentIndex())][1]
        if z <= 0 or not self.m or self.m.get("kind") != "video":
            self.area.setWidgetResizable(True)
            self.video.setMinimumSize(160, 60)           # 24/11: 120 -> 60 (khung Nguồn thấp được hơn)
            self.video.setMaximumSize(16777215, 16777215)
            return
        w, h = int(self.m.get("width") or 1080), int(self.m.get("height") or 1920)
        self.area.setWidgetResizable(False)
        self.video.setFixedSize(max(16, int(w * z)), max(16, int(h * z)))

    # ------------------------------------------------------------ phát / tua
    def seek(self, t: float, final: bool = True):
        if not self.marks:
            return
        t = SR.snap(min(max(0.0, t), self.marks.end), self.marks.fps)
        self.pos_s = t
        self.bar.set_pos(t)
        self._labels()
        self._pending = t
        if final:
            self._flush_seek()
        elif not self._seek_timer.isActive():
            self._seek_timer.start()

    def _flush_seek(self):
        if self._pending is None:
            return
        t, self._pending = self._pending, None
        if self.player is not None:
            self.player.setPosition(int(round(t * 1000)))

    def _on_scrub(self, t: float, final: bool):
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        self.seek(t, final)

    def _on_pos(self, ms: int):
        # Khi DỪNG: vị trí do người dùng đặt (đã khớp khung) là chuẩn; chỉ cập nhật theo bộ phát khi đang PHÁT
        if self._pending is not None or self.marks is None or not self.is_playing():
            return
        self.pos_s = ms / 1000.0
        self.bar.set_pos(self.pos_s)
        self._labels()
        if self.marks.src_out is not None and self.is_playing() and self.pos_s >= self.marks.src_out:
            self.player.pause()                       # phát tới Out thì dừng (như Premiere khi phát vùng)

    def step(self, frames: int):
        if not self.marks:
            return
        if self.is_playing():
            self.player.pause()
        self.seek(self.pos_s + frames / self.marks.fps, final=True)

    def is_playing(self) -> bool:
        return bool(self.player is not None and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def toggle_play(self):
        if self.player is None or not self.marks:
            return
        if self.is_playing():
            self.player.pause()
            self.pos_s = SR.snap(self.player.position() / 1000.0, self.marks.fps)   # dừng đúng khung đang thấy
            self.bar.set_pos(self.pos_s)
            self._labels()
            return
        if self.marks.src_out is not None and self.pos_s >= self.marks.src_out - 1e-3:
            self.seek(self.marks.src_in or 0.0, final=True)
        self.playStarted.emit()
        self.player.play()

    def pause(self):
        if self.is_playing():
            self.player.pause()

    def stop(self):
        if self.player is not None:
            self.player.stop()

    def request_snapshot(self):
        if not self.mid:
            self.message.emit("Chưa mở file nào trong khung Nguồn")
            return
        self.snapshotRequested.emit({"media": self.mid, "t": float(self.pos_s)})

    def fresh_video(self):
        """Panel Nguồn vừa đổi cửa sổ: thay khung video MỚI (gắn lại khung cũ có lúc vẫn đen)."""
        if self.player is None:
            return
        playing = self.is_playing()
        old = self.area.takeWidget()
        new = QVideoWidget()
        new.setMinimumSize(160, 60)
        new.setStyleSheet("background:black;")
        self.area.setWidget(new)
        self.video = new
        self.player.setVideoOutput(new)
        from .video_rebind import VideoRebinder
        self.video_rebinder = VideoRebinder(new, self.rebind_video, lambda: bool(self.mid))
        self._apply_zoom()
        if old is not None:
            old.hide()
            old.deleteLater()
        if not playing and self.mid:
            self.player.setPosition(int(round(self.pos_s * 1000)))

    def rebind_video(self):
        """Sau khi panel Nguồn chuyển cửa sổ (tách / gắn): gắn lại đầu ra hình, giữ vị trí đang xem."""
        if self.player is None:
            return
        playing = self.is_playing()
        self.player.setVideoOutput(None)
        self.player.setVideoOutput(self.video)
        if not playing and self.mid:
            self.player.setPosition(int(round(self.pos_s * 1000)))

    def release(self):
        """Nhả file (Windows khóa file đang mở) — khi đóng dự án."""
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        self.mid = self.m = self.marks = None
        self.bar.set_marks(None)
        self.info.setText("Nhấp đúp một video trong Media để mở ở đây")

    def _sync_play(self, *_):
        self.b_play.setIcon(icon("pause" if self.is_playing() else "play"))

    # ------------------------------------------------------------ In / Out
    def mark_in(self):
        if self.marks:
            self.marks.set_in(self.pos_s)
            self._marks_changed()

    def mark_out(self):
        if self.marks:
            self.marks.set_out(self.pos_s)
            self._marks_changed()

    def clear_marks(self, which="both"):
        if self.marks:
            self.marks.clear(which)
            self._marks_changed()

    def _marks_changed(self):
        self.bar.update()
        self._labels()

    def _labels(self):
        mk = self.marks
        if not mk:
            return
        self.tc.setText(SR.timecode(self.pos_s, mk.fps))
        if mk.src_in is None and mk.src_out is None:
            self.sel.setText("Chưa đặt In/Out (lấy cả file)")
        else:
            a = SR.timecode(mk.src_in or 0.0, mk.fps)
            b = SR.timecode(mk.src_out if mk.src_out is not None else mk.end, mk.fps)
            self.sel.setText(f"In {a}  →  Out {b}  ·  {mk.duration_sel():.2f}s ({mk.frames_sel()} khung)")

    # ------------------------------------------------------------ đưa ra timeline
    def set_what(self, w: str):
        self.what = w
        for k, c in self.chips.items():
            c.setChecked(k == w)

    def payload(self, what: str | None = None) -> dict | None:
        if not self.marks or not self.mid:
            return None
        try:
            a, b = self.marks.range()
        except ValueError as e:
            self.message.emit(str(e))
            return None
        return {"media": self.mid, "in": a, "out": b, "what": what or self.what}

    def request_place(self, mode: str):
        pl = self.payload()
        if pl is not None:
            self.placeRequested.emit({**pl, "mode": mode})

    def mousePressEvent(self, e):
        self.setFocus()                            # bấm vào khung Nguồn -> phím I/O/Space dùng cho Nguồn
        super().mousePressEvent(e)

    # ------------------------------------------------------------ phím tắt (khi khung Nguồn đang được chọn)
    def keyPressEvent(self, e):
        k, mods = e.key(), e.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        K = Qt.Key
        if k == K.Key_Space and not ctrl:
            self.toggle_play()
        elif k == K.Key_I and not ctrl:
            self.mark_in()
        elif k == K.Key_O and not ctrl:
            self.mark_out()
        elif k == K.Key_X and bool(mods & Qt.KeyboardModifier.AltModifier):
            self.clear_marks("both")              # Alt+X (Ctrl+Shift+X đã là "Auto cắt vlog" — giữ nguyên phím cũ)
        elif k == K.Key_I and ctrl and shift:
            self.clear_marks("in")
        elif k == K.Key_O and ctrl and shift:
            self.clear_marks("out")
        elif k == K.Key_Left:
            self.step(-10 if shift else -1)
        elif k == K.Key_Right:
            self.step(10 if shift else 1)
        elif k == K.Key_Home:
            self.seek(0.0)
        elif k == K.Key_End and self.marks:
            self.seek(self.marks.end)
        elif k == K.Key_Comma:
            self.request_place("insert")
        elif k == K.Key_Period:
            self.request_place("overwrite")
        else:
            super().keyPressEvent(e)
            return
        e.accept()
