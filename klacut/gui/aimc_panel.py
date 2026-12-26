"""Tab con 'AI MC – Đồng bộ khẩu hình' trong tab AI Remake.

File âm thanh + ảnh nhân vật + bối cảnh -> video nhân vật nói khớp khẩu hình (model Ditto chạy trên máy).
Render chạy ở luồng nền + tiến trình worker riêng -> giao diện không bị khóa, Hủy an toàn.
Mọi thứ lưu theo dự án ở <dự án>/aimc/ (cấu hình, đầu vào, lịch sử render). Không bao giờ tự xóa video đã render.
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea,
                               QSlider, QVBoxLayout, QWidget)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAS_MM = True
except Exception:  # pragma: no cover
    HAS_MM = False

from .audio_device import ensure_default, follow_default
from .. import media as M
from ..aimc import env as E
from ..aimc import render as R
from ..aimc.store import (ASPECTS, EMOTIONS, PRESETS, QUALITY, RESOLUTIONS, AimcStore, add_character, canvas_size,
                          get_character, list_characters)
from ..util import CREATE_NO_WINDOW, find_binary, fmt_time

AUDIO_FILTER = "Âm thanh (*.mp3 *.wav *.m4a *.aac)"
IMG_FILTER = "Ảnh (*.png *.jpg *.jpeg *.webp *.bmp)"
BG_FILTER = "Ảnh / video (*.png *.jpg *.jpeg *.webp *.bmp *.mp4 *.mov *.mkv *.webm *.m4v)"
CONSENT_AUDIO = "Tôi có quyền dùng giọng nói trong file này (giọng của tôi hoặc người nói đã đồng ý)"
BG_LABELS = {"keep": "Giữ nền ảnh nhân vật", "preset": "Nền có sẵn", "custom": "Ảnh / video của bạn"}


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


def wave_peaks(path: str, n: int = 400) -> list[float]:
    """Đỉnh âm lượng (0..1) để vẽ dạng sóng — đọc bằng ffmpeg ở 4 kHz mono, không sửa file."""
    p = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-i", path, "-ac", "1", "-ar", "4000", "-f", "s16le", "-"],
                       capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=120)
    import array
    a = array.array("h")
    a.frombytes(p.stdout[: len(p.stdout) // 2 * 2])
    if not a:
        return []
    step = max(1, len(a) // n)
    peaks = [max(abs(v) for v in a[i:i + step]) / 32768 for i in range(0, len(a), step)]
    top = max(peaks) or 1.0
    return [v / top for v in peaks[:n]]


class _Bridge(QObject):
    progress = Signal(int, float, str)
    done = Signal(object, object)
    peaks = Signal(object)


class CharacterDialog(QDialog):
    """Thêm nhân vật vào thư viện — bắt buộc xác nhận quyền dùng hình ảnh."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm nhân vật AI MC")
        self.path = ""
        f = QFormLayout(self)
        self.pick = _btn("Chọn ảnh…", self.choose)
        self.preview = QLabel("Ảnh chân dung hoặc nửa người, mặt nhìn thẳng, đủ sáng")
        self.preview.setMinimumSize(200, 200)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name = QLineEdit()
        self.name.setPlaceholderText("vd. MC Lan")
        self.owner = QLineEdit()
        self.owner.setPlaceholderText("Người trong ảnh / người cho phép dùng")
        self.ok_box = QCheckBox("Tôi có quyền dùng hình ảnh người này để tạo video AI nói theo âm thanh "
                                "(là tôi, hoặc người trong ảnh đã đồng ý).")
        f.addRow(self.pick)
        f.addRow(self.preview)
        f.addRow("Tên nhân vật", self.name)
        f.addRow("Người trong ảnh", self.owner)
        f.addRow(self.ok_box)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept_checked)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def choose(self):
        p, _ = QFileDialog.getOpenFileName(self, "Ảnh nhân vật", "", IMG_FILTER)
        if p:
            self.path = p
            pm = QPixmap(p)
            if not pm.isNull():
                self.preview.setPixmap(pm.scaled(220, 220, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
            if not self.name.text().strip():
                self.name.setText(Path(p).stem)

    def accept_checked(self):
        try:
            if not self.path:
                raise RuntimeError("Chưa chọn ảnh nhân vật")
            self.meta = add_character(self.path, self.name.text(), self.owner.text(), self.ok_box.isChecked())
        except Exception as e:
            QMessageBox.warning(self, "AI MC", str(e))
            return
        self.accept()


class AimcPanel(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.done.connect(self._on_done)
        self.bridge.peaks.connect(self._on_peaks)
        self.cancel_ev: threading.Event | None = None
        self.t_start = 0.0
        self.last_out = ""
        self.peaks: list[float] = []
        self._loading = False
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        outer.addWidget(sc)
        body = QWidget()
        sc.setWidget(body)
        v = QVBoxLayout(body)
        v.setSpacing(8)

        self.head = QLabel()
        self.head.setWordWrap(True)
        self.head.setObjectName("dim")
        v.addWidget(self.head)
        # --- chưa mở dự án
        self.noproj = QWidget()
        nv = QVBoxLayout(self.noproj)
        nv.addWidget(QLabel("AI MC lưu cấu hình và video theo dự án. Hãy tạo hoặc mở một dự án trước."))
        nh = QHBoxLayout()
        nh.addWidget(_btn("Tạo dự án mới…", lambda: self.win.new_project(), True))
        nh.addWidget(_btn("Mở dự án…", lambda: self.win.open_dialog()))
        nv.addLayout(nh)
        v.addWidget(self.noproj)
        self.main = QWidget()
        mv = QVBoxLayout(self.main)
        mv.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.main)

        # ---------------- A. Âm thanh
        ga = QGroupBox("A · Âm thanh")
        av = QVBoxLayout(ga)
        self.b_audio = _btn("+ Chọn File Âm Thanh", self.choose_audio, True, "MP3 / WAV / M4A — dùng nguyên âm thanh gốc")
        av.addWidget(self.b_audio)
        self.audio_lbl = QLabel("Chưa chọn file")
        self.audio_lbl.setWordWrap(True)
        av.addWidget(self.audio_lbl)
        self.wave = QLabel()
        self.wave.setMinimumHeight(56)
        self.wave.setFixedHeight(56)
        av.addWidget(self.wave)
        ah = QHBoxLayout()
        self.b_play = _btn("▶ Nghe", self.toggle_audio)
        self.b_replace = _btn("↻ Đổi file", self.choose_audio)
        ah.addWidget(self.b_play)
        ah.addWidget(self.b_replace)
        ah.addStretch(1)
        av.addLayout(ah)
        self.audio_ok = QCheckBox(CONSENT_AUDIO)
        self.audio_ok.toggled.connect(self._audio_consent)
        av.addWidget(self.audio_ok)
        mv.addWidget(ga)
        self.aplayer = None
        if HAS_MM:
            self.aplayer = QMediaPlayer(self)
            self.aout = follow_default(QAudioOutput(self))
            self.aplayer.setAudioOutput(self.aout)
            self.aplayer.playbackStateChanged.connect(self._sync_audio_btn)

        # ---------------- B. Nhân vật
        gb = QGroupBox("B · Nhân vật")
        bl = QGridLayout(gb)
        self.char_img = QLabel("Chưa chọn")
        self.char_img.setFixedSize(96, 120)
        self.char_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.char_img.setStyleSheet("border:1px dashed #5E6A7C;border-radius:6px")
        bl.addWidget(self.char_img, 0, 0, 3, 1)
        self.char_combo = QComboBox()
        self.char_combo.currentIndexChanged.connect(self._char_changed)
        bl.addWidget(QLabel("Thư viện nhân vật"), 0, 1)
        bl.addWidget(self.char_combo, 1, 1)
        bl.addWidget(_btn("+ Chọn Nhân Vật", self.add_character_dialog, True,
                          "Thêm ảnh chân dung / nửa người vào thư viện (cần xác nhận quyền dùng hình ảnh)"), 2, 1)
        note = QLabel("Giữ nguyên khuôn mặt, trang phục, danh tính — AI chỉ tạo chuyển động đầu, chớp mắt, khẩu hình.")
        note.setWordWrap(True)
        note.setObjectName("dim")
        bl.addWidget(note, 3, 0, 1, 2)
        mv.addWidget(gb)

        # ---------------- C. Bối cảnh
        gc = QGroupBox("C · Bối cảnh")
        cl = QVBoxLayout(gc)
        self.bg_group = QButtonGroup(self)
        rh = QHBoxLayout()
        self.bg_radios = {}
        for k, t in BG_LABELS.items():
            r = QRadioButton(t)
            self.bg_group.addButton(r)
            self.bg_radios[k] = r
            r.toggled.connect(lambda on, k=k: on and self._bg_mode(k))
            rh.addWidget(r)
        rh.addStretch(1)
        cl.addLayout(rh)
        ch = QHBoxLayout()
        self.preset = QComboBox()
        for k, t in PRESETS.items():
            self.preset.addItem(t, k)
        self.preset.currentIndexChanged.connect(lambda i: self._save(bg_preset=self.preset.currentData()))
        self.b_bg = _btn("+ Chọn Bối Cảnh", self.choose_bg, False, "Ảnh hoặc video nền của bạn")
        self.bg_lbl = QLabel("")
        self.bg_lbl.setObjectName("dim")
        ch.addWidget(self.preset)
        ch.addWidget(self.b_bg)
        ch.addWidget(self.bg_lbl, 1)
        cl.addLayout(ch)
        lay = QHBoxLayout()
        self.layout_prev = QLabel()
        self.layout_prev.setFixedSize(180, 180)
        self.layout_prev.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.layout_prev)
        sl = QFormLayout()
        self.s_scale = self._slider(30, 150, lambda v: self._save(char_scale=v / 100))
        self.s_x = self._slider(0, 100, lambda v: self._save(char_x=v / 100))
        self.s_y = self._slider(30, 130, lambda v: self._save(char_y=v / 100))
        sl.addRow("Kích thước", self.s_scale)
        sl.addRow("Vị trí ngang", self.s_x)
        sl.addRow("Vị trí dọc (chân)", self.s_y)
        sl.addRow(_btn("Đặt lại vị trí", self.reset_layout))
        lay.addLayout(sl, 1)
        cl.addLayout(lay)
        mnote = QLabel("Thay nền: tách người khỏi nền ảnh bằng RVM có sẵn trong KLACUT.")
        mnote.setObjectName("dim")
        mnote.setWordWrap(True)
        cl.addWidget(mnote)
        mv.addWidget(gc)

        # ---------------- D. Cài đặt video
        gd = QGroupBox("D · Cài đặt video")
        df = QFormLayout(gd)
        self.c_aspect = self._combo([(k, k) for k in ASPECTS], lambda d: self._save(aspect=d))
        self.c_res = self._combo([(k, k) for k in RESOLUTIONS], lambda d: self._save(resolution=d))
        self.c_emo = self._combo([(k, t) for k, (t, _) in EMOTIONS.items()], lambda d: self._save(emotion=d))
        self.c_q = self._combo([(k, t) for k, (t, _) in QUALITY.items()], lambda d: self._save(quality=d))
        df.addRow("Tỷ lệ khung", self.c_aspect)
        df.addRow("Độ phân giải", self.c_res)
        df.addRow("Biểu cảm", self.c_emo)
        df.addRow("Chất lượng", self.c_q)
        self.dur_lbl = QLabel("Thời lượng = thời lượng âm thanh")
        df.addRow("Thời lượng", self.dur_lbl)
        info = QLabel("Tư thế (đứng / ngồi) theo ảnh nhân vật — model không đổi tư thế. Chuyển động đầu, chớp mắt, "
                      "biểu cảm và khẩu hình do model tạo tự động theo âm thanh.")
        info.setWordWrap(True)
        info.setObjectName("dim")
        df.addRow(info)
        mv.addWidget(gd)

        # ---------------- Render
        gr = QGroupBox("Render")
        rv = QVBoxLayout(gr)
        self.b_render = _btn("▶ RENDER VIDEO AI MC", self.start_render, True)
        self.b_render.setMinimumHeight(38)
        rv.addWidget(self.b_render)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFormat("%p%")
        rv.addWidget(self.bar)
        rh2 = QHBoxLayout()
        self.elapsed = QLabel("")
        self.b_cancel = _btn("Hủy Render", self.cancel_render)
        self.b_cancel.setEnabled(False)
        rh2.addWidget(self.elapsed, 1)
        rh2.addWidget(self.b_cancel)
        rv.addLayout(rh2)
        self.step_lbls = []
        for s in R.STEPS:
            lb = QLabel("○  " + s)
            lb.setObjectName("dim")
            self.step_lbls.append(lb)
            rv.addWidget(lb)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        rv.addWidget(self.msg)
        mv.addWidget(gr)

        # ---------------- Kết quả
        gk = QGroupBox("Kết quả")
        kv = QVBoxLayout(gk)
        self.done_lbl = QLabel("")
        self.done_lbl.setObjectName("okText")
        kv.addWidget(self.done_lbl)
        self.vplayer = None
        if HAS_MM:
            self.video = QVideoWidget()
            self.video.setMinimumHeight(220)
            self.vplayer = QMediaPlayer(self)
            self.vout = follow_default(QAudioOutput(self))
            self.vplayer.setAudioOutput(self.vout)
            self.vplayer.setVideoOutput(self.video)
            kv.addWidget(self.video)
        kg = QGridLayout()
        self.b_view = _btn("▶ Xem Lại Video", self.play_result)
        self.b_rerender = _btn("↻ Render Lại", self.start_render)
        self.b_folder = _btn("📁 Mở Thư Mục Video", self.open_folder)
        self.b_tl = _btn("✓ ĐƯA VÀO TIMELINE", self.to_timeline, True)
        for i, b in enumerate((self.b_view, self.b_rerender, self.b_folder, self.b_tl)):
            kg.addWidget(b, i // 2, i % 2)
        kv.addLayout(kg)
        kv.addWidget(QLabel("Lịch sử render (bấm đúp để xem lại)"))
        self.hist = QListWidget()
        self.hist.setMinimumHeight(110)
        self.hist.itemDoubleClicked.connect(lambda it: self.play_result(it.data(Qt.ItemDataRole.UserRole)))
        self.hist.currentItemChanged.connect(self._hist_sel)
        kv.addWidget(self.hist)
        mv.addWidget(gk)
        mv.addStretch(1)
        self.reload()

    def shutdown(self, timeout: float = 25.0):
        """Hủy render đang chạy và chờ tiến trình model dừng (khi đóng KLACUT) — không để tiến trình mồ côi."""
        if self.cancel_ev is None:
            return
        self.cancel_ev.set()
        from PySide6.QtWidgets import QApplication
        t = time.time()
        while self.cancel_ev is not None and time.time() - t < timeout:
            QApplication.processEvents()
            time.sleep(0.05)

    def release_media(self):
        """Nhả file đang mở trong trình phát (Windows khóa file khi đang phát)."""
        for pl in (self.aplayer, self.vplayer):
            if pl is not None:
                pl.stop()
                pl.setSource(QUrl())

    # ------------------------------------------------------------------ helpers
    def _slider(self, a, b, fn):
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(a, b)
        s.valueChanged.connect(lambda v: (not self._loading) and fn(v))
        return s

    def _combo(self, items, fn):
        c = QComboBox()
        for k, t in items:
            c.addItem(t, k)
        c.currentIndexChanged.connect(lambda i: (not self._loading) and fn(c.currentData()))
        return c

    def store(self) -> AimcStore | None:
        s = getattr(self.win, "sess", None)
        return AimcStore(s.dir) if s else None

    def _save(self, **kw):
        if self._loading or not self.store():
            return
        self.store().set_settings(**kw)
        self._update_layout_preview()

    @staticmethod
    def _set_combo(c: QComboBox, data):
        i = c.findData(data)
        if i >= 0:
            c.setCurrentIndex(i)

    # ------------------------------------------------------------------ nạp / hiển thị
    def reload(self):
        st = E.status()
        eng = E.ENGINE["name"] + (" — sẵn sàng" if st["ready"] else f" — {st['reason']}")
        if st.get("test_double"):
            eng += "  [WORKER GIẢ — chỉ để kiểm thử]"
        self.head.setText(f"<b>AI MC – Đồng bộ khẩu hình</b> · âm thanh + ảnh nhân vật + bối cảnh → video nhân vật nói "
                          f"khớp khẩu hình. Model: {eng}")
        store = self.store()
        self.noproj.setVisible(store is None)
        self.main.setVisible(store is not None)
        if store is None:
            return
        self._loading = True
        try:
            d = store.load()
            s = d["settings"]
            a = d.get("audio")
            if a and Path(a["path"]).exists():
                self.audio_lbl.setText(f"<b>{a['name']}</b> · {fmt_time(a.get('duration') or 0)}"
                                       f"{' · ' + str(a.get('sample_rate')) + ' Hz' if a.get('sample_rate') else ''}")
                self.audio_ok.setChecked(bool(a.get("consent")))
                self.dur_lbl.setText(f"{fmt_time(a.get('duration') or 0)} (= thời lượng âm thanh)")
                if self.aplayer is not None:
                    self.aplayer.setSource(QUrl.fromLocalFile(a["path"]))
                self._load_peaks(a["path"])
            else:
                self.audio_lbl.setText("Chưa chọn file")
                self.audio_ok.setChecked(False)
                self.peaks = []
                self._draw_wave()
            self._fill_chars((d.get("character") or {}).get("id"))
            self.bg_radios[s["bg_mode"]].setChecked(True)
            self._set_combo(self.preset, s["bg_preset"])
            bg = d.get("background")
            self.bg_lbl.setText(bg["name"] if bg else "")
            self.s_scale.setValue(int(round(s["char_scale"] * 100)))
            self.s_x.setValue(int(round(s["char_x"] * 100)))
            self.s_y.setValue(int(round(s["char_y"] * 100)))
            for c, k in ((self.c_aspect, "aspect"), (self.c_res, "resolution"), (self.c_emo, "emotion"),
                         (self.c_q, "quality")):
                self._set_combo(c, s[k])
            self._apply_bg_mode(s["bg_mode"])
        finally:
            self._loading = False
        self._update_layout_preview()
        self._fill_history()

    def _fill_chars(self, sel_id=None):
        self.char_combo.blockSignals(True)
        self.char_combo.clear()
        self.char_combo.addItem("— chọn nhân vật —", "")
        for c in list_characters():
            self.char_combo.addItem(f"{c['name']}  ({c['consent']['owner']})", c["id"])
        if sel_id:
            self._set_combo(self.char_combo, sel_id)
        self.char_combo.blockSignals(False)
        self._show_char()

    def _show_char(self):
        ch = get_character(self.char_combo.currentData() or "")
        if ch:
            pm = QPixmap(ch["image"])
            if not pm.isNull():
                self.char_img.setPixmap(pm.scaled(96, 120, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation))
                return
        self.char_img.setText("Chưa chọn")

    def _fill_history(self):
        self.hist.clear()
        store = self.store()
        if not store:
            return
        for r in store.renders():
            st = {"done": "✓", "running": "…", "error": "✗ lỗi", "cancelled": "đã hủy"}.get(r["status"], r["status"])
            extra = f" · {r.get('duration', 0):.1f}s · {r.get('size', '')} · render {r.get('seconds', 0):.0f}s" \
                if r["status"] == "done" else ""
            if r["status"] == "done" and not r["exists"]:
                extra += " · (file đã bị di chuyển/xóa ngoài KLACUT)"
            it = QListWidgetItem(f"{st}  {r['id']} · {r['character']['name']}{extra}")
            it.setData(Qt.ItemDataRole.UserRole, r.get("out") if r.get("exists") else "")
            if r.get("error"):
                it.setToolTip(r["error"])
            self.hist.addItem(it)
        first = next((r for r in store.renders() if r.get("exists")), None)
        if first and not self.last_out:
            self.last_out = first["out"]
        self._result_buttons()

    def _result_buttons(self):
        ok = bool(self.last_out) and Path(self.last_out).exists()
        busy = self.cancel_ev is not None
        for b in (self.b_view, self.b_folder, self.b_tl):
            b.setEnabled(ok)
        self.b_rerender.setEnabled(not busy)
        self.b_render.setEnabled(not busy)

    def _hist_sel(self, cur, prev=None):
        if cur is not None and cur.data(Qt.ItemDataRole.UserRole):
            self.last_out = cur.data(Qt.ItemDataRole.UserRole)
            self._result_buttons()

    # ------------------------------------------------------------------ A. âm thanh
    def choose_audio(self):
        store = self.store()
        if not store:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Chọn file âm thanh", "", AUDIO_FILTER)
        if not p:
            return
        try:
            info = M.probe(p)
            if not info.get("has_audio"):
                raise RuntimeError("File không có âm thanh")
            store.set_audio(p, info, consent=False)
        except Exception as e:
            QMessageBox.warning(self, "AI MC", f"Không đọc được file âm thanh:\n{e}")
            return
        self.reload()

    def _audio_consent(self, on):
        if not self._loading and self.store():
            self.store().set_audio_consent(bool(on))

    def _load_peaks(self, path):
        def work():
            try:
                pk = wave_peaks(path)
            except Exception as e:      # dạng sóng chỉ để xem: lỗi thì hiện chữ, không ảnh hưởng render
                pk = str(e)
            self.bridge.peaks.emit(pk)
        threading.Thread(target=work, daemon=True).start()

    def _on_peaks(self, pk):
        self.peaks = pk if isinstance(pk, list) else []
        self._draw_wave(None if isinstance(pk, list) else "Không vẽ được dạng sóng")

    def _draw_wave(self, err=None):
        w, h = max(200, self.wave.width()), 56
        pm = QPixmap(w, h)
        pm.fill(QColor("#151B24"))
        qp = QPainter(pm)
        qp.setPen(QPen(QColor("#4DA6FF"), 1))
        n = len(self.peaks)
        for x in range(w):
            if not n:
                break
            v = self.peaks[min(n - 1, x * n // w)]
            y = int(v * (h / 2 - 3))
            qp.drawLine(x, h // 2 - y, x, h // 2 + y)
        if err or not n:
            qp.setPen(QColor("#5E6A7C"))
            qp.drawText(8, h // 2 + 4, err or "Dạng sóng hiện sau khi chọn file")
        qp.end()
        self.wave.setPixmap(pm)

    def toggle_audio(self):
        if self.aplayer is None:
            return
        if self.aplayer.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.aplayer.pause()
        else:
            if self.vplayer is not None:
                self.vplayer.pause()
            self.aplayer.play()

    def _sync_audio_btn(self, *a):
        playing = self.aplayer is not None and \
            self.aplayer.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.b_play.setText("⏸ Tạm dừng" if playing else "▶ Nghe")

    # ------------------------------------------------------------------ B. nhân vật
    def add_character_dialog(self):
        if not self.store():
            return
        dlg = CharacterDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.store().set_character({"id": dlg.meta["id"], "name": dlg.meta["name"]})
            self._fill_chars(dlg.meta["id"])
            self._update_layout_preview()

    def _char_changed(self, i):
        cid = self.char_combo.currentData()
        ch = get_character(cid) if cid else None
        if self.store():
            self.store().set_character({"id": ch["id"], "name": ch["name"]} if ch else None)
        self._show_char()
        self._update_layout_preview()

    # ------------------------------------------------------------------ C. bối cảnh
    def _bg_mode(self, k):
        self._apply_bg_mode(k)
        self._save(bg_mode=k)

    def _apply_bg_mode(self, k):
        self.preset.setVisible(k == "preset")
        self.b_bg.setVisible(k == "custom")
        self.bg_lbl.setVisible(k == "custom")

    def choose_bg(self):
        store = self.store()
        if not store:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh / video bối cảnh", "", BG_FILTER)
        if not p:
            return
        kind = "image" if Path(p).suffix.lower() in R.IMG_EXT else "video"
        store.set_background(p, kind)
        self.bg_lbl.setText(Path(p).name)
        self._update_layout_preview()

    def reset_layout(self):
        self._loading = True
        self.s_scale.setValue(100)
        self.s_x.setValue(50)
        self.s_y.setValue(100)
        self._loading = False
        self._save(char_scale=1.0, char_x=0.5, char_y=1.0)

    def _bg_thumb(self, d: dict) -> QPixmap | None:
        s = d["settings"]
        if s["bg_mode"] == "preset":
            from ..aimc.backgrounds import render_preset
            W, H = canvas_size(s["aspect"], "720p")
            return QPixmap(str(render_preset(s["bg_preset"], W // 4, H // 4)))
        if s["bg_mode"] == "custom" and d.get("background"):
            p = Path(d["background"]["path"])
            if p.suffix.lower() in R.IMG_EXT:
                return QPixmap(str(p))
            th = p.with_name(p.stem + "_thumb.png")
            if not th.exists():
                subprocess.run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", str(p), "-frames:v", "1",
                                "-vf", "scale=360:-2", str(th)], capture_output=True, creationflags=CREATE_NO_WINDOW,
                               timeout=30)
            return QPixmap(str(th)) if th.exists() else None
        return None

    def _update_layout_preview(self):
        store = self.store()
        if not store:
            return
        d = store.load()
        s = d["settings"]
        W, H = canvas_size(s["aspect"], s["resolution"])
        box = 172
        k = box / max(W, H)
        cw, chh = int(W * k), int(H * k)
        pm = QPixmap(box + 8, box + 8)
        pm.fill(QColor("#0D1117"))
        qp = QPainter(pm)
        ox, oy = (box + 8 - cw) // 2, (box + 8 - chh) // 2
        ch = get_character((d.get("character") or {}).get("id") or "")
        cpm = QPixmap(ch["image"]) if ch else QPixmap()
        bg = self._bg_thumb(d)
        if s["bg_mode"] == "keep" and not cpm.isNull():
            bg = cpm
        if bg is not None and not bg.isNull():
            sb = bg.scaled(cw, chh, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
            qp.drawPixmap(ox, oy, sb, (sb.width() - cw) // 2, (sb.height() - chh) // 2, cw, chh)
            if s["bg_mode"] == "keep":
                qp.fillRect(ox, oy, cw, chh, QColor(0, 0, 0, 150))
        else:
            qp.fillRect(ox, oy, cw, chh, QColor("#1C2430"))
        if not cpm.isNull():
            CH = min(chh, cw * cpm.height() / max(1, cpm.width())) * float(s["char_scale"])
            CW = CH * cpm.width() / max(1, cpm.height())
            x = ox + float(s["char_x"]) * cw - CW / 2
            y = oy + float(s["char_y"]) * chh - CH
            qp.setClipRect(ox, oy, cw, chh)
            qp.drawPixmap(int(x), int(y), cpm.scaled(int(CW), int(CH), Qt.AspectRatioMode.IgnoreAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))
            qp.setClipping(False)
        qp.setPen(QPen(QColor("#168BFF"), 1))
        qp.drawRect(ox, oy, cw - 1, chh - 1)
        qp.end()
        self.layout_prev.setPixmap(pm)
        self.layout_prev.setToolTip(f"Khung {W}×{H}")

    # ------------------------------------------------------------------ render
    def start_render(self):
        store = self.store()
        if not store:
            self.ask_project()
            return
        if self.cancel_ev is not None:
            return
        chk = R.check(store.root.parent)
        if not chk["ok"]:
            QMessageBox.warning(self, "AI MC", "Chưa render được:\n• " + "\n• ".join(chk["problems"]))
            return
        if self.vplayer is not None:
            self.vplayer.stop()
            self.vplayer.setSource(QUrl())
        self.cancel_ev = threading.Event()
        self.t_start = time.time()
        self.done_lbl.setText("")
        self.msg.setText("")
        self.bar.setValue(0)
        for i, lb in enumerate(self.step_lbls):
            lb.setText("○  " + R.STEPS[i])
        self.b_cancel.setEnabled(True)
        self._result_buttons()
        self.timer.start()
        proj, ev = store.root.parent, self.cancel_ev

        def work():
            try:
                rec = R.render(proj, progress=lambda i, f, m: self.bridge.progress.emit(i, f, m), cancel=ev)
                self.bridge.done.emit(rec, None)
            except Exception as e:
                self.bridge.done.emit(None, e)
        threading.Thread(target=work, daemon=True).start()
        QTimer.singleShot(300, self._fill_history)

    W8 = [0.02, 0.05, 0.75, 0.13, 0.03, 0.02]          # tỷ trọng thời gian từng bước -> % tổng

    def _on_progress(self, i, f, m):
        tot = sum(self.W8[:i]) + self.W8[i] * f
        self.bar.setValue(int(tot * 1000))
        for j, lb in enumerate(self.step_lbls):
            mark = "✓" if j < i or (j == i and f >= 1.0) else ("◐" if j == i else "○")
            lb.setText(f"{mark}  {R.STEPS[j]}" + (f" — {int(f * 100)}%" if j == i and 0 < f < 1 else ""))
        if m:
            self.msg.setText(m)

    def _tick(self):
        if self.cancel_ev is not None:
            self.elapsed.setText(f"Đã chạy {fmt_time(time.time() - self.t_start)}")

    def _on_done(self, rec, err):
        self.timer.stop()
        self.cancel_ev = None
        self.b_cancel.setEnabled(False)
        took = fmt_time(time.time() - self.t_start)
        if err is None:
            self.bar.setValue(1000)
            self.last_out = rec["out"]
            dt = rec.get("ditto") or {}
            self.done_lbl.setText(f"✓ Render Hoàn Tất — {rec['size']} · {rec['duration']:.1f}s · {rec['mb']} MB · "
                                  f"mất {took}")
            self.msg.setText(f"Tốc độ model: {dt.get('rtf', '?')}× thời gian thực · VRAM đỉnh "
                             f"{dt.get('vram_total_used_mb', '?')} MB")
            self.play_result()
        elif isinstance(err, R.Cancelled):
            self.msg.setText(f"Đã hủy render sau {took}. Video cũ không bị ảnh hưởng.")
        else:
            self.msg.setText(f"✗ Lỗi: {err}")
            QMessageBox.warning(self, "AI MC – lỗi render", str(err)[:1500])
        self._fill_history()

    def cancel_render(self):
        if self.cancel_ev is not None:
            self.cancel_ev.set()
            self.b_cancel.setEnabled(False)
            self.msg.setText("Đang hủy… (dừng an toàn tiến trình model)")

    # ------------------------------------------------------------------ sau render
    def play_result(self, path=None):
        p = path or self.last_out
        if not p or not Path(p).exists():
            return
        self.last_out = p
        self._result_buttons()
        if self.vplayer is None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))
            return
        if self.aplayer is not None:
            self.aplayer.pause()
        self.vplayer.setSource(QUrl.fromLocalFile(p))
        self.vplayer.play()

    def open_folder(self):
        if self.last_out:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.last_out).parent)))

    def ask_project(self):
        mb = QMessageBox(self)
        mb.setWindowTitle("AI MC")
        mb.setText("Chưa mở dự án. Tạo dự án mới hoặc mở dự án có sẵn để dùng AI MC?")
        b_new = mb.addButton("Tạo dự án mới", QMessageBox.ButtonRole.AcceptRole)
        b_open = mb.addButton("Mở dự án", QMessageBox.ButtonRole.ActionRole)
        mb.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
        mb.exec()
        if mb.clickedButton() is b_new:
            self.win.new_project()
        elif mb.clickedButton() is b_open:
            self.win.open_dialog()

    def to_timeline(self):
        if not getattr(self.win, "sess", None):
            self.ask_project()
            return
        if not self.last_out or not Path(self.last_out).exists():
            return
        if self.vplayer is not None:
            self.vplayer.pause()
        start = round(float(getattr(self.win.timeline, "playhead", 0.0) or 0.0), 3)
        r = self.win.run_cmd("aimc_to_timeline", {"path": self.last_out, "start": start})
        if r:
            res = r.get("result", r) if isinstance(r, dict) else r
            self.msg.setText(f"Đã đưa vào timeline: track {res.get('track')} từ {res.get('start')}s đến {res.get('end')}s"
                             f"{' (track mới)' if res.get('track_created') else ''}. Hoàn tác: Ctrl+Z.")
