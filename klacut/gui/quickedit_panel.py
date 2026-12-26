"""Workspace KLACUT QUICK EDIT – DỰNG NHANH AI (Mốc 1).

Mở trong chính cửa sổ KLACUT (trang thứ 2 của vùng làm việc trung tâm), quay về Workspace dựng chính bất cứ lúc nào
mà không mất tiến độ. Mọi thay đổi được lưu ngay vào <dự án>/quickedit/qe.json (ghi an toàn), không đụng timeline.

Bước 1 Chọn nguồn · 2 Chọn kiểu dựng · 3 Cấu hình · 4 AI dựng nháp · 5 Xem và duyệt.
Mốc 2: bước 4 phân tích video thật + chọn khoảnh khắc -> EDL; bước 5 xem trước (dựng bằng bộ dựng mặc định từ đúng
EDL), đồng bộ với storyboard; Thay cảnh, Hoàn tác / Làm lại; Tạo sequence = tạo DỰ ÁN KLACUT MỚI (mỗi cảnh 1 clip
chỉnh được, liên kết file gốc); Xuất MP4. Việc nặng chạy nền, có tiến độ thật và nút Hủy.
"""
from __future__ import annotations

import copy
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
                               QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .audio_device import ensure_default, follow_default
from ..quickedit import analyze as AN
from ..quickedit import deep as DP
from ..quickedit import edl as E
from ..quickedit import ingest, modes, store
from ..quickedit import planner as PL
from ..quickedit import sequence as SQ
from ..quickedit import script as SC
from .icons import icon

try:                                             # trình phát bản nháp (thiếu Qt Multimedia -> chỉ mở file ngoài)
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
except ImportError as _e:  # pragma: no cover
    QMediaPlayer = None
    print(f"[KLACUT] Quick Edit: không có Qt Multimedia ({_e}) — xem trước mở bằng trình phát ngoài", file=sys.stderr)

SRC_ROLE = Qt.ItemDataRole.UserRole
ASSET_ROLE = int(Qt.ItemDataRole.UserRole) + 1
MIME_SRC = "application/x-klacut-qe-sources"
LATER = "Chưa triển khai (mốc sau)."
KIND_LABEL = {"video": "Video", "image": "Ảnh", "audio": "Âm thanh"}
STATUS_COLOR = {"ok": "#F2F5FA", "broken": "#F25555", "missing": "#F5A524"}


def _default_tts() -> str:
    from .. import tts_hub as H
    return H.default_engine()


def _fmt_t(x) -> str:
    x = float(x or 0)
    m, s = divmod(x, 60)
    return f"{int(m)}:{s:04.1f}" if m else f"{s:.1f}s"


def src_text(s: dict) -> str:
    parts = [KIND_LABEL.get(s["kind"], s["kind"])]
    if s["kind"] != "image":
        parts.append(_fmt_t(s.get("duration")))
    if s.get("width"):
        parts.append(f"{s['width']}×{s['height']}")
    if s["kind"] == "video" and s.get("fps"):
        parts.append(f"{s['fps']:g} fps")
    if s["status"] == "broken":
        parts = ["LỖI FILE"]
    elif s["status"] == "missing":
        parts = ["THIẾU FILE"]
    return f"{s['name']}\n" + " · ".join(parts)


class _Bridge(QObject):
    progress = Signal(int, int, str)
    done = Signal(object, object)          # (state copy | None, report | Exception)
    thumb = Signal(str, str)               # source id, đường dẫn ảnh
    health = Signal(str, str)              # màu, thông điệp
    job_prog = Signal(float, str)          # 0..1 (âm = không xác định), nhãn
    job_done = Signal(str, object, object)  # tên việc, kết quả, lỗi
    job_item = Signal(str, object)          # kết quả từng nguồn (đọc hiểu) -> lưu dần


class SourceList(QListWidget):
    """Danh sách nguồn: lưới ảnh thu nhỏ, chọn nhiều, kéo file từ Explorer vào, kéo nguồn sang storyboard."""
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(128, 72))
        self.setGridSize(QSize(150, 120))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Snap)   # Static tắt kéo-thả trong IconMode
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def mimeTypes(self):
        return [MIME_SRC, "text/uri-list"]

    def mimeData(self, items):
        md = super().mimeData(items)
        md.setData(MIME_SRC, ",".join(str(i.data(SRC_ROLE)) for i in items).encode())
        return md

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        if e.source() is self:                       # không cho xê dịch ô trong danh sách nguồn
            e.ignore()
            return
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            e.acceptProposedAction()
            self.files_dropped.emit(urls)
        else:
            e.ignore()


class StoryboardList(QListWidget):
    """Storyboard: dải cảnh ngang (track V1 của EDL). Kéo cảnh để đổi chỗ, thả nguồn vào để thêm.
    Thứ tự mới được tính lại từ vị trí thả rồi ghi vào EDL (không dựa vào vị trí ô trên màn hình)."""
    sources_dropped = Signal(list, int)
    reordered = Signal(list)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setIconSize(QSize(112, 63))
        self.setGridSize(QSize(132, 112))
        self.setMovement(QListWidget.Movement.Snap)   # Static tắt kéo-thả trong IconMode
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFixedHeight(140)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def mimeTypes(self):
        return [MIME_SRC] + super().mimeTypes()

    def _index_at(self, pos) -> int:
        it = self.itemAt(pos)
        if it is None:
            return self.count()
        r = self.row(it)
        rect = self.visualItemRect(it)
        return r + 1 if pos.x() > rect.center().x() else r

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME_SRC) or e.source() is self:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(MIME_SRC) or e.source() is self:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        pos = e.position().toPoint()
        if e.source() is self:                       # đổi chỗ trong storyboard
            ids = [self.item(i).data(SRC_ROLE) for i in range(self.count())]
            moving = [it.data(SRC_ROLE) for it in self.selectedItems()]
            at = self._index_at(pos)
            at -= sum(1 for i, x in enumerate(ids) if x in moving and i < at)
            rest = [x for x in ids if x not in moving]
            e.setDropAction(Qt.DropAction.CopyAction)   # không để Qt tự xóa ô
            e.accept()
            self.reordered.emit(rest[:at] + moving + rest[at:])
            return
        if md.hasFormat(MIME_SRC):
            ids = [x for x in bytes(md.data(MIME_SRC)).decode().split(",") if x]
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
            self.sources_dropped.emit(ids, self._index_at(pos))
            return
        e.ignore()


class QuickEditPanel(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.project_dir: Path | None = None
        self.state = store.new_state()
        self.busy = False
        self._cancel = False
        self._thumbs: dict = {}
        self._loading = False
        self.br = _Bridge()
        self.br.progress.connect(self._on_progress)
        self.br.done.connect(self._on_import_done)
        self.br.thumb.connect(self._on_thumb)
        self.br.health.connect(self._on_health)
        self.br.job_prog.connect(self._on_job_prog)
        self.br.job_done.connect(self._on_job_done)
        self.br.job_item.connect(self._on_job_item)
        self._job_cancel = threading.Event()
        self._job_name = None
        self._seek_lock = False
        self.player = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self.save_now)
        self._build()

    # ================================================================== giao diện
    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 4, 6, 4)
        v.setSpacing(6)
        # --- thanh trên: tiêu đề + điều hướng + nút lệnh
        top = QHBoxLayout()
        b_back = QPushButton("  Quay lại dựng chính")
        b_back.setIcon(icon("undo"))
        b_back.setToolTip("Về Workspace dựng video chính; tiến độ Quick Edit được giữ nguyên")
        b_back.clicked.connect(lambda checked=False: self.main.qe_back())
        top.addWidget(b_back)
        t = QLabel("<b style='font-size:13pt'>KLACUT QUICK EDIT</b>  <span style='color:#98A3B3'>– Dựng nhanh AI</span>")
        top.addWidget(t)
        top.addStretch(1)
        self.saved_lbl = QLabel("")
        self.saved_lbl.setStyleSheet("color:#98A3B3")
        top.addWidget(self.saved_lbl)
        b_save = QPushButton("  Lưu")
        b_save.setIcon(icon("cloud_check"))
        b_save.setToolTip("Lưu ngay (Quick Edit cũng tự lưu sau mỗi thay đổi)")
        b_save.clicked.connect(lambda checked=False: self.save_now(manual=True))
        top.addWidget(b_save)
        self.job_buttons = []
        for attr, text, ic, fn, tip in (
                ("b_draft", "Dựng nháp", "render", lambda: self.run_draft(),
                 "Phân tích thật các video, chọn khoảnh khắc, lập EDL và dựng bản xem trước"),
                ("b_approve", "Duyệt", "cloud_check", lambda: self.approve_all(),
                 "Đánh dấu Đã duyệt mọi cảnh đang Chờ duyệt (cảnh Loại giữ nguyên)"),
                ("b_seq", "Tạo sequence", "film", lambda: self.create_project(),
                 "Tạo DỰ ÁN KLACUT MỚI từ bản dựng: mỗi cảnh là 1 clip chỉnh được trên Timeline; "
                 "không ghi đè dự án đang mở, không chép video gốc"),
                ("b_export", "Xuất MP4", "export", lambda: self.export_mp4(),
                 "Xuất bản dựng hiện tại ra MP4 chất lượng đầy đủ bằng bộ dựng mặc định")):
            b = QPushButton("  " + text)
            b.setIcon(icon(ic))
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False, f=fn: f())
            setattr(self, attr, b)
            top.addWidget(b)
            self.job_buttons.append(b)
        v.addLayout(top)
        # --- 5 bước
        nav = QHBoxLayout()
        nav.setSpacing(4)
        self.step_group = QButtonGroup(self)
        self.step_group.setExclusive(True)
        self.step_buttons = []
        for i, key in enumerate(store.STEPS):
            b = QPushButton(store.STEP_LABEL[key])
            b.setCheckable(True)
            b.setObjectName("filterBtn")
            b.setMinimumHeight(30)
            self.step_group.addButton(b, i)
            b.clicked.connect(lambda checked=False, k=i: self.go_step(k))
            nav.addWidget(b, 1)
            self.step_buttons.append(b)
        v.addLayout(nav)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color:#303A48")
        v.addWidget(line)
        # --- nội dung bước + nhật ký (chia ngang)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.steps = QStackedWidget()
        self.steps.addWidget(self._build_sources())
        self.steps.addWidget(self._build_mode())
        self.steps.addWidget(self._scroll(self._build_config()))
        self.steps.addWidget(self._build_draft())
        self.steps.addWidget(self._build_review())
        split.addWidget(self.steps)
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(4, 0, 0, 0)
        sv.addWidget(QLabel("<b>Nhật ký tác vụ</b>"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(400)
        sv.addWidget(self.log_view, 1)
        sv.addWidget(QLabel("<b>Cảnh báo</b>"))
        self.warn_view = QLabel("")
        self.warn_view.setWordWrap(True)
        self.warn_view.setStyleSheet("color:#F5A524")
        sv.addWidget(self.warn_view)
        split.addWidget(side)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([900, 260])
        v.addWidget(split, 1)
        # --- tiến độ
        pr = QHBoxLayout()
        self.prog = QProgressBar()
        self.prog.setVisible(False)
        self.prog.setTextVisible(True)
        pr.addWidget(self.prog, 1)
        self.b_cancel = QPushButton("Hủy")
        self.b_cancel.setVisible(False)
        self.b_cancel.clicked.connect(lambda checked=False: self._request_cancel())
        pr.addWidget(self.b_cancel)
        v.addLayout(pr)
        # --- storyboard
        sbh = QHBoxLayout()
        self.sb_title = QLabel("<b>Storyboard</b>")
        sbh.addWidget(self.sb_title)
        self.b_undo = QPushButton("")
        self.b_undo.setIcon(icon("undo"))
        self.b_undo.setToolTip("Hoàn tác thay đổi storyboard / EDL (của Quick Edit)")
        self.b_undo.clicked.connect(lambda checked=False: self.qe_undo())
        sbh.addWidget(self.b_undo)
        self.b_redo = QPushButton("")
        self.b_redo.setIcon(icon("redo"))
        self.b_redo.setToolTip("Làm lại")
        self.b_redo.clicked.connect(lambda checked=False: self.qe_redo())
        sbh.addWidget(self.b_redo)
        sbh.addStretch(1)
        sbh.addWidget(QLabel("Thời lượng cảnh"))
        self.sc_dur = QDoubleSpinBox()
        self.sc_dur.setRange(0.1, 3600)
        self.sc_dur.setDecimals(2)
        self.sc_dur.setSuffix(" s")
        self.sc_dur.setEnabled(False)
        self.sc_dur.editingFinished.connect(self._scene_duration)
        sbh.addWidget(self.sc_dur)
        sbh.addWidget(QLabel("Điểm vào"))
        self.sc_in = QDoubleSpinBox()
        self.sc_in.setRange(0, 36000)
        self.sc_in.setDecimals(2)
        self.sc_in.setSuffix(" s")
        self.sc_in.setEnabled(False)
        self.sc_in.editingFinished.connect(self._scene_in)
        sbh.addWidget(self.sc_in)
        self.sc_appr = QComboBox()
        for k in E.APPROVAL:
            self.sc_appr.addItem(E.APPROVAL_LABEL[k], k)
        self.sc_appr.setEnabled(False)
        self.sc_appr.activated.connect(lambda *_: self._scene_approval())
        sbh.addWidget(self.sc_appr)
        self.b_sc_left = QPushButton("◀")
        self.b_sc_left.setToolTip("Đưa cảnh lên trước")
        self.b_sc_left.setEnabled(False)
        self.b_sc_left.clicked.connect(lambda checked=False: self._scene_shift(-1))
        sbh.addWidget(self.b_sc_left)
        self.b_sc_right = QPushButton("▶")
        self.b_sc_right.setToolTip("Đưa cảnh ra sau")
        self.b_sc_right.setEnabled(False)
        self.b_sc_right.clicked.connect(lambda checked=False: self._scene_shift(1))
        sbh.addWidget(self.b_sc_right)
        self.b_sc_rep = QPushButton("Thay cảnh…")
        self.b_sc_rep.setToolTip("Thay cảnh đang chọn bằng đoạn khác (gợi ý theo điểm phân tích) — giữ vị trí, thời lượng")
        self.b_sc_rep.setEnabled(False)
        self.b_sc_rep.clicked.connect(lambda checked=False: self.replace_scene())
        sbh.addWidget(self.b_sc_rep)
        self.b_sc_del = QPushButton("Bỏ cảnh")
        self.b_sc_del.setEnabled(False)
        self.b_sc_del.setToolTip("Bỏ cảnh khỏi storyboard (nguồn vẫn còn trong danh sách)")
        self.b_sc_del.clicked.connect(lambda checked=False: self._scene_remove())
        sbh.addWidget(self.b_sc_del)
        v.addLayout(sbh)
        self.sb_list = StoryboardList()
        self.sb_list.sources_dropped.connect(lambda ids, i: self.add_to_storyboard(ids, i))
        self.sb_list.reordered.connect(self._sb_reordered)
        self.sb_list.itemSelectionChanged.connect(self._scene_selected)
        v.addWidget(self.sb_list)

    def _build_sources(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.src_buttons = []
        for text, ic, fn, tip in (
                ("Thêm file…", "import", self._pick_files, "Chọn nhiều video / ảnh / âm thanh cùng lúc"),
                ("Thêm thư mục…", "folder", self._pick_folder, "Nhập cả thư mục (gồm thư mục con)"),
                ("Từ thư viện dự án", "library", lambda: self.import_project("library"),
                 "Media đã import vào dự án KLACUT này"),
                ("Từ timeline hiện tại", "film", lambda: self.import_project("timeline"),
                 "Media đang nằm trên timeline của dự án")):
            b = QPushButton("  " + text)
            b.setIcon(icon(ic))
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False, f=fn: f())
            row.addWidget(b)
            self.src_buttons.append(b)
        row.addStretch(1)
        b = QPushButton("Kiểm tra lại file")
        b.setToolTip("Đánh dấu file đã bị di chuyển / xóa khỏi máy")
        b.clicked.connect(lambda checked=False: self.recheck())
        row.addWidget(b)
        self.b_remove = QPushButton("  Loại khỏi danh sách")
        self.b_remove.setIcon(icon("minus"))
        self.b_remove.setToolTip("Chỉ loại khỏi Quick Edit — KHÔNG xóa file gốc trên máy")
        self.b_remove.clicked.connect(lambda checked=False: self.remove_selected())
        row.addWidget(self.b_remove)
        b = QPushButton("  Thêm vào storyboard")
        b.setIcon(icon("plus"))
        b.setObjectName("primary")
        b.clicked.connect(lambda checked=False: self.add_to_storyboard(self._selected_sources()))
        row.addWidget(b)
        v.addLayout(row)
        self.src_info = QLabel("Kéo thả file hoặc thư mục từ Explorer vào đây. Nguồn chỉ được liên kết, không sao chép.")
        self.src_info.setStyleSheet("color:#98A3B3")
        v.addWidget(self.src_info)
        self.src_list = SourceList()
        self.src_list.files_dropped.connect(lambda ps: self.import_paths(ps))
        self.src_list.itemDoubleClicked.connect(lambda it: self.add_to_storyboard([it.data(SRC_ROLE)]))
        v.addWidget(self.src_list, 1)
        return w

    def _build_mode(self):
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = {}
        for i, (k, (label, desc, inputs)) in enumerate(modes.MODES.items()):
            b = QPushButton(f"{label}\n\n{desc}\n\nĐầu vào: {inputs}")
            b.setCheckable(True)
            b.setMinimumHeight(150)
            b.setStyleSheet("QPushButton{ text-align:left; padding:12px; white-space:normal; }"
                            "QPushButton:checked{ background:#14365E; border:1px solid #4DA6FF; }")
            b.clicked.connect(lambda checked=False, key=k: self.set_mode(key))
            self.mode_group.addButton(b)
            self.mode_buttons[k] = b
            g.addWidget(b, i // 2, i % 2)
        row = QHBoxLayout()
        row.addWidget(QLabel("Mẫu (chế độ Dựng theo mẫu):"))
        self.template = QComboBox()
        for k, lab in modes.TEMPLATES.items():
            self.template.addItem(lab, k)
        self.template.activated.connect(lambda *_: self.set_mode("template"))
        row.addWidget(self.template)
        row.addStretch(1)
        g.addLayout(row, 2, 0, 1, 2)
        note = QLabel("Mọi chế độ chọn cảnh từ phân tích thật ở bước 4. Dựng theo lời thoại và AI AUTOEDIT SMART KLACUT "
                      "nhận kịch bản / file giọng ở bước 3 (mục Lời thoại); thời lượng theo đúng lời đọc.")
        note.setStyleSheet("color:#98A3B3")
        g.addWidget(note, 3, 0, 1, 2)
        g.setRowStretch(4, 1)
        return w

    def _build_config(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        box = QGroupBox("Video đầu ra")
        f = QFormLayout(box)
        self.aspect = QComboBox()
        self.aspect.addItems(list(modes.ASPECTS))
        self.aspect.currentTextChanged.connect(lambda *_: self._config_changed())
        f.addRow("Tỷ lệ khung hình", self.aspect)
        dr = QHBoxLayout()
        self.dur_auto = QRadioButton("AI tự đề xuất theo nội dung (ưu tiên giữ trọn lời thoại)")
        self.dur_manual = QRadioButton("Tự đặt:")
        self.dur_auto.setChecked(True)
        self.dur_auto.toggled.connect(lambda *_: self._config_changed())
        self.dur_val = QDoubleSpinBox()
        self.dur_val.setRange(modes.DURATION_MIN, modes.DURATION_MAX)
        self.dur_val.setValue(30)
        self.dur_val.setSuffix(" giây")
        self.dur_val.valueChanged.connect(lambda *_: self._config_changed())
        dr.addWidget(self.dur_auto)
        dr.addWidget(self.dur_manual)
        dr.addWidget(self.dur_val)
        dr.addStretch(1)
        f.addRow("Thời lượng", dr)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Ghi chú yêu cầu cho bản dựng (không bắt buộc)")
        self.notes.setMaximumHeight(90)
        self.notes.textChanged.connect(lambda: self._config_changed())
        f.addRow("Ghi chú", self.notes)
        self.fit = QComboBox()
        for k, lab in modes.FITS.items():
            self.fit.addItem(lab, k)
        self.fit.setToolTip("Tự động: video cùng chiều khung thì phóng đầy, video ngang đưa vào khung dọc thì giữ trọn "
                            "hình trên nền mờ")
        self.fit.activated.connect(lambda *_: self._config_changed())
        f.addRow("Khớp khung hình", self.fit)
        mr = QHBoxLayout()
        self.music = QComboBox()
        self.music.setToolTip("Nhạc nền lấy từ các file âm thanh đã nhập ở bước 1 (đặt trên track A1)")
        self.music.activated.connect(lambda *_: self._config_changed())
        mr.addWidget(self.music, 1)
        mr.addWidget(QLabel("Âm lượng"))
        self.music_vol = QDoubleSpinBox()
        self.music_vol.setRange(0, 2)
        self.music_vol.setSingleStep(0.05)
        self.music_vol.setValue(0.35)
        self.music_vol.valueChanged.connect(lambda *_: self._config_changed())
        mr.addWidget(self.music_vol)
        f.addRow("Nhạc nền", mr)
        v.addWidget(box)
        v.addWidget(self._build_script_box())
        v.addWidget(self._build_finish_box())
        v.addWidget(self._build_style_box())
        box2 = QGroupBox("Máy AI Render (LAN)")
        h = QHBoxLayout(box2)
        self.health_lbl = QLabel("Chưa kiểm tra")
        self.health_lbl.setWordWrap(True)
        h.addWidget(self.health_lbl, 1)
        self.b_health = QPushButton("Kiểm tra kết nối")
        self.b_health.setToolTip("Gọi /health của máy render theo cấu hình hiện có (timeout 6 giây, không phát sinh phí)")
        self.b_health.clicked.connect(lambda checked=False: self.check_render_server())
        h.addWidget(self.b_health)
        v.addWidget(box2)
        v.addStretch(1)
        return w

    def _scroll(self, w):
        from PySide6.QtWidgets import QScrollArea
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setWidget(w)
        return sa

    # ------------------------------------------------------------------ Mốc 3: lời thoại
    def _build_script_box(self):
        from .. import tts_hub as H
        box = self.script_box = QGroupBox("Lời thoại (Dựng theo lời thoại / AI AUTOEDIT SMART KLACUT)")
        f = QFormLayout(box)
        self.sc_source = QComboBox()
        for k, lab in SC.SOURCES.items():
            self.sc_source.addItem(lab, k)
        self.sc_source.activated.connect(lambda *_: self._script_changed())
        f.addRow("Nguồn lời", self.sc_source)
        er = QHBoxLayout()
        self.sc_engine = QComboBox()
        for eid, eng in H.ENGINES.items():
            self.sc_engine.addItem(eng.name + (" — TÍNH PHÍ, hỏi trước khi tạo" if eng.paid else ""), eid)
        self.sc_engine.setToolTip("Engine của Voice Studio. KLACUT Voice V2 (mặc định) chạy trên AI Render Server máy này; "
                                  "ElevenLabs chỉ chạy khi bạn xác nhận chi phí.")
        self.sc_engine.activated.connect(lambda *_: self._engine_changed())
        er.addWidget(self.sc_engine, 2)
        er.addWidget(QLabel("Giọng"))
        self.sc_voice = QComboBox()
        self.sc_voice.activated.connect(lambda *_: self._script_changed())
        er.addWidget(self.sc_voice, 2)
        f.addRow("Giọng AI", er)
        self.sc_audio = QComboBox()
        self.sc_audio.setToolTip("File MP3 / WAV đã nhập ở bước 1 — Whisper (trên máy) lấy mốc từng câu")
        self.sc_audio.activated.connect(lambda *_: self._script_changed())
        f.addRow("File giọng", self.sc_audio)
        self.sc_text = QPlainTextEdit()
        self.sc_text.setPlaceholderText("Kịch bản: mỗi câu một dòng (hoặc ngắt bằng dấu chấm). Dòng [Mở đầu] chỉ để đánh "
                                        "dấu, không đọc. Dùng file MP3/WAV: có thể dán lời để phụ đề đúng chữ.")
        self.sc_text.setMinimumHeight(110)
        self.sc_text.textChanged.connect(lambda: self._script_changed(now=False))
        f.addRow("Kịch bản", self.sc_text)
        br = QHBoxLayout()
        self.b_prep = QPushButton("  Tạo giọng / lấy mốc thời gian")
        self.b_prep.setIcon(icon("sparkle"))
        self.b_prep.setToolTip("Tạo giọng từng câu (hoặc chép lời file giọng) và tính mốc từng câu, từng chữ. Có lưu đệm: "
                               "câu không đổi không tạo lại.")
        self.b_prep.clicked.connect(lambda checked=False: self.run_prepare())
        br.addWidget(self.b_prep)
        self.job_buttons.append(self.b_prep)
        self.sc_lbl = QLabel("")
        self.sc_lbl.setWordWrap(True)
        self.sc_lbl.setStyleSheet("color:#98A3B3")
        br.addWidget(self.sc_lbl, 1)
        f.addRow(br)
        self.sc_table = QTableWidget(0, 5)
        self.sc_table.setHorizontalHeaderLabels(["Câu", "Thời gian", "Lời đọc", "Phụ đề (nhấp đúp để sửa)",
                                                 "Từ khóa tìm cảnh (sửa được)"])
        self.sc_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.sc_table.setMinimumHeight(170)
        for c, wdt in enumerate((50, 110, 300, 300, 200)):
            self.sc_table.setColumnWidth(c, wdt)
        self.sc_table.horizontalHeader().setStretchLastSection(True)
        self.sc_table.itemChanged.connect(self._segment_edited)
        f.addRow(self.sc_table)
        return box

    def _build_finish_box(self):
        from ..subtitles import CAPTION_PRESETS
        from ..transitions import ALL as TRANS, label as tr_label
        box = QGroupBox("Hoàn thiện: phụ đề, âm thanh, chuyển cảnh, màu, logo")
        f = QFormLayout(box)

        def combo(items, tip=""):
            cb = QComboBox()
            for k, lab in items:
                cb.addItem(lab, k)
            cb.setToolTip(tip)
            cb.activated.connect(lambda *_: self._config_changed())
            return cb
        cr = QHBoxLayout()
        self.cf_captions = combo(modes.CAPTIONS.items())
        cr.addWidget(self.cf_captions, 2)
        cr.addWidget(QLabel("Kiểu"))
        self.cf_cap_preset = combo([(k, k) for k in CAPTION_PRESETS])
        cr.addWidget(self.cf_cap_preset, 1)
        f.addRow("Phụ đề tiếng Việt", cr)
        ar = QHBoxLayout()
        self.cf_source_audio = combo(modes.SOURCE_AUDIO.items(), "Tiếng gốc của video trên V1")
        ar.addWidget(self.cf_source_audio, 2)
        ar.addWidget(QLabel("Giọng đọc"))
        self.cf_voice_vol = QDoubleSpinBox()
        self.cf_voice_vol.setRange(0, 3)
        self.cf_voice_vol.setSingleStep(0.1)
        self.cf_voice_vol.setValue(1.0)
        self.cf_voice_vol.valueChanged.connect(lambda *_: self._config_changed())
        ar.addWidget(self.cf_voice_vol)
        f.addRow("Âm thanh", ar)
        an = QLabel("Khi có giọng đọc: nhạc nền tự giảm lúc có lời (ducking), toàn bài chuẩn hóa -14 LUFS khi xuất.")
        an.setStyleSheet("color:#98A3B3")
        f.addRow("", an)
        tr = QHBoxLayout()
        self.cf_transition = combo([("none", "Không")] + [(k, tr_label(k)) for k in TRANS])
        tr.addWidget(self.cf_transition, 2)
        tr.addWidget(QLabel("Chuyển động"))
        self.cf_motion = combo(modes.MOTIONS.items())
        tr.addWidget(self.cf_motion, 2)
        f.addRow("Chuyển cảnh", tr)
        self.cf_color = combo(modes.COLORS_BASIC.items(), "Tự cân: đo 1 khung mỗi cảnh, chỉnh nhẹ sáng / tương phản / bão hòa "
                                                          "(sửa được từng clip sau khi chuyển)")
        f.addRow("Màu", self.cf_color)
        lr = QHBoxLayout()
        from PySide6.QtWidgets import QLineEdit
        self.cf_logo = QLineEdit()
        self.cf_logo.setPlaceholderText("Ảnh logo PNG (bỏ trống = không có logo)")
        self.cf_logo.editingFinished.connect(lambda: self._config_changed())
        lr.addWidget(self.cf_logo, 3)
        b = QPushButton("Chọn…")
        b.clicked.connect(lambda checked=False: self._pick_logo())
        lr.addWidget(b)
        self.cf_logo_pos = combo(modes.LOGO_POS.items())
        lr.addWidget(self.cf_logo_pos, 1)
        self.cf_logo_size = QDoubleSpinBox()
        self.cf_logo_size.setRange(0.05, 0.5)
        self.cf_logo_size.setSingleStep(0.01)
        self.cf_logo_size.setValue(0.16)
        self.cf_logo_size.valueChanged.connect(lambda *_: self._config_changed())
        lr.addWidget(self.cf_logo_size)
        f.addRow("Logo / thương hiệu", lr)
        return box

    # ------------------------------------------------------------------ Mốc 4: phong cách (Style Preset)
    def _build_style_box(self):
        box = QGroupBox("Phong cách đã học (Style Preset) — áp nhịp cắt, chuyển cảnh, màu, phụ đề, nhạc, bố cục")
        v = QVBoxLayout(box)
        self.style_lbl = QLabel("Chưa áp phong cách. Bản dựng theo cấu hình thường.")
        self.style_lbl.setWordWrap(True)
        v.addWidget(self.style_lbl)
        h = QHBoxLayout()
        self.b_style = []
        for txt, fn, tip in (("Áp phong cách…", self.style_apply, "Chọn 1 phong cách trong thư viện"),
                             ("Kết hợp…", self.style_combine, "Lấy từng nhóm từ phong cách khác nhau"),
                             ("Bỏ phong cách", self.style_clear, "Trả các mục phong cách về mặc định"),
                             ("Hoàn tác", lambda: self.style_swap(True), "Hoàn tác lần áp / bỏ phong cách gần nhất"),
                             ("Làm lại", lambda: self.style_swap(False), "Làm lại"),
                             ("Lưu phong cách…", self.style_save, "Lưu phong cách đang áp (kể cả bản kết hợp)"),
                             ("Thư viện…", self.style_library, "Mở Thư viện phong cách (học / sửa / xóa)")):
            b = QPushButton(txt)
            b.setToolTip(tip)
            b.setMinimumWidth(128)
            b.clicked.connect(lambda checked=False, f=fn: f())
            h.addWidget(b)
            self.b_style.append(b)
        h.addStretch(1)
        v.addLayout(h)
        n = QLabel("Phong cách tạo / sửa / xóa ở cửa sổ Video tham chiếu → tab Thư viện phong cách. "
                   "Áp phong cách chỉ đổi cấu hình bản dựng; dự án gốc và video nguồn không bị sửa.")
        n.setWordWrap(True)
        n.setStyleSheet("color:#98A3B3")
        v.addWidget(n)
        return box

    def style_library(self):
        self.main.open_reference()
        w = getattr(self.main, "ref_win", None)
        if w is not None and hasattr(w, "tabs"):
            w.tabs.setCurrentIndex(1)
            w.lib.reload()

    def _style_refresh(self):
        lbl = getattr(self, "style_lbl", None)
        if lbl is None:
            return
        stl = self.state.get("style") or {}
        if not stl:
            lbl.setText("Chưa áp phong cách. Bản dựng theo cấu hình thường.")
            return
        pl = stl.get("plan") or {}
        pc = pl.get("pacing") or {}
        bits = [f"<b>{stl.get('name')}</b>"]
        if pc:
            bits.append(f"cảnh ~{pc.get('target', 0):.1f}s ({pc.get('min', 0):.1f}–{pc.get('max', 0):.1f}s)")
        c = self.state["config"]
        bits.append(f"chuyển cảnh {c.get('transition')}" + (f" mỗi {c.get('transition_every')} cảnh"
                                                           if (c.get('transition_every') or 1) > 1 else ""))
        bits.append(f"màu {c.get('color')}")
        bits.append(f"phụ đề {c.get('captions')}/{c.get('caption_preset')}")
        if pl.get("beat_sync"):
            bits.append("cắt theo nhịp nhạc")
        txt = " · ".join(bits)
        for cf in stl.get("conflicts") or []:
            how = (cf.get("options") or {}).get(cf.get("chosen"), cf.get("chosen"))
            txt += f"<br><span style='color:#F2B155'>Xung đột: {cf.get('text')} → {how}</span>"
        lbl.setText(txt)

    def _style_ready(self) -> bool:
        if self.project_dir is None:
            QMessageBox.information(self, "Phong cách", "Mở hoặc tạo dự án trước.")
            return False
        if self.busy:
            QMessageBox.information(self, "Phong cách", "Đợi việc đang chạy xong đã.")
            return False
        return True

    def _style_items(self):
        from .. import style_preset as SP
        items = [x for x in SP.list_presets() if not x.get("error")]
        if not items:
            QMessageBox.information(self, "Phong cách", "Thư viện chưa có phong cách. Mở Video tham chiếu → "
                                    "Thư viện phong cách để học từ video mẫu hoặc dự án cũ.")
        return items

    def _style_done(self, msg):
        self.refresh_all()
        self._changed(msg)

    def style_apply(self):
        if not self._style_ready():
            return
        items = self._style_items()
        if not items:
            return
        labels = [f"{x['name']}  —  {x.get('video_type') or ''}" for x in items]
        sel, ok = QInputDialog.getItem(self, "Áp phong cách", "Chọn phong cách:", labels, 0, False)
        if not ok:
            return
        from ..commands_stylelib import apply_to_state
        try:
            r = apply_to_state(self.state, preset=items[labels.index(sel)]["id"])
        except Exception as e:
            QMessageBox.warning(self, "Áp phong cách", str(e))
            return
        self._style_done(None)
        if r.get("conflicts"):
            QMessageBox.information(self, "Áp phong cách", "\n".join(f"{c['text']} → {c['options'].get(c['chosen'], c['chosen'])}"
                                                               for c in r["conflicts"]))

    def style_combine(self):
        if not self._style_ready():
            return
        items = self._style_items()
        if not items:
            return
        from .style_library import CombineDialog
        dlg = CombineDialog(self, items)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        from ..commands_stylelib import apply_to_state
        try:
            apply_to_state(self.state, selection=dlg.selection(), priority=dlg.priority())
        except Exception as e:
            QMessageBox.warning(self, "Kết hợp phong cách", str(e))
            return
        self._style_done(None)

    def style_clear(self):
        if not self._style_ready() or not self.state.get("style"):
            return
        from ..commands_stylelib import clear_state
        clear_state(self.state)
        self._style_done(None)

    def style_swap(self, undo: bool):
        if not self._style_ready():
            return
        from ..commands_stylelib import swap_state
        a, b = ("style_undo", "style_redo") if undo else ("style_redo", "style_undo")
        if not swap_state(self.state, a, b):
            self._log("Không còn gì để " + ("hoàn tác" if undo else "làm lại"))
            return
        self._style_done(("Hoàn tác" if undo else "Làm lại") + " phong cách")

    def style_save(self):
        stl = self.state.get("style") or {}
        if not stl.get("preset"):
            QMessageBox.information(self, "Phong cách", "Chưa áp phong cách nào để lưu.")
            return
        name, ok = QInputDialog.getText(self, "Lưu phong cách", "Tên phong cách mới:", text=stl["name"] + " (kết hợp)")
        if not ok or not name.strip():
            return
        from .. import style_preset as SP
        try:
            p = dict(stl["preset"])
            p.pop("id", None)
            p["name"] = name.strip()
            out = SP.save(SP.normalize(p))
        except Exception as e:
            QMessageBox.warning(self, "Lưu phong cách", str(e))
            return
        self._log(f"Đã lưu phong cách: {out['name']}")

    def _pick_logo(self):
        f, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh logo", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
        if f:
            self.cf_logo.setText(f)
            self._config_changed()

    def _engine_changed(self):
        self._fill_voices()
        self._script_changed()

    def _fill_voices(self):
        from .. import tts_hub as H
        sc = self.state.get("script") or {}
        eid = self.sc_engine.currentData() or "voice_v2"
        self.sc_voice.blockSignals(True)
        self.sc_voice.clear()
        self.sc_voice.addItem("Mặc định của engine", None)
        try:
            vs = [] if H.ENGINES[eid].paid else H.ENGINES[eid].voices()     # ElevenLabs: không gọi mạng khi chưa cần
        except Exception as e:                                             # engine chưa sẵn sàng: vẫn dùng giọng mặc định
            print(f"[KLACUT] Quick Edit: không đọc được giọng {eid}: {e}", file=sys.stderr)
            vs = []
        for x in vs:
            self.sc_voice.addItem(x["name"], x["id"])
        if sc.get("engine_voice"):
            i = self.sc_voice.findData(sc["engine_voice"])
            if i < 0:
                self.sc_voice.addItem(sc["engine_voice"], sc["engine_voice"])
                i = self.sc_voice.count() - 1
            self.sc_voice.setCurrentIndex(i)
        self.sc_voice.blockSignals(False)

    def _script_changed(self, now: bool = True):
        if self._loading:
            return
        sc = self.state.setdefault("script", SC.default_script())
        new = {"source": self.sc_source.currentData(), "engine": self.sc_engine.currentData(),
               "engine_voice": self.sc_voice.currentData(), "audio": self.sc_audio.currentData(),
               "text": self.sc_text.toPlainText()}
        if any(sc.get(k) != v for k, v in new.items()):
            sc.update(new)
            self._changed(now=now)
        self._refresh_script_view(table=False)

    def _segment_edited(self, item):
        if self._loading or item.column() not in (3, 4):
            return
        sid = self.sc_table.item(item.row(), 0).text()
        try:
            if item.column() == 3:
                SC.set_segment(self.state, sid, caption=item.text())
            else:
                SC.set_segment(self.state, sid, query=item.text())
        except SC.ScriptError as e:
            QMessageBox.warning(self, "Quick Edit", str(e))
            self._refresh_script_view()
            return
        self._changed(f"Sửa câu {sid}")
        self._refresh_draft_view()

    def _refresh_script_view(self, table: bool = True):
        sc = self.state.get("script") or {}
        src = sc.get("source")
        self.sc_engine.setEnabled(src == "tts")
        self.sc_voice.setEnabled(src == "tts")
        self.sc_audio.setEnabled(src == "audio")
        used = SC.wants(self.state)
        self.script_box.setTitle("Lời thoại" + (" — đang dùng cho bản dựng" if used else
                                               " (dùng khi chọn Dựng theo lời thoại / AI AUTOEDIT SMART KLACUT)"))
        if SC.is_prepared(self.state):
            p = sc["prepared"]
            self.sc_lbl.setText(f"Đã có {p['segments']} câu · {p['duration']:.1f} s · {p['method']}")
            self.sc_lbl.setStyleSheet("color:#35C46E")
        elif sc.get("segments"):
            self.sc_lbl.setText("Lời thoại đã đổi — bấm Tạo giọng / lấy mốc thời gian (hoặc Dựng nháp sẽ tự làm)")
            self.sc_lbl.setStyleSheet("color:#F5A524")
        else:
            n = len(SC.sentences(sc.get("text") or ""))
            self.sc_lbl.setText(f"{n} câu trong kịch bản" if n else "Chưa có lời thoại")
            self.sc_lbl.setStyleSheet("color:#98A3B3")
        if not table:
            return
        self._loading = True
        try:
            segs = sc.get("segments") or []
            self.sc_table.setRowCount(len(segs))
            for r, g in enumerate(segs):
                for c, val in enumerate((g["id"], f"{g['start']:.2f}–{g['end']:.2f}s", g.get("text", ""),
                                         g.get("caption", ""), g.get("query", ""))):
                    it = QTableWidgetItem(str(val))
                    if c < 3:
                        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.sc_table.setItem(r, c, it)
        finally:
            self._loading = False

    def _confirm_paid(self) -> bool | None:
        """ElevenLabs: hỏi chi phí trước. None = không cần (engine miễn phí)."""
        from .. import tts_hub as H
        sc = self.state.get("script") or {}
        if sc.get("source") != "tts" or not H.ENGINES.get(sc.get("engine") or H.default_engine(), H.ENGINES["voice_v2"]).paid:
            return None
        # Mốc 5: hộp thoại "Xác nhận dùng AI cloud" chung sẽ hỏi (nhà cung cấp, model, số câu, ký tự, ước tính) ngay
        # trước khi gửi; Hủy = không gửi gì.
        return True

    def _prepare_in_job(self, st, cancel, paid):
        return SC.prepare(st, self.project_dir, progress=lambda t: self.br.job_prog.emit(-1, t), cancel=cancel.is_set,
                          confirm_paid=bool(paid))

    def run_prepare(self):
        paid = self._confirm_paid()
        if paid is False:
            return
        st = copy.deepcopy(self.state)

        def job(cancel):
            rep = self._prepare_in_job(st, cancel, paid)
            return rep, st["script"]
        self._start_job("prepare", job, "Chuẩn bị lời thoại…")

    def _done_prepare(self, res):
        rep, script = res
        self.state["script"] = script
        self._changed(f"Lời thoại: {rep.get('segments')} câu, {rep.get('duration', 0):.1f}s ({rep.get('method')})")
        self._refresh_script_view()

    def _build_draft(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.b_run = QPushButton("  Phân tích && dựng nháp")
        self.b_run.setIcon(icon("render", "#FFFFFF"))
        self.b_run.setObjectName("primary")
        self.b_run.clicked.connect(lambda checked=False: self.run_draft())
        row.addWidget(self.b_run)
        self.b_an = QPushButton("  Quét chuyên sâu")
        self.b_an.setIcon(icon("search"))
        self.b_an.setToolTip("Đo chất lượng + máy quay / fps (slow-mo), nghiêng, khuôn mặt, lời nói, A-roll / B-roll, nhóm "
                             "take — vài giây mỗi clip, chạy trên máy")
        self.b_an.clicked.connect(lambda checked=False: self.run_deep_scan())
        row.addWidget(self.b_an)
        self.b_vl = QPushButton("  Đọc hiểu bằng AI")
        self.b_vl.setIcon(icon("sparkle"))
        self.b_vl.setToolTip("Qwen3-VL (Ollama trên máy) mô tả nội dung từng clip + Whisper chép lời clip có thoại. "
                             "Không gọi API trả phí. Có lưu đệm, dừng / chạy tiếp được.")
        self.b_vl.clicked.connect(lambda checked=False: self.run_understand())
        row.addWidget(self.b_vl)
        self.job_buttons += [self.b_run, self.b_an, self.b_vl]
        self.vl_detail = QComboBox()
        self.vl_detail.addItem("Đọc kỹ (3 khung/clip, ~13 s)", 3)
        self.vl_detail.addItem("Vừa (2 khung, ~10 s)", 2)
        self.vl_detail.addItem("Nhanh (1 khung, ~6 s)", 1)
        self.vl_detail.setToolTip("Thời gian đo trên RTX 4060 8 GB với Qwen3-VL 8B; nhiều khung hiểu cảnh chuyển trong clip tốt hơn")
        self.vl_detail.activated.connect(lambda *_: self._set_vl_detail())
        row.addWidget(self.vl_detail)
        self.vl_lbl = QLabel("")
        self.vl_lbl.setStyleSheet("color:#98A3B3")
        row.addWidget(self.vl_lbl)
        row.addStretch(1)
        v.addLayout(row)
        sr = QHBoxLayout()
        from PySide6.QtWidgets import QLineEdit
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Tìm footage bằng câu chữ: người chơi cầu lông áo đỏ · logo 95 sport · flycam lô đất…")
        self.search_box.returnPressed.connect(lambda: self.do_search())
        sr.addWidget(self.search_box, 1)
        b = QPushButton("Tìm")
        b.clicked.connect(lambda checked=False: self.do_search())
        sr.addWidget(b)
        b = QPushButton("Thêm kết quả chọn vào storyboard")
        b.clicked.connect(lambda checked=False: self.add_to_storyboard(self._selected_content_ids()))
        sr.addWidget(b)
        v.addLayout(sr)
        self.ins_lbl = QLabel("")
        self.ins_lbl.setWordWrap(True)
        self.ins_lbl.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.ins_lbl)
        self.an_table = QTableWidget(0, 10)
        self.an_table.setHorizontalHeaderLabels(["Nguồn", "Thời lượng", "Thông số", "Vai trò / thẻ", "Điểm",
                                                 "Chất lượng theo thời gian", "Take", "Mô tả AI (nhấp đúp để sửa)",
                                                 "Chữ trên hình", "Lời thoại"])
        self.an_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.an_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.an_table.setIconSize(QSize(48, 48))
        self.an_table.verticalHeader().setDefaultSectionSize(54)
        hh = self.an_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for c, wdt in enumerate((210, 70, 150, 220, 50, 170, 60, 360, 140, 200)):
            self.an_table.setColumnWidth(c, wdt)
        hh.setStretchLastSection(True)
        self.an_table.itemChanged.connect(self._content_edited)
        v.addWidget(self.an_table, 3)
        self.plan_view = QPlainTextEdit()
        self.plan_view.setReadOnly(True)
        self.plan_view.setMaximumHeight(150)
        v.addWidget(self.plan_view, 1)
        return w

    def _build_review(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        top = QSplitter(Qt.Orientation.Horizontal)
        pv = QWidget()
        pl = QVBoxLayout(pv)
        pl.setContentsMargins(0, 0, 0, 0)
        if QMediaPlayer is not None:
            self.video = QVideoWidget()
            self.video.setMinimumSize(200, 240)
            self.player = QMediaPlayer(self)
            self.audio_out = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio_out)
            self.player.setVideoOutput(self.video)
            self.player.positionChanged.connect(self._on_player_pos)
            self.player.durationChanged.connect(lambda d: self.pos_slider.setRange(0, int(d)))
            pl.addWidget(self.video, 1)
        else:
            pl.addWidget(QLabel("Không có Qt Multimedia — dùng nút Mở bằng trình phát ngoài."), 1)
        cr = QHBoxLayout()
        self.b_play = QPushButton("")
        self.b_play.setIcon(icon("play"))
        self.b_play.setToolTip("Phát / tạm dừng bản nháp")
        self.b_play.clicked.connect(lambda checked=False: self.toggle_play())
        cr.addWidget(self.b_play)
        from PySide6.QtWidgets import QSlider
        self.pos_slider = QSlider(Qt.Orientation.Horizontal)
        self.pos_slider.sliderMoved.connect(lambda ms: self.player and self.player.setPosition(ms))
        cr.addWidget(self.pos_slider, 1)
        self.pos_lbl = QLabel("0:00.0")
        cr.addWidget(self.pos_lbl)
        pl.addLayout(cr)
        top.addWidget(pv)
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(6, 0, 0, 0)
        self.draft_lbl = QLabel("Chưa có bản xem trước.")
        self.draft_lbl.setWordWrap(True)
        sv.addWidget(self.draft_lbl)
        for text, fn, tip in (("Cập nhật xem trước", lambda: self.render_preview(),
                               "Dựng lại bản nháp phát được từ EDL hiện tại (bộ dựng mặc định, nửa độ phân giải)"),
                              ("Mở bằng trình phát ngoài", lambda: self.open_external(), "Mở file bản nháp"),
                              ("Thay cảnh đang chọn…", lambda: self.replace_scene(), "Thay bằng đoạn khác"),
                              ("Duyệt tất cả cảnh", lambda: self.approve_all(), "Đánh dấu Đã duyệt"),
                              ("Kiểm tra chất lượng (QC)…", lambda: self.open_qc(),
                               "Auto QC trên bản dựng xem trước: đo thật hình / tiếng / phụ đề; nhấp lỗi để tới đúng lúc"),
                              ("Tạo dự án KLACUT mới…", lambda: self.create_project(),
                               "Mỗi cảnh = 1 clip chỉnh được; không ghi đè dự án đang mở"),
                              ("Xuất MP4…", lambda: self.export_mp4(), "Kiểm tra trước khi xuất (QC) → xuất → kiểm tra file")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False, f=fn: f())
            sv.addWidget(b)
            self.job_buttons.append(b)
        self.seq_lbl = QLabel("")
        self.seq_lbl.setWordWrap(True)
        self.seq_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sv.addWidget(self.seq_lbl)
        sv.addStretch(1)
        top.addWidget(side)
        top.setStretchFactor(0, 3)
        top.setStretchFactor(1, 1)
        v.addWidget(top, 3)
        self.edl_table = QTableWidget(0, 11)
        self.edl_table.setHorizontalHeaderLabels(["Cảnh", "Nguồn", "Track", "Nguồn vào", "Nguồn ra", "TL vào", "TL ra",
                                                  "Duyệt", "Lý do", "Điểm CL", "Đường dẫn"])
        self.edl_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.edl_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.edl_table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.edl_table, 2)
        return w

    # ================================================================== dữ liệu
    def set_project(self, project_dir):
        """Mở dữ liệu Quick Edit của dự án (lưu dự án trước nếu còn thay đổi chưa lưu)."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.save_now()
        self.project_dir = Path(project_dir) if project_dir else None
        self.state = store.new_state()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        if self.project_dir is None:
            self.refresh_all()
            return
        try:
            self.state = store.load(self.project_dir)
        except store.QEStoreError as e:
            QMessageBox.warning(self, "Quick Edit", f"Không mở được dữ liệu Quick Edit:\n{e}")
            self.project_dir = None
            self.refresh_all()
            return
        rec = self.state.get("_recovered")
        if rec:
            self._log(rec, "warn")
            self.save_now()
        changed = ingest.refresh_missing(self.state)
        if changed:
            self._log(f"{len(changed)} nguồn thay đổi trạng thái có / thiếu file trên máy", "warn")
            self.save_now()
        self.refresh_all()
        self.go_step(store.STEPS.index(self.state.get("step", "sources")), save=False)

    def save_now(self, manual: bool = False):
        if self.project_dir is None:
            return False
        try:
            store.save(self.project_dir, self.state)
        except Exception as e:
            self.saved_lbl.setText("CHƯA LƯU")
            self.saved_lbl.setStyleSheet("color:#F25555")
            QMessageBox.warning(self, "Quick Edit", f"Không lưu được:\n{e}")
            return False
        self.saved_lbl.setStyleSheet("color:#98A3B3")
        self.saved_lbl.setText(f"Đã lưu {self.state['updated'][11:]} · bản {self.state['revision']}")
        if manual:
            self._log("Đã lưu thủ công")
        return True

    def _changed(self, msg: str | None = None, now: bool = True):
        if msg:
            store.log(self.state, msg)
            self._append_log(self.state["log"][-1])
        if now:
            self.save_now()
        else:
            self._save_timer.start()

    def _log(self, text, level="info"):
        store.log(self.state, text, level)
        self._append_log(self.state["log"][-1])

    def _append_log(self, e):
        self.log_view.appendPlainText(f"{e['time'][11:]}  {'⚠ ' if e['level'] != 'info' else ''}{e['text']}")

    def shutdown(self):
        self._cancel = True
        self._job_cancel.set()
        w = getattr(self, "qc_win", None)
        if w is not None:
            w.wait_idle(10)
        if self.player is not None:
            self.player.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.save_now()

    # ================================================================== điều hướng
    def go_step(self, i: int, save: bool = True):
        i = max(0, min(int(i), len(store.STEPS) - 1))
        self.steps.setCurrentIndex(i)
        self.step_buttons[i].setChecked(True)
        if i == 3:
            self._refresh_plan()
            self._refresh_analysis_table()
        if i == 4:
            self._refresh_edl_table()
            self._refresh_draft_view()
        elif self.player is not None:
            self.player.pause()
        key = store.STEPS[i]
        if save and self.state.get("step") != key:
            self.state["step"] = key
            self._changed(now=True)

    # ================================================================== bước 1: nguồn
    def _pick_files(self):
        exts = " ".join(f"*{e}" for e in sorted(ingest.SUPPORTED))
        ps, _ = QFileDialog.getOpenFileNames(self, "Chọn video / ảnh / âm thanh", "", f"Tư liệu ({exts});;Tất cả (*)")
        if ps:
            self.import_paths(ps)

    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục tư liệu")
        if d:
            self.import_paths([d])

    def import_project(self, which: str):
        if not self.main.sess:
            return
        ps = ingest.project_media_paths(self.main.sess.load(), used_only=which == "timeline")
        if not ps:
            QMessageBox.information(self, "Quick Edit", "Dự án chưa có media." if which == "library"
                                    else "Timeline hiện tại chưa có clip media.")
            return
        self.import_paths(ps, origin=which)

    def import_paths(self, paths, origin: str = "file", wait: bool = False):
        if self.project_dir is None:
            QMessageBox.information(self, "Quick Edit", "Mở hoặc tạo dự án KLACUT trước.")
            return
        if self.busy:
            QMessageBox.information(self, "Quick Edit", "Đang nhập nguồn, chờ xong hoặc bấm Hủy.")
            return
        self.busy = True
        self._cancel = False
        for b in self.src_buttons:
            b.setEnabled(False)
        self.prog.setVisible(True)
        self.prog.setRange(0, 0)
        self.prog.setFormat("Đang quét…")
        self.b_cancel.setVisible(True)
        work = copy.deepcopy(self.state)
        paths = list(paths)

        def job():
            try:
                rep = ingest.add_sources(work, paths, origin=origin,
                                         progress=lambda i, n, name: self.br.progress.emit(i, n, name),
                                         cancelled=lambda: self._cancel)
                self.br.done.emit(work, rep)
            except Exception as e:  # báo lên giao diện, không nuốt lỗi
                print(f"[KLACUT] Quick Edit nhập nguồn lỗi: {e}", file=sys.stderr)
                self.br.done.emit(None, e)

        if wait:
            job()
        else:
            threading.Thread(target=job, daemon=True, name="qe-import").start()

    def _request_cancel(self):
        self._cancel = True
        self.prog.setFormat("Đang hủy…")

    def _on_progress(self, i, n, name):
        self.prog.setRange(0, max(n, 1))
        self.prog.setValue(i)
        self.prog.setFormat(f"{i}/{n}  {name}")

    def _on_import_done(self, work, rep):
        self.busy = False
        for b in self.src_buttons:
            b.setEnabled(True)
        self.prog.setVisible(False)
        self.b_cancel.setVisible(False)
        if work is None:
            QMessageBox.warning(self, "Quick Edit", f"Nhập nguồn lỗi:\n{rep}")
            return
        have = {s["id"] for s in self.state["sources"]}
        new = [s for s in work["sources"] if s["id"] in set(rep["added"]) and s["id"] not in have]
        self.state["sources"] += new
        self.state["source_counter"] = max(int(self.state.get("source_counter", 0)), int(work["source_counter"]))
        msg = f"Nhập {len(new)}/{rep['total']} nguồn"
        if rep["broken"]:
            msg += f", {len(rep['broken'])} file lỗi"
        if rep["duplicates"]:
            msg += f", bỏ qua {len(rep['duplicates'])} file trùng"
        if rep["skipped"]:
            msg += f", bỏ qua {len(rep['skipped'])} file không hỗ trợ / không tồn tại"
        if rep["canceled"]:
            msg += " (đã hủy giữa chừng)"
        self._changed(msg)
        for d in rep["duplicates"]:
            self._log(f"Trùng: {Path(d['path']).name} ({d['why']}: {d['of']})", "warn")
        for b in rep["broken"]:
            self._log(f"Lỗi file: {b['name']} — {b['error']}", "warn")
        self.refresh_sources()
        self._load_thumbs([s["id"] for s in new])

    def _load_thumbs(self, ids):
        srcs = [copy.deepcopy(s) for s in self.state["sources"] if s["id"] in set(ids)]

        def job():
            for s in srcs:
                if self._cancel:
                    return
                try:
                    p = ingest.thumbnail(s)
                except Exception as e:
                    print(f"[KLACUT] Quick Edit: không tạo được ảnh thu nhỏ {s['name']}: {e}", file=sys.stderr)
                    continue
                if p:
                    self.br.thumb.emit(s["id"], str(p))
        threading.Thread(target=job, daemon=True, name="qe-thumbs").start()

    def _on_thumb(self, sid, path):
        pm = QPixmap(path)
        if pm.isNull():
            return
        self._thumbs[sid] = QIcon(pm)
        for lst in (self.src_list, self.sb_list):
            for i in range(lst.count()):
                it = lst.item(i)
                if it.data(SRC_ROLE) == sid or it.data(ASSET_ROLE) == sid:
                    it.setIcon(self._thumbs[sid])

    def _src_icon(self, s):
        if s["id"] in self._thumbs:
            return self._thumbs[s["id"]]
        return icon({"video": "video", "image": "image", "audio": "music"}.get(s["kind"], "film"),
                    STATUS_COLOR.get(s["status"]) if s["status"] != "ok" else None)

    def _selected_sources(self):
        return [it.data(SRC_ROLE) for it in self.src_list.selectedItems()]

    def remove_selected(self):
        ids = self._selected_sources()
        if not ids:
            QMessageBox.information(self, "Quick Edit", "Chọn nguồn cần loại khỏi danh sách.")
            return
        r = ingest.remove_sources(self.state, ids)
        extra = f" và {r['scenes_removed']} cảnh dùng nguồn đó" if r["scenes_removed"] else ""
        self._changed(f"Loại {len(ids)} nguồn khỏi danh sách{extra} (file gốc giữ nguyên)")
        self.refresh_sources()
        self.refresh_storyboard()

    def recheck(self):
        ch = ingest.refresh_missing(self.state)
        self._changed(f"Kiểm tra lại file: {len(ch)} nguồn đổi trạng thái" if ch else "Kiểm tra lại file: không đổi")
        self.refresh_sources()

    # ================================================================== bước 2–3
    def set_mode(self, key: str):
        tpl = self.template.currentData() if key == "template" else None
        modes.check_mode(key, tpl)
        if self.state.get("mode") == key and self.state.get("template") == tpl:
            self.mode_buttons[key].setChecked(True)
            return
        self.state["mode"], self.state["template"] = key, tpl
        self.mode_buttons[key].setChecked(True)
        lab = modes.MODES[key][0] + (f" — {modes.TEMPLATES[tpl]}" if tpl else "")
        self._changed(f"Chọn kiểu dựng: {lab}")

    def _config_changed(self):
        if self._loading:
            return
        cfg = {**self.state["config"], "aspect": self.aspect.currentText(), "duration_mode": "auto" if self.dur_auto.isChecked() else "manual",
               "duration": self.dur_val.value(), "notes": self.notes.toPlainText(), "fit": self.fit.currentData(),
               "music": self.music.currentData(), "music_volume": self.music_vol.value(),
               "captions": self.cf_captions.currentData(), "caption_preset": self.cf_cap_preset.currentData(),
               "source_audio": self.cf_source_audio.currentData(), "voice_volume": self.cf_voice_vol.value(),
               "transition": self.cf_transition.currentData(), "motion": self.cf_motion.currentData(),
               "color": self.cf_color.currentData(), "logo": self.cf_logo.text().strip() or None,
               "logo_pos": self.cf_logo_pos.currentData(), "logo_size": self.cf_logo_size.value(),
               "transition_duration": self.state["config"].get("transition_duration"),
               "vl_frames": self.state["config"].get("vl_frames", 3)}
        self.dur_val.setEnabled(not self.dur_auto.isChecked())
        try:
            new = modes.check_config(cfg)
        except ValueError as e:
            self.warn_view.setText(str(e))
            return
        if new != self.state["config"]:
            self.state["config"] = new
            self._changed(now=False)

    def check_render_server(self):
        self.b_health.setEnabled(False)
        self.health_lbl.setText("Đang kiểm tra…")

        def job():
            try:
                from .. import voice_v2
                st = voice_v2.settings()
                c = voice_v2.client(timeout=6)
                h = c.health()
                ok = isinstance(h, dict) and (h.get("ok", True) is not False)
                keys = ("service", "version", "model_render_enabled")
                info = ", ".join(f"{k}={h[k]}" for k in keys if k in h) if isinstance(h, dict) else str(h)[:160]
                self.br.health.emit("#35C46E" if ok else "#F5A524",
                                    f"{'Kết nối được' if ok else 'Server trả lời bất thường'} {st['url']} — {info}")
            except Exception as e:
                self.br.health.emit("#F25555", f"Không kết nối được máy render: {e}")
        threading.Thread(target=job, daemon=True, name="qe-health").start()

    def _on_health(self, color, msg):
        self.b_health.setEnabled(True)
        self.health_lbl.setText(msg)
        self.health_lbl.setStyleSheet(f"color:{color}")
        self._log(msg, "info" if color == "#35C46E" else "warn")

    # ================================================================== storyboard
    def _edl(self) -> E.EDL:
        return E.EDL.from_dict(self.state["edl"])

    def _commit_edl(self, edl: E.EDL, msg: str) -> bool:
        errs = edl.validate({s["id"]: s for s in self.state["sources"]})
        if errs:
            QMessageBox.warning(self, "Storyboard", "Không áp dụng vì EDL sẽ không hợp lệ:\n" + "\n".join(errs[:8]))
            self.refresh_storyboard()
            return False
        store.push_undo(self.state, msg)
        self.state["edl"] = edl.to_dict()
        self._changed(msg)
        self.refresh_storyboard()
        return True

    def add_to_storyboard(self, ids, index: int | None = None):
        srcs = {s["id"]: s for s in self.state["sources"]}
        edl = self._edl()
        added, skipped = 0, []
        for k, sid in enumerate(ids):
            s = srcs.get(sid)
            if s is None:
                continue
            try:
                edl.add(s, index=None if index is None else index + added)
                added += 1
            except E.EDLError as e:
                skipped.append(f"{s['name']}: {e}")
        if added:
            self._commit_edl(edl, f"Thêm {added} cảnh vào storyboard")
        if skipped:
            for t in skipped:
                self._log("Không thêm: " + t, "warn")
            if not added:
                QMessageBox.information(self, "Storyboard", "\n".join(skipped[:8]))

    def _sb_reordered(self, ids):
        edl = self._edl()
        try:
            edl.reorder([i for i in ids if i])
        except E.EDLError as e:
            self._log(str(e), "warn")
            self.refresh_storyboard()
            return
        self._commit_edl(edl, "Đổi thứ tự cảnh")

    def _cur_scene(self):
        its = self.sb_list.selectedItems()
        return its[0].data(SRC_ROLE) if its else None

    def _scene_selected(self):
        eid = self._cur_scene()
        on = eid is not None
        for w in (self.sc_dur, self.sc_appr, self.b_sc_del, self.b_sc_left, self.b_sc_right, self.b_sc_rep):
            w.setEnabled(on)
        self.sc_in.setEnabled(False)
        if not on:
            return
        e = self._edl().get(eid)
        self._loading = True
        self.sc_dur.setValue(e.duration)
        self.sc_in.setValue(e.src_in)
        self.sc_in.setEnabled(e.kind == "video")
        self.sc_appr.setCurrentIndex(E.APPROVAL.index(e.approval))
        self._loading = False
        if (self.player is not None and not self._seek_lock and self.steps.currentIndex() == 4
                and self._draft_fresh()):
            self.player.setPosition(int(e.tl_in * 1000) + 40)        # bấm cảnh -> xem trước nhảy tới cảnh

    def _scene_duration(self):
        eid = self._cur_scene()
        if self._loading or not eid:
            return
        edl = self._edl()
        e = edl.get(eid)
        if abs(e.duration - self.sc_dur.value()) < 1e-3:
            return
        src = next((s for s in self.state["sources"] if s["id"] == e.asset_id), {})
        try:
            edl.set_range(eid, src, duration=self.sc_dur.value())
        except E.EDLError as ex:
            QMessageBox.information(self, "Storyboard", str(ex))
            self._scene_selected()
            return
        self._commit_edl(edl, f"Đổi thời lượng cảnh {eid}")
        self._reselect(eid)

    def _scene_in(self):
        eid = self._cur_scene()
        if self._loading or not eid:
            return
        edl = self._edl()
        e = edl.get(eid)
        if abs(e.src_in - self.sc_in.value()) < 1e-3:
            return
        src = next((s for s in self.state["sources"] if s["id"] == e.asset_id), {})
        try:
            edl.set_range(eid, src, src_in=self.sc_in.value(), duration=e.duration)
        except E.EDLError as ex:
            QMessageBox.information(self, "Storyboard", str(ex))
            self._scene_selected()
            return
        self._commit_edl(edl, f"Đổi điểm vào cảnh {eid}")
        self._reselect(eid)

    def _scene_approval(self):
        eid = self._cur_scene()
        if self._loading or not eid:
            return
        edl = self._edl()
        edl.set_fields(eid, approval=self.sc_appr.currentData())
        self._commit_edl(edl, f"Cảnh {eid}: {self.sc_appr.currentText()}")
        self._reselect(eid)

    def _scene_shift(self, d: int):
        eid = self._cur_scene()
        if not eid:
            return
        edl = self._edl()
        ids = [e.id for e in edl.storyboard()]
        i = ids.index(eid)
        j = max(0, min(len(ids) - 1, i + d))
        if i == j:
            return
        edl.move(eid, j)
        if self._commit_edl(edl, f"Đổi chỗ cảnh {eid}"):
            self._reselect(eid)

    def _scene_remove(self):
        eid = self._cur_scene()
        if not eid:
            return
        edl = self._edl()
        edl.remove(eid)
        self._commit_edl(edl, f"Bỏ cảnh {eid} khỏi storyboard")

    def _reselect(self, eid):
        for i in range(self.sb_list.count()):
            if self.sb_list.item(i).data(SRC_ROLE) == eid:
                self.sb_list.setCurrentRow(i)
                break

    # ================================================================== Mốc 2: việc nền
    def _start_job(self, name: str, fn, label: str) -> bool:
        if self.project_dir is None:
            QMessageBox.information(self, "Quick Edit", "Mở hoặc tạo dự án KLACUT trước.")
            return False
        if self.busy or self._job_name:
            QMessageBox.information(self, "Quick Edit", "Đang có việc chạy — chờ xong hoặc bấm Hủy.")
            return False
        self._job_name = name
        self._job_cancel = threading.Event()
        for b in self.job_buttons + self.src_buttons:
            b.setEnabled(False)
        self.prog.setVisible(True)
        self.prog.setRange(0, 0)
        self.prog.setFormat(label)
        self.b_cancel.setVisible(True)
        try:
            self.b_cancel.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass                                            # chưa nối tín hiệu nào: bỏ qua
        self.b_cancel.clicked.connect(lambda checked=False: self._job_cancel.set())
        self._log(label)
        cancel = self._job_cancel
        # Mốc 6: ghi trạng thái tác vụ (mở lại sau khi KLACUT đóng bất ngờ -> biết tác vụ nào dở)
        self.state.setdefault("tasks", {})[name] = {"status": "running", "label": label, "started": store._now()}
        self.save_now()

        def run():
            try:
                res = fn(cancel)
                self.br.job_done.emit(name, res, None)
            except Exception as e:  # báo lên giao diện, không nuốt lỗi
                print(f"[KLACUT] Quick Edit – {name} lỗi: {e}", file=sys.stderr)
                self.br.job_done.emit(name, None, e)
        if getattr(self, "_sync_jobs", False):              # kiểm thử: chạy tuần tự
            run()
        else:
            threading.Thread(target=run, daemon=True, name=f"qe-{name}").start()
        return True

    def _on_job_prog(self, frac, label):
        if frac < 0:
            self.prog.setRange(0, 0)
        else:
            self.prog.setRange(0, 1000)
            self.prog.setValue(int(frac * 1000))
        self.prog.setFormat(label)

    def _job_finished(self):
        self._job_name = None
        for b in self.job_buttons + self.src_buttons:
            b.setEnabled(True)
        self.prog.setVisible(False)
        self.b_cancel.setVisible(False)
        try:
            self.b_cancel.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.b_cancel.clicked.connect(lambda checked=False: self._request_cancel())

    def _on_job_done(self, name, res, err):
        self._job_finished()
        t = self.state.setdefault("tasks", {}).setdefault(name, {})
        t.update(status="done" if err is None else ("cancelled" if self._job_cancel.is_set() else "failed"),
                 ended=store._now(), error=None if err is None else str(err)[:300])
        if err is not None:
            canceled = self._job_cancel.is_set()
            self._log(f"{'Đã hủy' if canceled else 'Lỗi'} – {name}: {err}", "warn")
            if not canceled:
                QMessageBox.warning(self, "Quick Edit", f"{name}: {err}")
            return
        getattr(self, f"_done_{name}")(res)

    def _analysis_job(self, cancel):
        srcs = copy.deepcopy(self.state["sources"])
        return AN.analyze_all(srcs, progress=lambda i, n, nm: self.br.job_prog.emit(
            i / max(n, 1), f"Phân tích {i + 1}/{n}: {nm}" if nm else "Tổng hợp…"), cancelled=cancel.is_set)

    def _store_analysis(self, res, errs):
        self.state["analysis"] = {sid: AN.summary(r) for sid, r in res.items()}
        for e in errs:
            self.state["analysis"][e["id"]] = {"error": e["error"]}
            self._log(f"Không phân tích được {e['name']}: {e['error']}", "warn")

    def run_analyze(self):
        self._start_job("analyze", lambda cancel: self._analysis_job(cancel), "Đang phân tích video…")

    def _done_analyze(self, res):
        res, errs = res
        self._store_analysis(res, errs)
        self._changed(f"Phân tích xong {len(res)} nguồn")
        self._refresh_analysis_table()

    def run_draft(self):
        if not self.state.get("mode"):
            QMessageBox.information(self, "Quick Edit", "Chọn kiểu dựng ở bước 2 trước.")
            self.go_step(1)
            return
        paid = self._confirm_paid() if SC.wants(self.state) and not SC.is_prepared(self.state) else None
        if paid is False:
            return
        self.go_step(3)
        st = copy.deepcopy(self.state)

        def job(cancel):
            if SC.wants(st):
                self._prepare_in_job(st, cancel, paid)
            res, errs = self._analysis_job(cancel)
            if cancel.is_set():
                raise RuntimeError("đã hủy")
            content, groups, errs2 = DP.scan_all({**st, "content": st.get("content") or {}},
                                                 progress=lambda f, l: self.br.job_prog.emit(f, l),
                                                 cancel=cancel.is_set)
            for sid, c in content.items():
                for k in DP.CONTENT_KEEP:
                    if k in ((st.get("content") or {}).get(sid) or {}):
                        c[k] = st["content"][sid][k]
            st["content"], st["take_groups"] = content, groups
            self.br.job_prog.emit(-1, "Chọn khoảnh khắc, lập EDL…")
            edl, rep = PL.plan(st, res)
            return res, errs + errs2, edl, rep, content, groups, st.get("script")
        self._start_job("draft", job, "AI dựng nháp: phân tích video…")

    def _done_draft(self, res):
        res, errs, edl, rep, content, groups, script = res
        if script is not None:
            self.state["script"] = script
        self._store_analysis(res, [e for e in errs if "id" in e and e["id"] not in content][:20])
        for sid, c in content.items():
            old = (self.state.get("content") or {}).get(sid) or {}
            for k in DP.CONTENT_KEEP:
                if k in old:
                    c[k] = old[k]
        self.state["content"], self.state["take_groups"] = content, groups
        store.push_undo(self.state, "AI dựng nháp")
        self.state["edl"] = edl.to_dict()
        msg = (f"AI dựng nháp: {rep['scenes']} cảnh từ {rep['sources_used']}/{rep['sources']} nguồn, "
               f"{rep['duration']:.1f}s (mục tiêu {rep['target']:.0f}s)")
        if rep["short_of_material"]:
            msg += " — thiếu tư liệu tốt để đủ thời lượng"
        if rep.get("segments"):
            msg += f" · {rep['segments']} câu lời thoại, {rep.get('matched_shots', 0)} cảnh khớp nội dung lời"
        self._changed(msg)
        self.refresh_storyboard()
        self._refresh_analysis_table()
        self._refresh_script_view()
        self.render_preview()

    def render_preview(self, force: bool = False):
        if not self.state["edl"].get("entries"):
            QMessageBox.information(self, "Quick Edit", "Storyboard trống — dựng nháp hoặc thêm cảnh trước.")
            return
        st = copy.deepcopy(self.state)
        h = SQ.edl_hash(st)
        out = SQ.draft_path(self.project_dir, h)
        pdir = self.project_dir
        if out.is_file() and out.stat().st_size > 0 and not force:
            self._done_preview({"file": str(out), "hash": h, "cached": True})
            return

        def job(cancel):
            self.br.job_prog.emit(-1, "Chuẩn bị timeline xem trước…")
            ps = SQ.preview_session(st, pdir, progress=lambda t: self.br.job_prog.emit(-1, t), cancel=cancel.is_set)
            r = SQ.render(ps, out, st["config"]["aspect"], draft=True,
                          progress=lambda f: self.br.job_prog.emit(f, f"Dựng xem trước {int(f * 100)}%"),
                          cancel=cancel)
            if cancel.is_set():
                raise RuntimeError("đã hủy")
            return {"file": str(out), "hash": h, "render": r}
        self._start_job("preview", job, "Dựng bản xem trước…")

    def _done_preview(self, res):
        self.state["draft"] = {"file": res["file"], "hash": res["hash"], "time": store._now()}
        if not res.get("cached"):
            sec = (res.get("render") or {}).get("seconds")
            self._changed(f"Đã dựng xem trước {Path(res['file']).name}" + (f" ({sec:.0f}s)" if sec else ""))
        else:
            self.save_now()
        self.go_step(4)
        self._refresh_draft_view(load=True)

    def _draft_fresh(self) -> bool:
        d = self.state.get("draft")
        return bool(d and d.get("hash") == SQ.edl_hash(self.state) and Path(d["file"]).is_file())

    def _refresh_draft_view(self, load: bool = False):
        d = self.state.get("draft")
        fresh = self._draft_fresh()
        if not d or not Path(d.get("file", "")).is_file():
            self.draft_lbl.setText("Chưa có bản xem trước. Bấm Dựng nháp hoặc Cập nhật xem trước.")
            self.draft_lbl.setStyleSheet("color:#98A3B3")
        elif fresh:
            self.draft_lbl.setText(f"Bản xem trước khớp storyboard hiện tại.\n{Path(d['file']).name}")
            self.draft_lbl.setStyleSheet("color:#35C46E")
        else:
            self.draft_lbl.setText("Storyboard đã thay đổi sau lần dựng xem trước — bấm Cập nhật xem trước.")
            self.draft_lbl.setStyleSheet("color:#F5A524")
        seqs = self.state.get("sequences") or []
        self.seq_lbl.setText("Dự án đã tạo:\n" + "\n".join(f"• {x['path']}" for x in seqs[-5:]) if seqs else "")
        if self.player is not None and d and Path(d.get("file", "")).is_file():
            want = QUrl.fromLocalFile(d["file"])
            if load or self.player.source() != want:
                self.player.setSource(want)

    def toggle_play(self):
        if self.player is None:
            return self.open_external()
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            self.b_play.setIcon(icon("play"))
        else:
            ensure_default(self.audio_out)
            self.player.play()
            self.b_play.setIcon(icon("pause"))

    def _on_player_pos(self, ms):
        self.pos_slider.blockSignals(True)
        self.pos_slider.setValue(int(ms))
        self.pos_slider.blockSignals(False)
        self.pos_lbl.setText(_fmt_t(ms / 1000.0))
        if not self._draft_fresh():
            return
        t = ms / 1000.0
        for i in range(self.sb_list.count()):
            e = self._edl().get(self.sb_list.item(i).data(SRC_ROLE))
            if e.tl_in - 1e-3 <= t < e.tl_out:
                if self.sb_list.currentRow() != i:
                    self._seek_lock = True                   # đổi ô chọn theo vị trí phát, không nhảy ngược lại
                    self.sb_list.setCurrentRow(i)
                    self._seek_lock = False
                break

    def open_external(self):
        d = self.state.get("draft")
        if not d or not Path(d.get("file", "")).is_file():
            QMessageBox.information(self, "Quick Edit", "Chưa có bản xem trước.")
            return
        from PySide6.QtCore import QUrl as _U
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(_U.fromLocalFile(d["file"]))

    def approve_all(self):
        edl = self._edl()
        n = 0
        for e in edl.entries:
            if e.approval == "pending":
                e.approval = "approved"
                n += 1
        if not n:
            QMessageBox.information(self, "Quick Edit", "Không có cảnh nào đang Chờ duyệt.")
            return
        self._commit_edl(edl, f"Duyệt {n} cảnh")

    def qe_undo(self):
        try:
            lab = store.undo(self.state)
        except store.QEStoreError as e:
            QMessageBox.information(self, "Quick Edit", str(e))
            return
        self._changed(f"Hoàn tác: {lab}")
        self.refresh_storyboard()

    def qe_redo(self):
        try:
            lab = store.redo(self.state)
        except store.QEStoreError as e:
            QMessageBox.information(self, "Quick Edit", str(e))
            return
        self._changed(f"Làm lại: {lab}")
        self.refresh_storyboard()

    def replacement_candidates(self, eid: str) -> list:
        """Đoạn thay thế: từ phân tích đã lưu đệm (điểm cao trước) + mọi nguồn chưa phân tích."""
        res = {}
        for s in self.state["sources"]:
            if s["status"] == "ok" and s["kind"] in ("video", "image"):
                r = AN.load_cached(s)
                if r is not None:
                    res[s["id"]] = r
        AN.finalize(res)
        e = self._edl().get(eid)
        cands = [c for c in PL.candidates_for(res, self.state["sources"], limit=60)
                 if not (c["source"] == e.asset_id and abs(c["start"] - e.src_in) < 0.05)]
        for s in self.state["sources"]:
            if s["status"] == "ok" and s["kind"] in ("video", "image") and s["id"] not in res:
                cands.append({"source": s["id"], "name": s["name"], "kind": s["kind"], "start": 0.0,
                              "end": min(e.duration, float(s.get("duration") or e.duration) or e.duration),
                              "score": None, "good": [], "bad": ["chưa phân tích"]})
        return cands

    def replace_scene(self, choose=None):
        eid = self._cur_scene()
        if not eid:
            QMessageBox.information(self, "Thay cảnh", "Chọn một cảnh trên storyboard trước.")
            return
        cands = self.replacement_candidates(eid)
        if not cands:
            QMessageBox.information(self, "Thay cảnh", "Không có đoạn nào khác để thay.")
            return
        if choose is None:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Thay cảnh {eid}")
            dlg.resize(720, 480)
            lay = QVBoxLayout(dlg)
            lay.addWidget(QLabel("Chọn đoạn thay thế (điểm phân tích cao ở trên). Vị trí và thời lượng cảnh giữ nguyên "
                                 "nếu nguồn đủ dài."))
            lst = QListWidget()
            for c in cands:
                sc = "—" if c["score"] is None else f"{c['score']:.2f}"
                note = ", ".join(c["good"][:3] + c["bad"][:2])
                it = QListWidgetItem(self._src_icon(next(s for s in self.state["sources"] if s["id"] == c["source"])),
                                     f"{sc}  ·  {c['name']}  ·  {c['start']:.1f}–{c['end']:.1f}s  ·  {note}")
                lst.addItem(it)
            lst.setCurrentRow(0)
            lst.itemDoubleClicked.connect(lambda *_: dlg.accept())
            lay.addWidget(lst, 1)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            lay.addWidget(bb)
            if dlg.exec() != QDialog.DialogCode.Accepted or lst.currentRow() < 0:
                return
            choose = lst.currentRow()
        c = cands[int(choose)]
        src = next(s for s in self.state["sources"] if s["id"] == c["source"])
        edl = self._edl()
        try:
            edl.replace(eid, src, src_in=c["start"], quality=c["score"],
                        reason=f"Thay bằng {c['name']} {c['start']:.1f}s"
                               + (f" (điểm {c['score']:.2f})" if c["score"] is not None else ""))
        except E.EDLError as ex:
            QMessageBox.information(self, "Thay cảnh", str(ex))
            return
        if self._commit_edl(edl, f"Thay cảnh {eid} bằng {c['name']}"):
            self._reselect(eid)
            self._refresh_draft_view()

    def create_project(self, dest: str | None = None, ask: bool = True):
        if not self.state["edl"].get("entries"):
            QMessageBox.information(self, "Quick Edit", "Storyboard trống — dựng nháp hoặc thêm cảnh trước.")
            return
        d = Path(dest) if dest else SQ.default_dest(self.project_dir)
        if ask and dest is None:
            box = QMessageBox(self)
            box.setWindowTitle("Tạo dự án KLACUT mới")
            box.setText(f"Tạo dự án mới chứa bản dựng ({len(self.state['edl']['entries'])} cảnh, mỗi cảnh 1 clip "
                        f"chỉnh được) tại:\n{d}\n\nDự án đang mở không thay đổi; video gốc chỉ được liên kết.")
            b_ok = box.addButton("Tạo", QMessageBox.ButtonRole.AcceptRole)
            b_other = box.addButton("Chọn thư mục khác…", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_other:
                parent = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa dự án mới", str(d.parent))
                if not parent:
                    return
                d = Path(parent) / d.name
            elif box.clickedButton() is not b_ok:
                return
        st = copy.deepcopy(self.state)
        src_dir = self.project_dir

        def job(cancel):
            s = SQ.create_project(st, src_dir, d, progress=lambda t: self.br.job_prog.emit(-1, t), cancel=cancel.is_set)
            try:                                       # Mốc 6: Bản dựng V1 trong lịch sử phiên bản của dự án mới
                from .. import versions as V
                V.save(s, f"Bản dựng Quick Edit ({len(st['edl']['entries'])} cảnh, EDL {SQ.edl_hash(st)})", kind="build")
            except Exception as e:                     # không lưu được phiên bản: dự án mới vẫn dùng được, ghi log
                print(f"[KLACUT] Không lưu được phiên bản cho dự án mới: {e}", file=sys.stderr)
            p = s.load()
            return {"path": str(s.dir), "clips": sum(len(t["clips"]) for t in p["tracks"]), "media": len(p["media"]),
                    "hash": SQ.edl_hash(st), "scenes": len(st["edl"]["entries"])}
        self._ask_open = ask
        self._start_job("create", job, "Tạo dự án KLACUT mới…")

    def _done_create(self, res):
        seqs = self.state.setdefault("sequences", [])
        seqs.append({"id": f"q{len(seqs) + 1:03d}", "kind": "project", "path": res["path"], "edl_hash": res["hash"],
                     "created": store._now(), "scenes": res["scenes"]})
        self._changed(f"Đã tạo dự án mới: {res['path']} ({res['clips']} clip, {res['media']} media)")
        self._refresh_draft_view()
        if getattr(self, "_ask_open", True):
            q = QMessageBox.question(self, "Quick Edit", f"Đã tạo dự án mới:\n{res['path']}\n\nMở dự án này để chỉnh "
                                     "sửa trên Timeline ngay? (Dự án hiện tại đã được lưu.)")
            if q == QMessageBox.StandardButton.Yes:
                self.main.open_project(res["path"])
                self.main.qe_back()

    def export_mp4(self, out: str | None = None, checked: bool = False):
        """Mốc 6: PREFLIGHT QC (BLOCKER chặn, cảnh báo phải xác nhận) -> xuất -> KIỂM TRA FILE sau xuất."""
        if not self.state["edl"].get("entries"):
            QMessageBox.information(self, "Quick Edit", "Storyboard trống.")
            return
        if out is None:
            default = str(self.project_dir / "exports" / f"QuickEdit_{store._now().replace(':', '').replace('-', '')}.mp4")
            out, _ = QFileDialog.getSaveFileName(self, "Xuất MP4", default, "Video MP4 (*.mp4)")
            if not out:
                return
        st = copy.deepcopy(self.state)
        pdir = self.project_dir
        self._export_out = out
        if not checked:
            def check(cancel):
                from ..qc import engine
                ps = SQ.preview_session(st, pdir, progress=lambda t: self.br.job_prog.emit(-1, t), cancel=cancel.is_set)
                rep = engine.preflight(ps.load(), ps.dir)
                engine.save(ps.dir, rep, stem=f"preflight_{store._now().replace(':', '').replace('-', '')}")
                return rep
            self._start_job("export_check", check, "Kiểm tra trước khi xuất (QC)…")
            return

        def job(cancel):
            from .. import export_pro as X
            ps = SQ.preview_session(st, pdir, progress=lambda t: self.br.job_prog.emit(-1, t), cancel=cancel.is_set)
            r = SQ.render(ps, Path(out), st["config"]["aspect"], draft=False,
                          progress=lambda f: self.br.job_prog.emit(f, f"Xuất MP4 {int(f * 100)}%"), cancel=cancel)
            if cancel.is_set():
                raise RuntimeError("đã hủy")
            p = ps.load()
            self.br.job_prog.emit(-1, "Kiểm tra file sau xuất…")
            vr = X.verify(Path(out), p, {"w": int(p["settings"]["width"]), "h": int(p["settings"]["height"]),
                                         "fps": int(p["settings"]["fps"])})
            r["verify_ok"] = vr["ok"]
            r["verify_failed"] = [f"{c['name']} ({c['detail']})" for c in vr["checks"] if not c["ok"]]
            return r
        self._start_job("export", job, "Xuất MP4…")

    def _done_export_check(self, rep):
        out = getattr(self, "_export_out", None)
        cnt = rep.get("counts") or {}
        blk = [f for f in rep.get("findings", []) if f["id"] in (rep.get("blocking") or [])]
        self._last_qc = rep
        auto = getattr(self, "_qc_auto", None)             # kiểm thử tự động: "go" | "cancel" (không mở hộp thoại)
        if blk:
            self._log(f"QC chặn xuất: {len(blk)} lỗi — {'; '.join(f['title'] for f in blk[:3])}", "warn")
            if auto is not None:
                return
            box = QMessageBox(self)
            box.setWindowTitle("Không xuất được — lỗi chặn")
            box.setText("Còn lỗi CHẶN XUẤT:\n" + "\n".join(f"• {f['title']} — {f.get('evidence', '')}" for f in blk[:6]))
            b_qc = box.addButton("Xem QC…", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Đóng", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_qc:
                self.open_qc(report=rep)
            return
        if rep.get("overall") in ("LOI", "CANH_BAO", "QC_LOI", "CHUA_DU") and auto is not None:
            if auto != "go":
                return
        elif rep.get("overall") in ("LOI", "CANH_BAO", "QC_LOI", "CHUA_DU"):
            box = QMessageBox(self)
            box.setWindowTitle("Kiểm tra trước khi xuất")
            box.setText(f"{rep['overall_label']}: lỗi {cnt.get('ERROR', 0)} · cảnh báo {cnt.get('WARNING', 0)}.\n"
                        "Xem QC trước, hoặc xác nhận vẫn xuất.")
            b_go = box.addButton("Tôi đã xem — vẫn xuất", QMessageBox.ButtonRole.AcceptRole)
            b_qc = box.addButton("Xem QC…", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_qc:
                self.open_qc(report=rep)
                return
            if box.clickedButton() is not b_go:
                return
        self._log(f"QC trước khi xuất: {rep['overall_label']}")
        if out:
            self.export_mp4(out, checked=True)

    def _done_export(self, r):
        ok = r.get("verify_ok")
        self._changed(f"Đã xuất {r.get('out')} ({r.get('resolution')}, {r.get('size_mb')} MB) — kiểm tra file: "
                      + ("ĐẠT" if ok else "KHÔNG ĐẠT: " + "; ".join(r.get("verify_failed") or [])))
        if ok is False:
            QMessageBox.warning(self, "Quick Edit", "File đã xuất nhưng KIỂM TRA SAU XUẤT không đạt:\n"
                                + "\n".join(r.get("verify_failed") or []))

    def open_qc(self, report=None):
        """Auto QC trên dự án xem trước của Dựng nhanh (đúng dữ liệu Storyboard / EDL / Timeline sẽ tạo)."""
        if self.project_dir is None or not self.state["edl"].get("entries"):
            QMessageBox.information(self, "Quick Edit", "Chưa có storyboard để kiểm tra.")
            return
        from ..session import Session
        from .qc_panel import QCWindow
        d = Path(self.project_dir) / "quickedit" / SQ.PREVIEW_DIR
        if not (d / "project.json").exists():
            QMessageBox.information(self, "Quick Edit", "Bấm 'Cập nhật xem trước' trước để có bản dựng kiểm tra.")
            return
        sess = Session.open(d)
        scenes = {x["clip"]: x["scene"] for x in ((sess.load().get("meta") or {}).get("quick_edit") or {}).get("scenes", [])}

        def jump(t, clip=None):
            if self.player is not None:
                self.player.setPosition(int(t * 1000))
            sc = scenes.get(clip or "")
            if sc:
                self._reselect(sc)

        def video():
            h = SQ.edl_hash(self.state)
            f = SQ.draft_path(self.project_dir, h)
            return str(f) if f.exists() else None
        w = getattr(self, "qc_win", None)
        if w is None or getattr(w, "_qe_dir", None) != d:
            self.qc_win = w = QCWindow(self, sess_fn=lambda: sess, on_jump=jump, video_fn=video,
                                       scene_of=lambda c: scenes.get(c), title="Auto QC – Dựng nhanh")
            w._qe_dir = d
        w.show()
        w.raise_()
        if report:
            w.show_report(report)
        else:
            w.run("draft" if video() else "static")

    def _refresh_analysis_table(self, order: list | None = None, scores: dict | None = None):
        srcs = [s for s in self.state["sources"] if s["kind"] in ("video", "image")]
        if order is not None:
            pos = {sid: i for i, sid in enumerate(order)}
            srcs = sorted(srcs, key=lambda s: pos.get(s["id"], 10 ** 6))
        an = self.state.get("analysis") or {}
        content = self.state.get("content") or {}
        self._filling = True
        self.an_table.setRowCount(len(srcs))
        for r, s in enumerate(srcs):
            a = an.get(s["id"]) or {}
            c = content.get(s["id"]) or {}
            spec = " · ".join(x for x in (c.get("res"), f"{c['fps']:g}p" if c.get("fps") else "", c.get("orient"),
                                          c.get("camera")) if x) if c else f"{s.get('width')}×{s.get('height')}"
            tags = list(c.get("tags_scan") or [])
            tags = [t for t in tags if t not in (c.get("res"), c.get("orient"), c.get("camera"))]
            tags += [f for f in (c.get("flags") or []) if f not in tags]
            if c.get("tags"):
                tags.append("#" + " #".join(c["tags"][:6]))
            score = c.get("score")
            if score is None and a.get("best") is not None:
                score = int(round(a["best"] * 100))
            tk = ""
            if c.get("take_group"):
                tk = f"Nhóm {c['take_group']}" + (" ★" if c.get("best_take") else "")
            name = s["name"] + (f"\n🔎 {scores[s['id']]:.1f}" if scores and s["id"] in scores else "")
            vals = [name, _fmt_t(s.get("duration")) if s["kind"] == "video" else "ảnh", spec, ", ".join(tags),
                    "" if score is None else str(score), "", tk, c.get("mo_ta") or ("lỗi: " + a["error"] if "error" in a
                                                                                 else ""),
                    DP.clean_text(c.get("chu_tren_hinh")), (c.get("transcript") or "")[:300]]
            for col, x in enumerate(vals):
                it = QTableWidgetItem(str(x))
                it.setData(SRC_ROLE, s["id"])
                if col != 7:
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if col == 0:
                    it.setIcon(self._src_icon(s))
                    it.setToolTip(s["path"])
                if col == 7:
                    it.setToolTip("\n".join(x for x in (c.get("mo_ta"), "Chủ thể: " + ", ".join(c.get("chu_the") or []),
                                                         "Hành động: " + (c.get("hanh_dong") or ""),
                                                         "Bối cảnh: " + (c.get("boi_canh") or ""),
                                                         "Góc máy: " + (c.get("goc_may") or "")) if x))
                if col == 4 and score is not None:
                    it.setForeground(QColor("#35C46E" if score >= 80 else "#F5A524" if score >= 60 else "#F25555"))
                self.an_table.setItem(r, col, it)
            bar = c.get("bar") or []
            lab = QLabel("".join(f"<span style='color:{'#35C46E' if b >= 0.7 else '#F5A524' if b >= 0.45 else '#F25555'}'>"
                                 f"█</span>" for b in bar) or "<span style='color:#5E6A7C'>—</span>")
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setToolTip("Mỗi ô = một khoảng thời gian; xanh = đẹp, cam = tạm, đỏ = kém")
            self.an_table.setCellWidget(r, 5, lab)
        self._filling = False
        ins = DP.insights(self.state["sources"], content, self.state.get("take_groups") or [])
        col = {"info": "#98A3B3", "warn": "#F5A524", "ok": "#35C46E"}
        n_vl = sum(1 for s in srcs if (content.get(s["id"]) or {}).get("mo_ta"))
        head = (f"<b>{len(srcs)}</b> nguồn · đã quét chuyên sâu <b>{sum(1 for s in srcs if s['id'] in content)}</b> · "
                f"đã đọc hiểu AI <b>{n_vl}</b> · nhóm take <b>{len(self.state.get('take_groups') or [])}</b>")
        self.ins_lbl.setText(head + "<br>" + "<br>".join(f"<span style='color:{col[k]}'>• {t}</span>" for k, t in ins))

    def _content_edited(self, item):
        if getattr(self, "_filling", False) or item.column() != 7:
            return
        sid = item.data(SRC_ROLE)
        c = self.state.setdefault("content", {}).setdefault(sid, {})
        if (c.get("mo_ta") or "") == item.text():
            return
        c["mo_ta"] = item.text().strip()
        c["edited"] = True
        self._changed(f"Sửa mô tả {sid}")

    def _selected_content_ids(self):
        rows = sorted({i.row() for i in self.an_table.selectedItems()})
        return [self.an_table.item(r, 0).data(SRC_ROLE) for r in rows if self.an_table.item(r, 0)]

    def do_search(self, query: str | None = None) -> list:
        q = (query if query is not None else self.search_box.text()).strip()
        if not q:
            self._refresh_analysis_table()
            return []
        res = DP.search(self.state.get("content") or {}, self.state["sources"], q)
        hit = {r["id"]: r["score"] for r in res}
        order = [r["id"] for r in res]
        self._refresh_analysis_table(order=order, scores=hit)
        self.an_table.clearSelection()
        if res:
            self.an_table.selectRow(0)
        self._log(f"Tìm '{q}': {len(res)} nguồn khớp" + ("" if res else " (chưa đọc hiểu AI thì chỉ tìm được theo tên / thẻ)"))
        return res

    def run_deep_scan(self):
        st = copy.deepcopy(self.state)

        def job(cancel):
            res, errs = AN.analyze_all(st["sources"], cancelled=cancel.is_set)
            content, groups, errs2 = DP.scan_all({**st, "content": st.get("content") or {}},
                                                 progress=lambda f, l: self.br.job_prog.emit(f, l),
                                                 cancel=cancel.is_set)
            return res, errs + errs2, content, groups
        self._start_job("deep", job, "Quét chuyên sâu…")

    def _done_deep(self, res):
        an, errs, content, groups = res
        self._store_analysis(an, [])
        for sid, c in content.items():                       # giữ phần người dùng sửa / đọc hiểu đã có
            old = (self.state.get("content") or {}).get(sid) or {}
            for k in DP.CONTENT_KEEP:
                if k in old:
                    c[k] = old[k]
        self.state["content"] = content
        self.state["take_groups"] = groups
        for e in errs:
            self._log(f"Lỗi quét {e.get('name')}: {e.get('error')}", "warn")
        self._changed(f"Quét chuyên sâu {len(content)} nguồn · {len(groups)} nhóm take")
        self._refresh_analysis_table()

    def run_understand(self, limit: int | None = None):
        chk = DP.ollama_check()
        self.vl_lbl.setText(("Ollama: " + chk["model"] + " ✓") if chk["ok"] else ("Ollama: " + (chk["error"] or "")))
        if not chk["ok"]:
            QMessageBox.warning(self, "Đọc hiểu bằng AI", (chk["error"] or f"Ollama chưa có model {chk.get('model')}")
                                + "\n\nCài / bật Ollama và model qwen3-vl trên máy (hoặc đặt quick_edit.ollama_url trong "
                                  "cấu hình), rồi thử lại.")
            return
        st = copy.deepcopy(self.state)
        if not st.get("content"):
            QMessageBox.information(self, "Đọc hiểu bằng AI", "Bấm 'Quét chuyên sâu' trước (để biết clip nào có thoại).")
            return
        todo = [s for s in st["sources"] if s["status"] == "ok" and s["kind"] in ("video", "image")
                and (not (st["content"].get(s["id"]) or {}).get("mo_ta")
                     or ((st["content"].get(s["id"]) or {}).get("talking")
                         and not (st["content"].get(s["id"]) or {}).get("transcript")))][: limit or None]
        if not todo:
            QMessageBox.information(self, "Đọc hiểu bằng AI", "Mọi nguồn đã được đọc hiểu.")
            return

        def job(cancel):
            done, errs = set(), []
            talk = [x for x in todo if (st["content"].get(x["id"]) or {}).get("talking")]
            steps = [("vl", x) for x in todo] + [("asr", x) for x in talk]
            t0 = time.time()
            for i, (kind, s) in enumerate(steps):
                if cancel.is_set():
                    break
                if kind == "asr" and i and steps[i - 1][0] == "vl":
                    self.br.job_prog.emit(i / len(steps), "Giải phóng model hình ảnh, chuẩn bị chép lời…")
                    DP.ollama_unload()                          # tránh tràn VRAM card 8 GB
                el = time.time() - t0
                eta = f" · còn ~{el / i * (len(steps) - i) / 60:.0f} phút" if i else ""
                what = "Đọc hình" if kind == "vl" else "Chép lời"
                self.br.job_prog.emit(i / len(steps), f"{what} {i + 1}/{len(steps)}: {s['name']}{eta}")
                if any(e["id"] == s["id"] for e in errs):
                    continue
                try:
                    c = DP.understand_one(s, st["content"], do_transcript=kind == "asr", do_vl=kind == "vl",
                                          frames=st["config"].get("vl_frames"), cancel=cancel.is_set,
                                          progress=lambda m, f=i / len(steps): self.br.job_prog.emit(f, m))
                    st["content"][s["id"]] = c
                    self.br.job_item.emit(s["id"], c)
                    done.add(s["id"])
                except Exception as e:                       # 1 clip lỗi không dừng cả lô
                    errs.append({"id": s["id"], "name": s["name"], "error": str(e)[:300]})
            return {"done": len(done), "errors": errs, "total": len(todo)}
        self._start_job("understand", job, "Đọc hiểu bằng AI…")

    def _set_vl_detail(self):
        v = int(self.vl_detail.currentData())
        if self.state["config"].get("vl_frames") != v:
            self.state["config"]["vl_frames"] = v
            self._changed(f"Mức đọc hiểu AI: {v} khung / clip")

    def _on_job_item(self, sid, c):
        old = (self.state.get("content") or {}).get(sid) or {}
        if old.get("edited"):
            c = {**c, "mo_ta": old.get("mo_ta"), "edited": True}
        self.state.setdefault("content", {})[sid] = {**old, **c}
        self.save_now()                                          # lưu từng clip: dừng giữa chừng không mất
        if self.steps.currentIndex() == 3:
            self._refresh_analysis_table()

    def _done_understand(self, r):
        for e in r["errors"]:
            self._log(f"Đọc hiểu lỗi {e['name']}: {e['error']}", "warn")
        self._changed(f"Đọc hiểu AI: {r['done']}/{r['total']} nguồn ({len(r['errors'])} lỗi)")
        self._refresh_analysis_table()

    # ================================================================== làm mới
    def refresh_all(self):
        self._loading = True
        try:
            self.log_view.clear()
            for e in self.state.get("log", [])[-200:]:
                self._append_log(e)
            m = self.state.get("mode")
            self.mode_group.setExclusive(False)
            for k, b in self.mode_buttons.items():
                b.setChecked(k == m)
            self.mode_group.setExclusive(True)
            if self.state.get("template"):
                i = self.template.findData(self.state["template"])
                if i >= 0:
                    self.template.setCurrentIndex(i)
            cfg = self.state["config"]
            self.aspect.setCurrentText(cfg["aspect"])
            (self.dur_auto if cfg["duration_mode"] == "auto" else self.dur_manual).setChecked(True)
            if cfg.get("duration"):
                self.dur_val.setValue(float(cfg["duration"]))
            self.dur_val.setEnabled(cfg["duration_mode"] == "manual")
            self.notes.setPlainText(cfg.get("notes") or "")
            i = self.fit.findData(cfg.get("fit", "auto"))
            self.fit.setCurrentIndex(max(i, 0))
            self.music_vol.setValue(float(cfg.get("music_volume", 0.35)))
            i = self.vl_detail.findData(int(cfg.get("vl_frames") or 3))
            self.vl_detail.setCurrentIndex(max(i, 0))
            for w, k in ((self.cf_captions, "captions"), (self.cf_cap_preset, "caption_preset"),
                         (self.cf_source_audio, "source_audio"), (self.cf_transition, "transition"),
                         (self.cf_motion, "motion"), (self.cf_color, "color"), (self.cf_logo_pos, "logo_pos")):
                i = w.findData(cfg.get(k, modes.M3_DEFAULTS[k]))
                if i < 0 and k == "color":                           # LUT đặt bằng lệnh: hiện tên
                    w.addItem(cfg[k], cfg[k])
                    i = w.count() - 1
                w.setCurrentIndex(max(i, 0))
            self.cf_voice_vol.setValue(float(cfg.get("voice_volume", 1.0)))
            self.cf_logo.setText(cfg.get("logo") or "")
            self._style_refresh()
            self.cf_logo_size.setValue(float(cfg.get("logo_size", 0.16)))
            sc = self.state.get("script") or SC.default_script()
            self.sc_source.setCurrentIndex(max(self.sc_source.findData(sc.get("source")), 0))
            self.sc_engine.setCurrentIndex(max(self.sc_engine.findData(sc.get("engine") or _default_tts()), 0))
            self._fill_voices()
            if self.sc_text.toPlainText() != (sc.get("text") or ""):
                self.sc_text.setPlainText(sc.get("text") or "")
            self.saved_lbl.setText(f"Bản {self.state['revision']}" if self.state["revision"] else "Chưa lưu lần nào")
        finally:
            self._loading = False
        self.refresh_sources()
        self.refresh_storyboard()
        self._refresh_script_view()
        self._load_thumbs([s["id"] for s in self.state["sources"] if s["id"] not in self._thumbs])

    def refresh_sources(self):
        self.src_list.clear()
        n = {"video": 0, "image": 0, "audio": 0, "bad": 0}
        for s in self.state["sources"]:
            it = QListWidgetItem(self._src_icon(s), src_text(s))
            it.setData(SRC_ROLE, s["id"])
            tip = s["path"]
            if s["status"] != "ok":
                tip += f"\n{s['error']}"
                it.setForeground(QColor(STATUS_COLOR[s["status"]]))
                n["bad"] += 1
            it.setToolTip(tip)
            self.src_list.addItem(it)
            n[s["kind"]] = n.get(s["kind"], 0) + 1
        cur = self.state["config"].get("music")
        self.music.blockSignals(True)
        self.music.clear()
        self.music.addItem("Không dùng nhạc nền", None)
        for s in self.state["sources"]:
            if s["kind"] == "audio" and s["status"] == "ok":
                self.music.addItem(f"{s['name']} ({_fmt_t(s['duration'])})", s["id"])
        self.music.setCurrentIndex(max(self.music.findData(cur), 0) if cur else 0)
        self.music.blockSignals(False)
        cur = (self.state.get("script") or {}).get("audio")
        self.sc_audio.blockSignals(True)
        self.sc_audio.clear()
        self.sc_audio.addItem("Chưa chọn", None)
        for s in self.state["sources"]:
            if s["kind"] == "audio" and s["status"] == "ok":
                self.sc_audio.addItem(f"{s['name']} ({_fmt_t(s['duration'])})", s["id"])
        self.sc_audio.setCurrentIndex(max(self.sc_audio.findData(cur), 0) if cur else 0)
        self.sc_audio.blockSignals(False)
        self.src_info.setText(f"{len(self.state['sources'])} nguồn: {n['video']} video, {n['image']} ảnh, "
                              f"{n['audio']} âm thanh" + (f" — {n['bad']} lỗi / thiếu file" if n["bad"] else "")
                              + ". Kéo thả file / thư mục vào đây; kéo nguồn xuống Storyboard để thêm cảnh.")
        self._refresh_warnings()

    def refresh_storyboard(self):
        edl = self._edl()
        srcs = {s["id"]: s for s in self.state["sources"]}
        self.sb_list.blockSignals(True)
        self.sb_list.clear()
        for e in edl.storyboard():
            s = srcs.get(e.asset_id, {"id": e.asset_id, "kind": e.kind, "status": "missing", "name": "?"})
            mark = {"approved": " ✓", "rejected": " ✗"}.get(e.approval, "")
            it = QListWidgetItem(self._src_icon(s), f"{_fmt_t(e.tl_in)} · {e.duration:.1f}s{mark}\n{s.get('name', '?')}")
            it.setData(SRC_ROLE, e.id)
            it.setData(ASSET_ROLE, e.asset_id)
            it.setToolTip(f"{e.id} · nguồn {e.src_in:.2f}–{e.src_out:.2f}s · {E.APPROVAL_LABEL[e.approval]}\n"
                          f"{e.source_path}")
            self.sb_list.addItem(it)
        self.sb_list.blockSignals(False)
        self.sb_title.setText(f"<b>Storyboard</b>  <span style='color:#98A3B3'>{len(edl.storyboard())} cảnh · "
                              f"{_fmt_t(edl.total_duration())}</span>")
        self._scene_selected()
        self._refresh_warnings()
        if self.steps.currentIndex() == 3:
            self._refresh_plan()
        if self.steps.currentIndex() == 4:
            self._refresh_edl_table()
            self._refresh_draft_view()

    def _refresh_warnings(self):
        errs = self._edl().validate({s["id"]: s for s in self.state["sources"]})
        bad = [s["name"] for s in self.state["sources"] if s["status"] != "ok"]
        out = errs[:6]
        if bad:
            out.append(f"{len(bad)} nguồn lỗi / thiếu file: " + ", ".join(bad[:5]) + ("…" if len(bad) > 5 else ""))
        self.warn_view.setText("\n".join(out) if out else "Không có cảnh báo.")

    def _refresh_plan(self):
        st = self.state
        edl = self._edl()
        srcs = {s["id"]: s for s in st["sources"]}
        lines = [f"Chế độ: {modes.MODES[st['mode']][0] if st.get('mode') else 'CHƯA CHỌN'}"
                 + (f" — {modes.TEMPLATES[st['template']]}" if st.get("template") else ""),
                 f"Tỷ lệ: {st['config']['aspect']}  ·  Thời lượng: "
                 + ("AI đề xuất" if st["config"]["duration_mode"] == "auto" else f"{st['config']['duration']:g} s"),
                 f"Nguồn dùng được: {sum(s['status'] == 'ok' for s in st['sources'])}/{len(st['sources'])}",
                 f"Storyboard: {len(edl.storyboard())} cảnh, {edl.total_duration():.2f} s", ""]
        errs = edl.validate(srcs)
        lines.append("Kiểm tra EDL: " + ("hợp lệ" if not errs else f"{len(errs)} lỗi"))
        lines += [f"  - {x}" for x in errs]
        d = st.get("draft")
        lines += ["", "Bản xem trước: " + ("khớp storyboard" if self._draft_fresh() else
                                          ("cũ — cần cập nhật" if d else "chưa dựng"))]
        self.plan_view.setPlainText("\n".join(lines))

    def _refresh_edl_table(self):
        edl = self._edl()
        srcs = {s["id"]: s for s in self.state["sources"]}
        rows = sorted(edl.entries, key=lambda e: (e.track, e.tl_in))
        self.edl_table.setRowCount(len(rows))
        for r, e in enumerate(rows):
            vals = [e.id, srcs.get(e.asset_id, {}).get("name", e.asset_id), e.track, f"{e.src_in:.2f}",
                    f"{e.src_out:.2f}", f"{e.tl_in:.2f}", f"{e.tl_out:.2f}", E.APPROVAL_LABEL[e.approval], e.reason,
                    "chưa phân tích" if e.quality is None else f"{e.quality:.2f}", e.source_path]
            for c, x in enumerate(vals):
                self.edl_table.setItem(r, c, QTableWidgetItem(str(x)))
