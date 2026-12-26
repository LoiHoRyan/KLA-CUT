"""Voice Dataset Studio (Phase 3a.1-A) — thu bộ dữ liệu giọng cá nhân để sau này huấn luyện giọng riêng.

Cửa sổ riêng, mở từ khu 8 (nút "Giọng của tôi (Studio)…"). Dữ liệu nằm ở ~/.klacut/voices/ (mã hóa DPAPI,
chỉ tài khoản Windows của bạn đọc được), không đụng dự án / timeline / video. KHÔNG huấn luyện, KHÔNG tải mô hình.

Phím tắt: Space = bắt đầu/dừng thu · Enter = duyệt bản đang chọn · R = thu lại · P = nghe · ←/→ = câu trước/sau
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QFrame, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioOutput, QAudioSource, QMediaDevices, QMediaPlayer
    HAVE_MM = True
except Exception:                       # gói PySide6 thiếu QtMultimedia -> vẫn nhập file được, không thu mic
    HAVE_MM = False

from .audio_device import ensure_default, follow_default
from ..voicestudio import audio_qc as Q
from ..voicestudio import quality as QL
from ..voicestudio import vi_text as V
from ..voicestudio import store as VS
from ..voicestudio.corpus_vi import STYLE_LABELS

STATUS_LABELS = {"todo": "Chưa thu", "recorded": "Đã thu – chờ duyệt", "approved": "Đã duyệt", "rejected": "Đã loại"}
QC_LABELS = dict(QL.RESULT_LABELS)
GRADE_COLORS = {"good": "#2e7d32", "ok": "#558b2f", "minor": "#b26a00", "major": "#d84315", "fail": "#c62828",
                "unknown": "#757575", "pass": "#2e7d32"}
PACES = {"live": ("Livestream bán hàng", 4.5, 5.5), "natural": ("Tự nhiên", 3.8, 4.8), "none": ("Không đặt", 0, 0)}
AUTO_ASR_EVERY = 15
LEVEL_LABELS = {"fail": "KHÔNG ĐẠT", "major": "NGHIÊM TRỌNG", "minor": "chấp nhận được", "info": "ghi chú"}


def _qcolor(key):
    from PySide6.QtGui import QColor
    return QColor(GRADE_COLORS.get(key, "#757575"))


def _take_label(tk: dict, rank_pos: int | None, best: bool, chosen: bool) -> str:
    qc = (tk.get("qc") or {}).get("result", "")
    sc = (tk.get("score") or {}).get("score")
    m = tk["metrics"]
    mark = "✓ " if chosen else ("✗ " if tk["status"] == "rejected" else "")
    head = (f"#{rank_pos} " if rank_pos else "— ") + ("★ " if best else "")
    return (f"{mark}{head}{(f'{sc:.0f} điểm' if sc is not None else '')}  ·  {tk['created'][11:19]}  {m['duration']:.1f}s  "
            f"SNR {m['snr_db']:.0f} dB  giọng {m['speech_level_db']:.0f} dBFS  — {QC_LABELS.get(qc, '?')}"
            + (f"  · CER {tk['asr']['cer']:.0%}" if tk.get("asr") else ""))


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class NewProfileDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tạo hồ sơ giọng của tôi")
        f = QFormLayout(self)
        self.name = QLineEdit("Giọng của tôi")
        self.owner = QLineEdit()
        self.scope = QLineEdit("Lồng tiếng video bán hàng / giới thiệu sản phẩm của tôi trong KLACUT")
        self.target = QDoubleSpinBox()
        self.target.setRange(10, 240)
        self.target.setValue(45)
        self.target.setSuffix(" phút")
        self.builtin = QCheckBox("Nạp kịch bản mẫu tiếng Việt (308 câu, phủ đủ 6 thanh, phụ âm, vần; có câu bán hàng, giá, kêu gọi)")
        self.builtin.setChecked(True)
        txt = QLabel(VS.CONSENT_TEXT)
        txt.setWordWrap(True)
        self.attest = QCheckBox("Tôi đã đọc và xác nhận điều trên")
        f.addRow("Tên hồ sơ", self.name)
        f.addRow("Chủ giọng (họ tên)", self.owner)
        f.addRow("Phạm vi được dùng", self.scope)
        f.addRow("Mục tiêu đã duyệt", self.target)
        f.addRow("", self.builtin)
        f.addRow(txt)
        f.addRow("", self.attest)
        note = QLabel("Âm thanh được MÃ HÓA bằng Windows (DPAPI) — chỉ tài khoản Windows này mở được. "
                      "Không gửi lên mạng. Bạn có thể thu hồi đồng ý hoặc xóa hẳn hồ sơ bất cứ lúc nào.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        f.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


class Recorder:
    """Thu mic qua QtMultimedia. Ưu tiên 48 kHz mono Int16; thiết bị không hỗ trợ -> định dạng ưa thích rồi chuyển đổi."""

    def __init__(self, on_level):
        self.on_level = on_level
        self.src = self.io = None
        self.buf = bytearray()
        self.fmt = None
        self.t0 = 0.0

    @staticmethod
    def device_name() -> str:
        if not HAVE_MM:
            return "(thiếu QtMultimedia)"
        d = QMediaDevices.defaultAudioInput()
        return d.description() if not d.isNull() else "(không tìm thấy micro)"

    def start(self) -> None:
        dev = QMediaDevices.defaultAudioInput()
        if dev.isNull():
            raise RuntimeError("Không tìm thấy micro mặc định của Windows")
        fmt = QAudioFormat()
        fmt.setSampleRate(Q.SR)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self.fmt = fmt
        self.buf = bytearray()
        self.src = QAudioSource(dev, fmt)
        self.src.setBufferSize(int(fmt.sampleRate() * fmt.bytesPerFrame() * 0.2))
        self.io = self.src.start()
        if self.io is None:
            raise RuntimeError(f"Không mở được micro (lỗi {self.src.error()})")
        self.io.readyRead.connect(self._read)
        self.t0 = time.monotonic()

    def _kind(self) -> str:
        sf = self.fmt.sampleFormat()
        F = QAudioFormat.SampleFormat
        return {F.Int16: "int16", F.Int32: "int32", F.Float: "float32", F.UInt8: "uint8"}[sf]

    def _read(self) -> None:
        if self.io is None:
            return
        chunk = bytes(self.io.readAll())
        if not chunk:
            return
        self.buf.extend(chunk)
        x = Q.convert_capture(chunk, self.fmt.sampleRate(), self.fmt.channelCount(), self._kind())
        if len(x):
            peak = float(abs(x.astype("int32")).max()) / 32768.0
            self.on_level(peak)

    def seconds(self) -> float:
        return time.monotonic() - self.t0 if self.src else 0.0

    def stop(self):
        if self.src is None:
            return None
        self._read()
        self.src.stop()
        self.src = self.io = None
        return Q.convert_capture(bytes(self.buf), self.fmt.sampleRate(), self.fmt.channelCount(), self._kind())

    @property
    def active(self) -> bool:
        return self.src is not None


class ABDialog(QDialog):
    """Nghe so sánh A/B 2 bản thu của CÙNG một câu. Mặc định cân âm lượng (để 'to hơn' không bị nghe là 'hay hơn').
    Chế độ nghe mù: ẩn bản nào là A/B, chọn xong mới lộ. Chỉ ghi nhật ký — KHÔNG đổi bản đã duyệt."""

    def __init__(self, vp: VS.VoiceProfile, sid: str, current: str | None, parent=None):
        super().__init__(parent)
        import random
        self.vp, self.sid = vp, sid
        self.setWindowTitle(f"So sánh A/B — {sid}")
        self.resize(780, 460)
        e = vp.data()["sentences"][sid]
        self.takes = [t for t in e["takes"] if t["status"] != "rejected"]
        sg = QL.suggestion(e) or {}
        order = sg.get("order", [t["id"] for t in self.takes])
        self.player = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio_out = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio_out)
            self.player.mediaStatusChanged.connect(self._status)
        self._queue: list[str] = []
        self._swap = False                    # trước khi nối tín hiệu combo (_fill gọi ids() ngay khi đặt chỉ số)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"<b>{vp.sentence(sid)['text']}</b>"))
        f = QFormLayout()
        self.ca, self.cb = QComboBox(), QComboBox()
        for c in (self.ca, self.cb):
            for t in self.takes:
                pos = order.index(t["id"]) + 1 if t["id"] in order else 0
                c.addItem(_take_label(t, pos, t["id"] == sg.get("best"), t["id"] == e.get("chosen")), t["id"])
            c.currentIndexChanged.connect(lambda *_: self._fill())
        a = current if current in [t["id"] for t in self.takes] else order[0]
        b = next(x for x in order if x != a)
        self.ca.setCurrentIndex(self.ca.findData(a))
        self.cb.setCurrentIndex(self.cb.findData(b))
        f.addRow("Bản A", self.ca)
        f.addRow("Bản B", self.cb)
        self.match = QCheckBox("Cân bằng âm lượng khi nghe (khuyên dùng — chỉ nhân hệ số, không sửa file)")
        self.match.setChecked(True)
        self.blind = QCheckBox("Nghe mù: ẩn bản nào là bản nào (đổi chỗ ngẫu nhiên)")
        self.blind.toggled.connect(lambda on: self._blind(on))
        f.addRow("", self.match)
        f.addRow("", self.blind)
        v.addLayout(f)
        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels(["", "A", "B"])
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        v.addWidget(self.tbl, 1)
        r = QHBoxLayout()
        self.b_a = _btn("▶ A (phím 1)", lambda: self.play("A"))
        self.b_b = _btn("▶ B (phím 2)", lambda: self.play("B"))
        r.addWidget(self.b_a)
        r.addWidget(self.b_b)
        r.addWidget(_btn("⇄ A rồi B (phím 3)", self.play_both))
        r.addWidget(_btn("■ Dừng", self.stop))
        v.addLayout(r)
        r2 = QHBoxLayout()
        self.pref = QLabel("")
        r2.addWidget(self.pref, 1)
        self.b_pa = _btn("A hay hơn", lambda: self.prefer("A"))
        self.b_pb = _btn("B hay hơn", lambda: self.prefer("B"))
        r2.addWidget(self.b_pa)
        r2.addWidget(self.b_pb)
        r2.addWidget(_btn("Như nhau", lambda: self.prefer("=")))
        r2.addWidget(_btn("Đóng", self.accept))
        v.addLayout(r2)
        for key, fn in ((Qt.Key.Key_1, lambda: self.play("A")), (Qt.Key.Key_2, lambda: self.play("B")),
                        (Qt.Key.Key_3, self.play_both)):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)
        self._swap = False
        self._rnd = random.Random()
        self._fill()

    def ids(self) -> dict:
        a, b = self.ca.currentData(), self.cb.currentData()
        return {"A": b, "B": a} if self._swap else {"A": a, "B": b}

    def _blind(self, on: bool):
        self._swap = self._rnd.random() < 0.5 if on else False
        self.pref.setText("Nghe mù: A/B đã được trộn — chọn bản hay hơn rồi mới biết là bản nào." if on else "")
        self._fill()

    def _fill(self):
        if not hasattr(self, "tbl"):           # tín hiệu combo lúc đang dựng hộp thoại: bảng chưa có, __init__ sẽ gọi lại
            return
        ids = self.ids()
        tk = {t["id"]: t for t in self.takes}
        rows = [("Điểm", lambda t: f"{(t.get('score') or {}).get('score', 0):.0f}/100"),
                ("Kết luận", lambda t: QC_LABELS.get((t.get("qc") or {}).get("result"), "?"))]
        for k, lab in QL.ASPECTS.items():
            rows.append((lab, lambda t, k=k: (lambda a: f"{QL.GRADE_LABELS.get(a['grade'], a['grade'])} — {a['value']}")(
                (t.get("qc") or {}).get("aspects", {}).get(k, {"grade": "unknown", "value": ""}))))
        rows.append(("Thời lượng", lambda t: f"{t['metrics']['duration']:.2f} s"))
        hide = self.blind.isChecked()
        self.tbl.setRowCount(len(rows))
        for i, (lab, fn) in enumerate(rows):
            self.tbl.setItem(i, 0, QTableWidgetItem(lab))
            for j, side in ((1, "A"), (2, "B")):
                t = tk[ids[side]]
                txt = "(ẩn khi nghe mù)" if hide else fn(t)
                self.tbl.setItem(i, j, QTableWidgetItem(txt))
        self.ca.setEnabled(not hide)
        self.cb.setEnabled(not hide)

    def _path(self, side: str):
        return self.vp.export_take_temp(self.sid, self.ids()[side], match_level=self.match.isChecked())

    def play(self, side: str):
        self._queue = []
        self._start(side)

    def _start(self, side: str):
        try:
            p = self._path(side)
        except Exception as e:
            QMessageBox.warning(self, "So sánh A/B", str(e))
            return
        for b, s in ((self.b_a, "A"), (self.b_b, "B")):
            b.setText(("● " if s == side else "▶ ") + f"{s} (phím {1 if s == 'A' else 2})")
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(str(p)))
            self.player.play()

    def play_both(self):
        self._queue = ["B"]
        self._start("A")

    def _status(self, st):
        if HAVE_MM and st == QMediaPlayer.MediaStatus.EndOfMedia and self._queue:
            nxt = self._queue.pop(0)
            QTimer.singleShot(400, lambda: self._start(nxt))

    def stop(self):
        self._queue = []
        if self.player:
            self.player.stop()

    def prefer(self, side: str):
        ids = self.ids()
        tk = {t["id"]: t for t in self.takes}
        if side == "=":
            msg = "Bạn thấy hai bản như nhau."
        else:
            win = tk[ids[side]]
            msg = (f"Bạn chọn {side}: bản thu lúc {win['created'][11:19]} "
                   f"({(win.get('score') or {}).get('score', 0):.0f} điểm).")
        if self.blind.isChecked():
            msg += f"  [Lộ diện: A = {tk[ids['A']]['created'][11:19]}, B = {tk[ids['B']]['created'][11:19]}]"
        self.pref.setText(msg + "  Muốn dùng bản này: chọn nó trong danh sách rồi bấm Duyệt.")
        self.vp.log_event(f"A/B {self.sid}: A={ids['A']} B={ids['B']} -> {side}" + (" (nghe mù)" if self.blind.isChecked() else ""))
        if self.blind.isChecked():
            self.blind.blockSignals(True)
            self.blind.setChecked(False)
            self.blind.blockSignals(False)
            self._swap_shown = self._swap
            self._fill()

    def closeEvent(self, ev):
        self.stop()
        if self.player:
            self.player.setSource(QUrl())
        super().closeEvent(ev)

    def accept(self):
        self.stop()
        if self.player:
            self.player.setSource(QUrl())
        super().accept()


class VoiceStudioDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Giọng của tôi — Voice Dataset Studio")
        self.resize(1280, 820)
        self.vp: VS.VoiceProfile | None = None
        self.sid: str | None = None
        self.rec = Recorder(self._on_level) if HAVE_MM else None
        self.player = self.audio_out = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio_out = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio_out)
        root = QVBoxLayout(self)
        # ---- hồ sơ
        top = QHBoxLayout()
        top.addWidget(QLabel("Hồ sơ giọng:"))
        self.profiles = QComboBox()
        self.profiles.setMinimumWidth(320)
        self.profiles.currentIndexChanged.connect(lambda *_: self._open_selected())
        top.addWidget(self.profiles)
        top.addWidget(_btn("Hồ sơ mới…", self.new_profile))
        top.addWidget(_btn("Thu hồi đồng ý", self.revoke, tip="Khóa hồ sơ: không thu / duyệt / xuất thêm"))
        top.addWidget(_btn("Xóa hồ sơ…", self.delete_profile, tip="Xóa HẲN mọi bản thu (không hoàn tác)"))
        top.addWidget(_btn("KLACUT Voice V2 – Fine-tune…", self.open_voice_v2, primary=True,
                           tip="Tạo giọng bằng VoxCPM2 fine-tune trên máy phụ, nghe thử, đưa vào Timeline"))
        top.addStretch(1)
        self.mic = QLabel("")
        self.mic.setObjectName("hint")
        top.addWidget(self.mic)
        root.addLayout(top)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        root.addWidget(self.progress)
        self.stats = QLabel("")
        self.stats.setWordWrap(True)
        self.stats.setObjectName("hint")
        root.addWidget(self.stats)
        sp = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(sp, 1)
        # ---- trái: danh sách câu
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        fr = QHBoxLayout()
        self.f_status = QComboBox()
        for k, lab in (("all", "Tất cả"), ("todo", "Chưa thu"), ("recorded", "Chờ duyệt"), ("approved", "Đã duyệt"),
                       ("problem", "Nghiêm trọng / không đạt"), ("minor", "Chấp nhận được (có lưu ý)"),
                       ("better", "Có bản tốt hơn bản đã duyệt"), ("cer_fail", "Lời lệch (CER > 15%)"),
                       ("no_asr", "Chưa kiểm tra Whisper"), ("rejected", "Đã loại")):
            self.f_status.addItem(lab, k)
        self.f_style = QComboBox()
        self.f_style.addItem("Mọi phong cách", "")
        for k, lab in STYLE_LABELS.items():
            self.f_style.addItem(lab, k)
        self.f_status.currentIndexChanged.connect(lambda *_: self.fill_table())
        self.f_style.currentIndexChanged.connect(lambda *_: self.fill_table())
        fr.addWidget(self.f_status)
        fr.addWidget(self.f_style)
        lv.addLayout(fr)
        t = self.table = QTableWidget(0, 6)
        t.setHorizontalHeaderLabels(["Câu", "Phong cách", "Lời", "Trạng thái", "Kiểm tra", "Điểm"])
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)            # để Space / Enter là phím tắt thu / duyệt
        t.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for i, w in ((0, 60), (1, 110), (3, 120), (4, 110), (5, 56)):
            t.setColumnWidth(i, w)
        t.currentCellChanged.connect(lambda *_: self._select_from_table())
        lv.addWidget(t)
        lr = QHBoxLayout()
        lr.addWidget(_btn("Thêm kịch bản…", self.add_script, tip="Dán đoạn văn của bạn (vd. lời bán hàng hay dùng), tự tách câu"))
        lr.addWidget(_btn("Nhập bản thu có sẵn…", self.import_folder, tip="Thư mục có metadata.csv (file.wav|lời)"))
        lv.addLayout(lr)
        sp.addWidget(left)
        # ---- phải: câu đang thu
        right = QWidget()
        rv = QVBoxLayout(right)
        self.cur_info = QLabel("")
        self.cur_info.setObjectName("hint")
        rv.addWidget(self.cur_info)
        self.cur_text = QLabel("Chọn hoặc tạo một hồ sơ giọng để bắt đầu.")
        self.cur_text.setWordWrap(True)
        self.cur_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f = QFont()
        f.setPointSize(22)
        self.cur_text.setFont(f)
        self.cur_text.setMinimumHeight(110)
        self.cur_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rv.addWidget(self.cur_text)
        tip = QLabel("Đọc tự nhiên như khi bạn quay video thật · cách mic 15–25 cm · phòng yên tĩnh · chờ ~0,5 s rồi mới đọc "
                     "và dừng ~0,5 s sau khi đọc xong · đọc SAI chữ nào thì thu lại (lời phải khớp 100%).")
        tip.setWordWrap(True)
        tip.setObjectName("hint")
        rv.addWidget(tip)
        orow = QHBoxLayout()
        orow.addWidget(QLabel("Nhịp đọc mục tiêu:"))
        self.pace = QComboBox()
        for k, (lab, lo, hi) in PACES.items():
            self.pace.addItem(f"{lab}" + (f" ({lo:g}–{hi:g} âm tiết/giây)" if hi else ""), k)
        self.pace.currentIndexChanged.connect(lambda *_: (self._save_settings(), self.show_sentence(select_take=self._take_id())))
        orow.addWidget(self.pace)
        self.auto_next = QCheckBox("Tự sang câu tiếp khi bản thu dùng được")
        self.auto_next.setToolTip("Thu liên tục cho nhanh. KHÔNG tự duyệt — duyệt sau ở bộ lọc 'Chờ duyệt' (Enter).")
        self.auto_asr = QCheckBox(f"Tự kiểm tra lời (Whisper) mỗi {AUTO_ASR_EVERY} bản thu")
        self.auto_asr.setChecked(True)
        for cb in (self.auto_next, self.auto_asr):
            cb.toggled.connect(lambda *_: self._save_settings())
            orow.addWidget(cb)
        orow.addStretch(1)
        rv.addLayout(orow)
        self.sess = QLabel("")
        self.sess.setWordWrap(True)
        rv.addWidget(self.sess)
        self.meter = QProgressBar()
        self.meter.setRange(0, 600)
        self.meter.setFormat("Mức micro")
        rv.addWidget(self.meter)
        rr = QHBoxLayout()
        self.b_rec = _btn("● Thu (Space)", self.toggle_record, primary=True)
        rr.addWidget(self.b_rec)
        rr.addWidget(_btn("Nhập file cho câu này…", self.import_file))
        rr.addWidget(_btn("Đo tiếng nền phòng (3 s)", self.room_tone,
                          tip="Ngồi im 3 giây để đo tiếng ồn phòng + ù điện, kèm SNR dự kiến"))
        rr.addWidget(_btn("◀ Câu trước", lambda: self.step(-1)))
        rr.addWidget(_btn("Câu sau ▶", lambda: self.step(1)))
        rv.addLayout(rr)
        g = QGroupBox("Các lần thu của câu này — xếp hạng tự động (không bao giờ ghi đè, không tự đổi bản đã duyệt)")
        gv = QVBoxLayout(g)
        self.takes = QListWidget()
        self.takes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.takes.setMaximumHeight(130)
        self.takes.currentRowChanged.connect(lambda *_: self._show_take())
        gv.addWidget(self.takes)
        sr = QHBoxLayout()
        self.sugg = QLabel("")
        self.sugg.setWordWrap(True)
        sr.addWidget(self.sugg, 1)
        self.b_sugg = _btn("Chọn bản đề xuất", self.pick_suggested, tip="Chỉ CHỌN để nghe / xem — muốn dùng thì bấm Duyệt")
        sr.addWidget(self.b_sugg)
        gv.addLayout(sr)
        # 4 mặt chất lượng hiển thị riêng
        qg = QGridLayout()
        qg.setHorizontalSpacing(10)
        self.q_rows = {}
        for r, (k, lab) in enumerate(list(QL.ASPECTS.items()) + [("other", "Khác")]):
            name = QLabel(lab)
            name.setStyleSheet("font-weight:600")
            chip = QLabel("—")
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chip.setMinimumWidth(118)
            val = QLabel("")
            val.setWordWrap(True)
            qg.addWidget(name, r, 0)
            qg.addWidget(chip, r, 1)
            qg.addWidget(val, r, 2)
            self.q_rows[k] = (chip, val)
        qg.setColumnStretch(2, 1)
        gv.addLayout(qg)
        self.take_detail = QPlainTextEdit()
        self.take_detail.setReadOnly(True)
        self.take_detail.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.take_detail.setFixedHeight(96)
        gv.addWidget(self.take_detail)
        ag = QGroupBox("Hướng dẫn micro theo số đo bản này")
        av = QVBoxLayout(ag)
        self.advice = QPlainTextEdit()
        self.advice.setReadOnly(True)
        self.advice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.advice.setFixedHeight(92)
        av.addWidget(self.advice)
        gv.addWidget(ag)
        tr = QHBoxLayout()
        tr.addWidget(_btn("▶ Nghe (P)", self.play))
        tr.addWidget(_btn("So sánh A/B…", self.compare_ab, tip="Nghe luân phiên 2 bản của cùng câu, đã cân âm lượng, có chế độ nghe mù"))
        tr.addWidget(_btn("✓ Duyệt (Enter)", self.approve, primary=True))
        tr.addWidget(_btn("✗ Loại", self.reject))
        tr.addWidget(_btn("Thu lại (R)", self.rerecord))
        tr.addWidget(_btn("Xóa bản thu", self.delete_take))
        gv.addLayout(tr)
        rv.addWidget(g, 1)
        rscroll = QScrollArea()                               # màn hình thấp vẫn xem đủ (cuộn dọc)
        rscroll.setWidgetResizable(True)
        rscroll.setFrameShape(QFrame.Shape.NoFrame)
        rscroll.setWidget(right)
        sp.addWidget(rscroll)
        sp.setSizes([560, 720])
        # ---- dưới: kiểm tra / chia / xuất
        bot = QHBoxLayout()
        bot.addWidget(_btn("Kiểm tra lời bằng Whisper", self.asr_start,
                           tip="Whisper có sẵn trong máy nghe lại từng bản thu, so với lời (WER/CER). Không tải mô hình mới."))
        bot.addWidget(_btn("Kiểm tra lại tất cả", self.asr_all,
                           tip="Chạy lại Whisper cho MỌI bản thu (GPU nếu có). Chỉ cập nhật kết quả kiểm tra, không đổi bản thu / duyệt."))
        bot.addWidget(_btn("Hủy kiểm tra", self.asr_cancel))
        bot.addWidget(_btn("Chia train / val / test", self.split,
                           tip="Chỉ chia câu đã duyệt. Câu vào test bị KHÓA, câu gần giống nhau luôn cùng tập (chống rò rỉ)."))
        bot.addWidget(_btn("Xuất bộ dữ liệu…", self.export,
                           tip="WAV 48 kHz + metadata.csv (file|lời) theo train/val/test — để huấn luyện ở Phase B/C. KHÔNG mã hóa."))
        bot.addWidget(_btn("Đánh giá giọng AI…", self.open_eval,
                           tip="Nghe thử / so sánh giọng thật, clone tức thì và LoRA; từ điển phát âm. Không đổi video / lồng tiếng."))
        bot.addStretch(1)
        self.asr_lbl = QLabel("")
        bot.addWidget(self.asr_lbl)
        root.addLayout(bot)
        # ---- phím tắt
        for key, fn in ((Qt.Key.Key_Space, self.toggle_record), (Qt.Key.Key_Return, self.approve),
                        (Qt.Key.Key_Enter, self.approve), (Qt.Key.Key_R, self.rerecord), (Qt.Key.Key_P, self.play),
                        (Qt.Key.Key_Left, lambda: self.step(-1)), (Qt.Key.Key_Right, lambda: self.step(1))):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(fn)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(200)
        self._asr_tick = 0
        self.mic.setText("Micro: " + Recorder.device_name())
        self._load_settings()
        self.reload_profiles()

    # ------------------------------------------------------------ tiện ích
    def _warn(self, e) -> None:
        QMessageBox.warning(self, "Giọng của tôi", str(e))

    def _need(self) -> bool:
        if self.vp is None:
            QMessageBox.information(self, "Giọng của tôi", "Bấm 'Hồ sơ mới…' để tạo hồ sơ giọng trước.")
            return False
        return True

    def _editable(self, quiet: bool = False) -> bool:
        """False khi bộ dữ liệu đã ĐÓNG BĂNG: chỉ nghe / xem / xuất, không thu / duyệt / xóa / sửa."""
        if not self._need():
            return False
        fi = self.vp.freeze_info()
        if fi is None:
            return True
        if not quiet:
            QMessageBox.information(self, "Bộ dữ liệu đã đóng băng",
                                    f"Bộ dữ liệu giọng đã được CHỐT lúc {fi.get('frozen_at')} để huấn luyện.\n"
                                    "Không thu thêm, duyệt, xóa hay sửa kịch bản được — chỉ nghe / xem / xuất.\n"
                                    "(Mở băng: tools\\voice_freeze_dataset.py --unfreeze --reason \"...\")")
        return False

    def reload_profiles(self, select: str | None = None):
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for p in VS.list_profiles():
            lab = f"{p['name']} — {p['owner']}" + ("" if p["consent_valid"] else "  [ĐÃ THU HỒI]")
            self.profiles.addItem(lab, p["id"])
        if select:
            i = self.profiles.findData(select)
            if i >= 0:
                self.profiles.setCurrentIndex(i)
        self.profiles.blockSignals(False)
        self._open_selected()

    def _open_selected(self):
        pid = self.profiles.currentData()
        if self.vp is not None:
            self.vp.cleanup_temp()
        self.vp = VS.VoiceProfile.open(pid) if pid else None
        if self.vp is not None:
            try:
                self.vp.ensure_qc_current()
            except Exception as e:
                self._warn(f"Không chấm lại được theo luật kiểm tra mới: {e}")
        self.sid = None
        self.refresh()

    def refresh(self):
        self.fill_stats()
        self.fill_table()
        self.show_sentence()

    def fill_stats(self):
        if self.vp is None:
            self.stats.setText("")
            self.progress.setValue(0)
            self.progress.setFormat("—")
            return
        st = self.vp.stats()
        self.progress.setValue(int((st["progress"] or 0) * 1000))
        self.progress.setFormat(f"Đã duyệt {st['approved_minutes']:.1f} / {st['target_minutes']:.0f} phút")
        s, q, cov = st["status"], st["qc"], st["coverage_approved"]
        styles = " · ".join(f"{STYLE_LABELS.get(k, k)} {v['approved']}/{v['sentences']}" for k, v in st["per_style"].items())
        self.stats.setText(
            f"{st['sentences']} câu (kịch bản ≈ {st['script_minutes_estimate']} phút) · đã duyệt {s['approved']} · chờ duyệt "
            f"{s['recorded']} · chưa thu {s['todo']} · đã thu tổng {st['recorded_minutes']:.1f} phút  |  bản thu: đạt {q['pass']}, "
            f"chấp nhận được {q['minor']}, nghiêm trọng {q['major']}, không đạt {q['fail']}  |  câu đã duyệt phủ: "
            f"{sum(1 for v in cov['tones'].values() if v)}/6 thanh, {len(cov['initials_covered'])}/{cov['initials_total']} phụ âm đầu, "
            f"{cov['rhymes_covered']}/{cov['rhymes_common_total']} vần thông dụng\n{styles}" + (
                f"\nMốc bộ dữ liệu ({'bản đã duyệt' if ref['basis'] == 'approved' else 'mọi bản'}, {ref['n']} bản): giọng "
                f"{ref['speech_level_db']:.0f} dBFS · nền {ref['noise_floor_db']:.0f} dBFS · SNR {ref['snr_db']:.0f} dB · đỉnh {ref['peak_dbfs']:.0f} dBFS"
                if (ref := st.get("reference")) else "") + (
                f"\n🔒 BỘ DỮ LIỆU ĐÃ ĐÓNG BĂNG lúc {fi['frozen_at']} để huấn luyện — chỉ nghe / xem / xuất, không thu / duyệt / xóa."
                if (fi := self.vp.freeze_info()) else ""))

    def fill_table(self):
        t = self.table
        prev_row = t.currentRow()
        t.blockSignals(True)
        t.setRowCount(0)
        if self.vp is None:
            t.blockSignals(False)
            return
        want, style = self.f_status.currentData(), self.f_style.currentData()
        d = self.vp.data()["sentences"]
        sel = -1
        for s in self.vp.script():
            e = d.get(s["id"]) or {}
            st = e.get("status", "todo")
            take = self._best_take(e)
            qc = ((take or {}).get("qc") or {}).get("result")
            if style and s["style"] != style:
                continue
            if want == "problem" and qc not in ("major", "fail"):
                continue
            if want == "minor" and qc != "minor":
                continue
            if want == "better" and (QL.suggestion(e) or {}).get("action") != "switch":
                continue
            if want == "cer_fail" and not any(i["code"] == "transcript" and i["level"] == "fail"
                                              for i in ((take or {}).get("qc") or {}).get("issues", [])):
                continue
            if want == "no_asr" and not any(not t.get("asr") and t["status"] != "rejected" for t in e.get("takes", [])):
                continue
            if want not in ("all", "problem", "minor", "better", "cer_fail", "no_asr") and st != want:
                continue
            r = t.rowCount()
            t.insertRow(r)
            it = QTableWidgetItem(s["id"])
            it.setData(Qt.ItemDataRole.UserRole, s["id"])
            t.setItem(r, 0, it)
            t.setItem(r, 1, QTableWidgetItem(STYLE_LABELS.get(s["style"], s["style"])))
            t.setItem(r, 2, QTableWidgetItem(s["text"]))
            t.setItem(r, 3, QTableWidgetItem(STATUS_LABELS.get(st, st) + (f" ({len(e.get('takes', []))})" if e.get("takes") else "")))
            qi = QTableWidgetItem(QC_LABELS.get(qc, "") if qc else "")
            if qc:
                qi.setForeground(_qcolor(qc))
            t.setItem(r, 4, qi)
            sc = ((take or {}).get("score") or {}).get("score")
            si = QTableWidgetItem(f"{sc:.0f}" if sc is not None else "")
            if (QL.suggestion(e) or {}).get("action") == "switch":
                si.setText(si.text() + " ★")
                si.setToolTip("Có bản thu tốt hơn bản đã duyệt")
            t.setItem(r, 5, si)
            if s["id"] == self.sid:
                sel = r
        t.blockSignals(False)
        if sel < 0 and t.rowCount():                       # câu cũ không còn trong bộ lọc -> câu ở cùng vị trí
            sel = min(max(prev_row, 0), t.rowCount() - 1)
        if sel >= 0:
            t.selectRow(sel)
            self.sid = t.item(sel, 0).data(Qt.ItemDataRole.UserRole)
        else:
            self.sid = None

    @staticmethod
    def _best_take(e: dict):
        tk = e.get("takes") or []
        if e.get("chosen"):
            return next((x for x in tk if x["id"] == e["chosen"]), None)
        live = [x for x in tk if x["status"] != "rejected"]
        return live[-1] if live else None

    def _select_from_table(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        if it:
            self.sid = it.data(Qt.ItemDataRole.UserRole)
            self.show_sentence()

    def step(self, delta: int):
        if self.rec and self.rec.active:
            return
        n = self.table.rowCount()
        if not n:
            return
        r = max(0, min(n - 1, self.table.currentRow() + delta))
        self.table.selectRow(r)

    def show_sentence(self, select_take: str | None = None):
        self.takes.blockSignals(True)
        self.takes.clear()
        self.takes.blockSignals(False)
        self.take_detail.clear()
        self._clear_quality()
        if self.vp is None or not self.sid:
            self.sugg.setText("")
            self.b_sugg.setEnabled(False)
            self.cur_text.setText("Chọn hoặc tạo một hồ sơ giọng để bắt đầu." if self.vp is None else "Hết câu theo bộ lọc này.")
            self.cur_info.setText("")
            return
        s = self.vp.sentence(self.sid)
        e = self.vp.data()["sentences"].get(self.sid) or {}
        self.cur_text.setText(s["text"])
        sp = self.vp.data().get("splits", {}).get(self.sid)
        self.cur_info.setText(f"{s['id']} · {STYLE_LABELS.get(s['style'], s['style'])} · "
                              f"{STATUS_LABELS.get(e.get('status', 'todo'))}" + (f" · tập {sp}" + (" (khóa)" if sp == "test" else "")
                                                                                  if sp else "") + self._pace_hint(s["text"]))
        sg = QL.suggestion(e) if e.get("takes") else None
        self._sugg = sg
        order = (sg or {}).get("order", [])
        pick = 0
        for i, tk in enumerate(e.get("takes", [])):
            qc = (tk.get("qc") or {}).get("result", "")
            pos = order.index(tk["id"]) + 1 if tk["id"] in order else None
            it = QListWidgetItem(_take_label(tk, pos, sg is not None and sg["best"] == tk["id"] and sg["action"] != "rerecord",
                                             tk["id"] == e.get("chosen")))
            it.setData(Qt.ItemDataRole.UserRole, tk["id"])
            it.setForeground(_qcolor(qc))
            if (tk.get("score") or {}).get("penalties"):
                it.setToolTip("Trừ điểm: " + ", ".join(f"{k} −{v:g}" for k, v in tk["score"]["penalties"].items()))
            self.takes.addItem(it)
            if tk["id"] == (select_take or e.get("chosen")):
                pick = i
            elif not select_take and not e.get("chosen"):
                pick = i
        if sg:
            col = {"switch": "#d84315", "rerecord": "#c62828", "approve": "#1565c0"}.get(sg["action"], "#2e7d32")
            self.sugg.setText(f"<span style='color:{col}'>★ {sg['msg']}</span>")
        else:
            self.sugg.setText("")
        self.b_sugg.setEnabled(bool(sg) and sg["action"] in ("switch", "approve"))
        if self.takes.count():
            self.takes.setCurrentRow(pick)

    def _take_id(self) -> str | None:
        it = self.takes.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _clear_quality(self):
        for chip, val in self.q_rows.values():
            chip.setText("—")
            chip.setStyleSheet("")
            val.setText("")
        self.advice.clear()

    def _set_chip(self, key, grade, text):
        chip, val = self.q_rows[key]
        chip.setText(QL.GRADE_LABELS.get(grade, grade))
        chip.setStyleSheet(f"background:{GRADE_COLORS.get(grade, '#757575')};color:white;border-radius:4px;padding:2px 6px")
        val.setText(text)

    def _show_take(self):
        tid = self._take_id()
        self._clear_quality()
        if not tid or not self.vp:
            self.take_detail.clear()
            return
        d = self.vp.data()
        e = d["sentences"].get(self.sid) or {}
        tk = next((x for x in e.get("takes", []) if x["id"] == tid), None)
        if not tk:
            return
        m, qc = tk["metrics"], tk.get("qc") or {}
        for k, a in (qc.get("aspects") or {}).items():
            msgs = "; ".join(a.get("msgs") or [])
            self._set_chip(k, a["grade"], a["value"] + (f"\n{msgs}" if msgs else ""))
        other = [i for i in qc.get("issues", []) if i.get("aspect") == "other"]
        og = QL._worst(*[i["level"] for i in other if i["level"] != "info"]) if any(i["level"] != "info" for i in other) else (
            "ok" if other else "good")
        self._set_chip("other", og, "; ".join(i["msg"] for i in other) or
                       f"dài {m['duration']:.1f}s · tốc độ {m['speech_rate_sps'] or '-'} âm tiết/s · nghỉ dài nhất {m['longest_pause']:.2f}s")
        sc = tk.get("score") or {}
        lines = [f"Kết luận: {QC_LABELS.get(qc.get('result'), '?')} · {sc.get('score', 0):.0f}/100 điểm"
                 + ("  (duyệt cưỡng bức)" if tk.get("forced") else "")]
        sev = [i for i in qc.get("issues", []) if i["level"] in ("fail", "major")]
        ok = [i for i in qc.get("issues", []) if i["level"] == "minor"]
        if sev:
            lines.append("Nghiêm trọng: " + " | ".join(i["msg"] for i in sev))
        if ok:
            lines.append("Chấp nhận được: " + " | ".join(i["msg"] for i in ok))
        if tk.get("asr"):
            lines.append(f"Whisper nghe: “{tk['asr']['heard']}”")
        if sc.get("penalties"):
            lines.append("Trừ điểm: " + ", ".join(f"{k} −{v:g}" for k, v in sc["penalties"].items()))
        if tk.get("note"):
            lines.append(f"Ghi chú: {tk['note']}")
        self.take_detail.setPlainText("\n".join(lines))
        self.advice.setPlainText("\n".join("• " + x for x in QL.mic_advice(m, self.vp.reference(d))))

    def pick_suggested(self):
        sg = getattr(self, "_sugg", None)
        if not sg:
            return
        for i in range(self.takes.count()):
            if self.takes.item(i).data(Qt.ItemDataRole.UserRole) == sg["best"]:
                self.takes.setCurrentRow(i)
                return

    def compare_ab(self):
        if not self.vp or not self.sid:
            return
        e = self.vp.data()["sentences"].get(self.sid) or {}
        live = [t for t in e.get("takes", []) if t["status"] != "rejected"]
        if len(live) < 2:
            QMessageBox.information(self, "So sánh A/B", "Câu này cần ít nhất 2 bản thu (chưa bị loại) để so sánh.")
            return
        if self.player:
            self.player.stop()
        dlg = ABDialog(self.vp, self.sid, self._take_id(), self)
        dlg.exec()
        self.show_sentence(select_take=self._take_id())

    def room_tone(self):
        if not self._need():
            return
        if self.rec is None or self.rec.active:
            return
        if QMessageBox.information(self, "Đo tiếng nền phòng", "Bấm OK rồi NGỒI IM, không nói, trong 3 giây "
                                   "(để micro ở vị trí thu bình thường).", QMessageBox.StandardButton.Ok |
                                   QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Ok:
            return
        try:
            if self.player:
                self.player.stop()
            self.rec.start()
        except Exception as e:
            self._warn(e)
            return
        self.cur_info.setText("● ĐANG ĐO TIẾNG NỀN — giữ im lặng 3 giây…")
        QTimer.singleShot(3000, self._room_tone_done)

    def _room_tone_done(self):
        pcm = self.rec.stop() if self.rec and self.rec.active else None
        self.meter.setValue(0)
        if pcm is None:
            return
        ref = self.vp.reference() if self.vp else None
        try:
            r = QL.room_tone(pcm[int(0.3 * Q.SR):], Q.SR, ref["speech_level_db"] if ref else None)
        except Exception as e:
            self._warn(e)
            return
        self.show_sentence(select_take=self._take_id())
        QMessageBox.information(self, "Tiếng nền phòng",
                                f"Nền phòng: {r['noise_floor_db']:.0f} dBFS"
                                + (f" · SNR dự kiến {r['expected_snr_db']:.0f} dB (với mức giọng bộ dữ liệu)" if "expected_snr_db" in r else "")
                                + (f" · ù điện {r['hum_ratio']:.0%}" if r["hum_ratio"] > 0.1 else "")
                                + "\n\n" + "\n".join("• " + a for a in r["advice"]))

    # ------------------------------------------------------------ thu âm
    def _on_level(self, peak: float):
        import math
        import time as _t
        db = 20 * math.log10(max(peak, 1e-6))
        now = _t.monotonic()
        hist = [(t0, v) for t0, v in getattr(self, "_peaks", []) if now - t0 < 1.5] + [(now, db)]
        self._peaks = hist
        mx = max(v for _, v in hist)                              # đỉnh 1,5 s gần nhất (không nhấp nháy theo khoảng lặng)
        self.meter.setValue(int(max(0.0, db + 60) * 10))
        hint = ("  — QUÁ TO, giảm gain!" if mx > -1 else "  — sát trần, giảm gain 3 dB" if mx > -3 else
                "  — tốt" if mx >= -18 else "  — đỉnh nhỏ (vẫn dùng được nếu nền sạch)" if mx >= -30 else "")
        self.meter.setFormat(f"Mức micro {db:.0f} dBFS · đỉnh gần nhất {mx:.0f} dBFS{hint}")

    def toggle_record(self):
        if not self.sid or not (self.rec and self.rec.active) and not self._editable():
            return
        if self.rec is None:
            self._warn("Bản PySide6 này thiếu QtMultimedia nên không thu được mic. Dùng 'Nhập file cho câu này…'.")
            return
        if self.rec.active:
            pcm = self.rec.stop()
            self.b_rec.setText("● Thu (Space)")
            self.meter.setValue(0)
            if pcm is None or len(pcm) < Q.SR * 0.3:
                self._warn("Bản thu quá ngắn — bỏ qua.")
                return
            try:
                tk = self.vp.add_take(self.sid, pcm, source="mic")
            except Exception as e:
                self._warn(e)
                return
            self._after_take(tk)
            return
        try:
            self.vp.require_consent()
            if self.player:
                self.player.stop()
            self.rec.start()
        except Exception as e:
            self._warn(e)
            return
        self.b_rec.setText("■ Dừng (Space)")

    def rerecord(self):
        if self.rec and not self.rec.active:
            self.toggle_record()

    def import_file(self):
        if not self._editable() or not self.sid:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Chọn bản thu cho câu này", "", "Âm thanh (*.wav *.flac *.mp3 *.m4a *.ogg)")
        if p:
            try:
                tk = self.vp.import_audio(self.sid, p)
            except Exception as e:
                self._warn(e)
                return
            self.fill_stats()
            self.fill_table()
            self.show_sentence(select_take=tk["id"])

    def import_folder(self):
        if not self._editable():
            return
        d = QFileDialog.getExistingDirectory(self, "Thư mục có metadata.csv (file.wav|lời)")
        if d:
            try:
                r = self.vp.import_folder(d)
            except Exception as e:
                self._warn(e)
                return
            QMessageBox.information(self, "Nhập bản thu", f"Đã nhập {r['imported']}/{r['rows']} file. Thiếu {len(r['missing'])}, "
                                    f"lỗi {len(r['errors'])}." + ("\n" + "\n".join(r["errors"][:8]) if r["errors"] else ""))
            self.refresh()

    # ------------------------------------------------------------ nghe / duyệt
    def play(self):
        tid = self._take_id()
        if not tid or not self.vp:
            return
        try:
            path = self.vp.export_take_temp(self.sid, tid)
        except Exception as e:
            self._warn(e)
            return
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.play()
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def approve(self):
        tid = self._take_id()
        if not tid or not self.vp or (self.rec and self.rec.active) or not self._editable():
            return
        tk = self.vp.take(self.sid, tid)
        if (tk.get("qc") or {}).get("result") == "major":
            msg = "; ".join(i["msg"] for i in tk["qc"]["issues"] if i["level"] == "major")
            if QMessageBox.question(self, "Cảnh báo nghiêm trọng", f"Bản này có cảnh báo NGHIÊM TRỌNG:\n{msg}\n\n"
                                    "Vẫn duyệt? (nên thu lại)") != QMessageBox.StandardButton.Yes:
                return
        try:
            self.vp.review(self.sid, tid, "approve")
        except VS.VoiceError as e:
            note, ok = QInputDialog.getText(self, "Bản thu không đạt", f"{e}\n\nVẫn duyệt? Ghi lý do (để trống = không duyệt):")
            if not ok or not note.strip():
                return
            try:
                self.vp.review(self.sid, tid, "approve", note=note.strip(), force=True)
            except Exception as e2:
                self._warn(e2)
                return
        self.fill_stats()
        self.fill_table()
        if self.f_status.currentData() in ("all", "approved"):
            self.step(1)
        else:
            self.show_sentence()

    def reject(self):
        tid = self._take_id()
        if tid and self.vp and self._editable():
            try:
                self.vp.review(self.sid, tid, "reject")
            except Exception as e:
                self._warn(e)
            self.fill_stats()
            self.fill_table()
            self.show_sentence()

    def delete_take(self):
        tid = self._take_id()
        if tid and self.vp and self._editable() and QMessageBox.question(self, "Xóa bản thu", "Xóa hẳn bản thu này?") == QMessageBox.StandardButton.Yes:
            self.vp.delete_take(self.sid, tid)
            self.fill_stats()
            self.fill_table()
            self.show_sentence()

    # ------------------------------------------------------------ hồ sơ
    def new_profile(self):
        dlg = NewProfileDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            vp = VS.VoiceProfile.create(dlg.name.text(), dlg.owner.text(), dlg.scope.text(), dlg.attest.isChecked(),
                                        dlg.target.value(), dlg.builtin.isChecked())
        except Exception as e:
            self._warn(e)
            return
        self.reload_profiles(select=vp.id)

    def revoke(self):
        if self._need() and QMessageBox.question(self, "Thu hồi đồng ý",
                                                 "Thu hồi đồng ý dùng giọng? Hồ sơ sẽ bị khóa (không thu / duyệt / xuất thêm). "
                                                 "Dữ liệu vẫn còn cho tới khi bạn bấm Xóa hồ sơ.") == QMessageBox.StandardButton.Yes:
            reason, _ = QInputDialog.getText(self, "Thu hồi đồng ý", "Lý do (không bắt buộc):")
            self.vp.revoke_consent(reason)
            self.reload_profiles(select=self.vp.id)

    def delete_profile(self):
        if not self._editable():
            return
        pid = self.vp.id
        txt, ok = QInputDialog.getText(self, "Xóa hồ sơ giọng",
                                       f"Xóa HẲN hồ sơ '{self.vp.profile()['name']}' và TOÀN BỘ bản thu? Không hoàn tác được.\n"
                                       f"Gõ lại mã hồ sơ để xác nhận:\n{pid}")
        if not ok:
            return
        if txt.strip() != pid:
            self._warn("Mã không khớp — không xóa.")
            return
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        self.vp.cleanup_temp()
        r = self.vp.delete()
        self.vp = None
        QMessageBox.information(self, "Đã xóa", f"Đã xóa {r['files_deleted']} file của hồ sơ {pid}.")
        self.reload_profiles()

    def add_script(self):
        if not self._editable():
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Thêm kịch bản của bạn")
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Dán lời bạn hay nói khi bán hàng / giới thiệu sản phẩm. Mỗi câu ≤ 30 từ (tự tách). "
                           "Câu trùng được bỏ qua."))
        ed = QPlainTextEdit()
        v.addWidget(ed)
        style = QComboBox()
        for k, lab in STYLE_LABELS.items():
            style.addItem(lab, k)
        style.setCurrentIndex(max(0, style.findData("nguoi_dung")))
        v.addWidget(style)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        dlg.resize(640, 420)
        if dlg.exec() == QDialog.DialogCode.Accepted and ed.toPlainText().strip():
            r = self.vp.import_script_text(ed.toPlainText(), style.currentData())
            QMessageBox.information(self, "Kịch bản", f"Thêm {r['added']} câu (bỏ {r['duplicates_skipped']} câu trùng). "
                                    f"Tổng {r['total']} câu.")
            self.refresh()

    # ------------------------------------------------------------ Whisper / chia / xuất
    def asr_start(self, all_takes: bool = False, quiet: bool = False):
        if not self._editable(quiet=quiet):
            return
        from ..voicestudio import asr_check as AC
        if getattr(self, "_asr_proc", None) is not None and self._asr_proc.poll() is None:
            if not quiet:
                QMessageBox.information(self, "Whisper", "Đang kiểm tra rồi — chờ xong nhé.")
            return
        n = len(AC.pending(self.vp, all_takes))
        if not n:
            if not quiet:
                QMessageBox.information(self, "Whisper", "Mọi bản thu đều đã được kiểm tra.")
            return
        try:
            self._asr_proc = AC.popen(self.vp, all_takes)
        except Exception as e:
            if not quiet:
                self._warn(e)
            return
        self._since_asr = 0
        self.asr_lbl.setText(f"Whisper: đang mở mô hình ({n} bản thu)…")

    def asr_all(self):
        if self._editable() and QMessageBox.question(
                self, "Kiểm tra lại tất cả", "Chạy lại Whisper cho MỌI bản thu? (GPU khoảng 1–3 phút cho 600 bản; CPU lâu hơn nhiều)\n"
                "Chỉ cập nhật kết quả kiểm tra lời — không đổi bản thu, không đổi bản đã duyệt.") == QMessageBox.StandardButton.Yes:
            self.asr_start(all_takes=True)

    # ------------------------------------------------------------ quy trình thu nhanh
    def _pace_range(self):
        lab, lo, hi = PACES.get(self.pace.currentData() or "none", PACES["none"])
        return lab, lo, hi

    def _pace_hint(self, text: str) -> str:
        lab, lo, hi = self._pace_range()
        if not hi:
            return ""
        n = len(V.words(text))
        return f" · {n} âm tiết → đọc khoảng {n / hi:.1f}–{n / lo:.1f} s ({lab.lower()})"

    def _after_take(self, tk: dict):
        """Sau mỗi bản thu: báo nhịp đọc + độ lệch so với bộ dữ liệu, tự kiểm tra lời theo lô, (tuỳ chọn) sang câu tiếp."""
        m = tk["metrics"]
        msgs, color = [], "#2e7d32"
        lab, lo, hi = self._pace_range()
        r = m.get("speech_rate_sps")
        if hi and r:
            if r < lo - 0.3:
                msgs.append(f"Nhịp {r:.1f} âm tiết/s — CHẬM hơn {lab.lower()} ({lo:g}–{hi:g}); đọc nhanh, liền mạch hơn")
                color = "#b26a00"
            elif r > hi + 0.5:
                msgs.append(f"Nhịp {r:.1f} âm tiết/s — hơi nhanh, giữ rõ chữ")
                color = "#b26a00"
            else:
                msgs.append(f"Nhịp {r:.1f} âm tiết/s — đúng nhịp {lab.lower()}")
        ref = self.vp.reference()
        if ref:
            dg = QL.diagnose(m, ref)
            if dg["kind"] != "same":
                msgs.append(f"Lệch bộ dữ liệu {dg['ds']:+.0f} dB: {dg['short']} — giữ nguyên gain & khoảng cách micro")
                color = "#d84315" if abs(dg["ds"]) > 6 else "#b26a00"
        res = (tk.get("qc") or {}).get("result")
        msgs.insert(0, f"Bản vừa thu: {QC_LABELS.get(res, '?')}")
        self.sess.setText(f"<span style='color:{color}'>" + " · ".join(msgs) + "</span>")
        self._since_asr = getattr(self, "_since_asr", 0) + 1
        if self.auto_asr.isChecked() and self._since_asr >= AUTO_ASR_EVERY:
            self.asr_start(quiet=True)
        self.fill_stats()
        self.fill_table()
        if self.auto_next.isChecked() and res in ("pass", "minor"):
            self.step(1)
        else:
            self.show_sentence(select_take=tk["id"])

    @staticmethod
    def _settings_path():
        from ..util import home_dir
        return home_dir() / "voice_studio_settings.json"

    def _save_settings(self):
        if getattr(self, "_loading_settings", False):
            return
        import json
        try:
            self._settings_path().write_text(json.dumps({"pace": self.pace.currentData(), "auto_next": self.auto_next.isChecked(),
                                                         "auto_asr": self.auto_asr.isChecked()}), encoding="utf-8")
        except OSError:
            pass                                               # chỉ là tuỳ chọn giao diện, lỗi ghi không ảnh hưởng dữ liệu

    def _load_settings(self):
        import json
        self._loading_settings = True
        try:
            st = json.loads(self._settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        try:
            self.pace.setCurrentIndex(max(0, self.pace.findData(st.get("pace", "live"))))
            self.auto_next.setChecked(bool(st.get("auto_next", False)))
            self.auto_asr.setChecked(bool(st.get("auto_asr", True)))
        finally:
            self._loading_settings = False

    def asr_cancel(self):
        if self.vp:
            from ..voicestudio import asr_check as AC
            AC.cancel_file(self.vp).write_text("user", encoding="utf-8")

    def _tick(self):
        if self.rec and self.rec.active:
            self.cur_info.setText(f"● ĐANG THU  {self.rec.seconds():.1f}s — bấm Space để dừng")
        self._asr_tick += 1
        if self.vp is None or self._asr_tick % 5:
            return
        import json
        from ..voicestudio import asr_check as AC
        try:
            st = json.loads(AC.job_file(self.vp).read_text(encoding="utf-8"))
        except Exception:
            return
        proc = getattr(self, "_asr_proc", None)
        running = proc is not None and proc.poll() is None
        lab = {"loading": "đang mở mô hình", "running": "đang nghe", "done": "xong", "cancelled": "đã hủy",
               "failed": "LỖI"}.get(st.get("state"), st.get("state"))
        self.asr_lbl.setText(f"Whisper {st.get('device') or ''}: {lab} {st.get('done', 0)}/{st.get('total', 0)} "
                             f"{st.get('msg') or ''}")
        if proc is not None and not running and not (self.rec and self.rec.active):
            self._asr_proc = None
            self.refresh()

    def split(self):
        if not self._editable():
            return
        try:
            m = self.vp.assign_splits()
        except Exception as e:
            self._warn(e)
            return
        c = m["counts"]
        QMessageBox.information(self, "Chia tập", f"train {c['train']} · val {c['val']} · test {c['test']} (test đã khóa)\n"
                                f"Rò rỉ test: {'không' if m['leakage']['ok'] else str(len(m['leakage']['problems'])) + ' chỗ'}")
        self.refresh()

    def export(self):
        if not self._need():
            return
        d = QFileDialog.getExistingDirectory(self, "Thư mục xuất (nên là thư mục trống)")
        if not d:
            return
        if QMessageBox.question(self, "Xuất bộ dữ liệu", "Bản xuất là WAV KHÔNG mã hóa (để huấn luyện). Chỉ xuất ra ổ của bạn "
                                "và xóa khi không dùng. Tiếp tục?") != QMessageBox.StandardButton.Yes:
            return
        norm = QMessageBox.question(
            self, "Chuẩn hóa âm lượng", f"Chuẩn hóa âm lượng các file xuất về mức giọng {QL.EXPORT_TARGET_LEVEL:.0f} dBFS "
            f"(đỉnh ≤ {QL.EXPORT_PEAK_CEIL:.0f} dBFS)?\n\nChỉ nhân MỘT hệ số cho mỗi file — không nén, không limiter, không lọc, "
            "không làm méo giọng. File gốc mã hóa giữ nguyên. (Khuyên dùng: Yes)") == QMessageBox.StandardButton.Yes
        try:
            r = self.vp.export(d, normalize=norm)
        except Exception as e:
            self._warn(e)
            return
        nz = r.pop("normalization", None)
        QMessageBox.information(self, "Đã xuất", "\n".join(f"{k}: {v['count']} câu, {v['minutes']} phút" for k, v in r.items())
                                + (f"\n\nChuẩn hóa: hệ số {nz['gain_db_min']:+.1f} … {nz['gain_db_max']:+.1f} dB; "
                                   f"{nz['limited_by_peak']} file bị giới hạn bởi đỉnh (vẫn không méo)" if nz else "\n\nKhông chuẩn hóa."))

    def open_voice_v2(self):
        """Cửa sổ KLACUT Voice V2 – Fine-tune (module riêng; lỗi không làm hỏng Voice Studio)."""
        dlg = getattr(self, "_voice_v2", None)
        if dlg is None or not dlg.isVisible():
            try:
                from .voice_v2_dialog import VoiceV2Dialog
                dlg = self._voice_v2 = VoiceV2Dialog(self)
            except Exception as e:
                QMessageBox.warning(self, "KLACUT Voice V2", f"Không mở được KLACUT Voice V2: {e}")
                return
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_eval(self):
        if not self._need():
            return
        from .voice_eval_dialog import VoiceEvalDialog
        self._eval_dlg = VoiceEvalDialog(self.vp, self)
        self._eval_dlg.show()

    def closeEvent(self, ev):
        if self.rec and self.rec.active:
            self.rec.stop()
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        if self.vp:
            self.vp.cleanup_temp()
        self.timer.stop()
        super().closeEvent(ev)
