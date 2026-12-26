"""Cua so chinh klacut (PySide6): media, preview ban nhap, timeline, inspector, History, agent, phu de, xuat."""
from __future__ import annotations

import html
import json
import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget,
                               QTabWidget, QTextBrowser, QToolBar, QToolButton, QVBoxLayout, QWidget)

try:  # xem truoc can QtMultimedia (co trong goi PySide6 day du)
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAS_MEDIA = True
except Exception:  # pragma: no cover
    HAS_MEDIA = False

from .audio_device import ensure_default, follow_default
from .. import project as P
from ..commands import run_doctor
from ..session import Session
from ..subtitles import parse_srt, to_srt
from ..util import fmt_time, load_config
from .dialogs import ApprovalDialog, ExportDialog, RallyDialog, SettingsDialog, form_dialog, text_dialog
from . import layout as L
from . import theme as T
from .icons import icon
from .library import LibraryPanel
from .media_cache import MediaCache
from .timeline_widget import TimelineWidget

FORMATS = {
    "TikTok / Reels / Shorts 9:16 (1080×1920)": (1080, 1920),
    "Dọc 4:5 (1080×1350)": (1080, 1350),
    "Vuông 1:1 (1080×1080)": (1080, 1080),
    "Ngang 16:9 (1920×1080)": (1920, 1080),
}


class Bridge(QObject):
    """Cau noi tu thread nen -> thread giao dien (signal xep hang an toan)."""
    asyncDone = Signal(int, object, object)
    log = Signal(str, str)
    progress = Signal(float)
    approval = Signal(str)
    agentDone = Signal()


def apply_dark(app: QApplication) -> None:
    T.apply(app)


def PV_LABEL(q) -> str:
    from .. import preview as PV
    return PV.QUALITY_LABEL.get(q or "vua", "")


class _ResizeWatch(QObject):
    """Gọi lại khi widget đổi cỡ (khung giữa hẹp / rộng -> gộp / tách tab)."""

    def __init__(self, w: QWidget, cb):
        super().__init__(w)
        self._cb = cb
        w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if ev.type() == QEvent.Type.Resize:
            self._cb()
        return False


FOLDER_SNAP = "anh_chup"


class MainWindow(QMainWindow):
    def __init__(self, project_dir: str | None = None):
        super().__init__()
        self.setWindowTitle("KLACUT")
        self.resize(1600, 960)
        # 24/11/2026: trước đặt cứng 1100x700 -> màn dọc 1080 px / laptop DPI 125% bị ép tràn. Giờ để bố cục tự quyết
        # (đo thật: tối thiểu ~770x620), chỉ chặn mức quá nhỏ.
        self.setMinimumSize(640, 480)
        self.sess: Session | None = None
        self.proj: dict | None = None
        self.last_mtime = 0.0
        self.bridge = Bridge()
        self.bridge.asyncDone.connect(self._on_async_done)
        self.bridge.log.connect(self.on_agent_log)
        self.bridge.progress.connect(self.on_progress)
        self.bridge.approval.connect(self.show_approval)
        try:                                       # Mốc 5: mọi tác vụ cloud trả phí phải qua hộp thoại duyệt này
            from .paid_dialog import install as _install_paid
            self._paid_approver = _install_paid(self)
        except Exception as e:                     # không có hộp thoại -> tác vụ trả phí bị chặn (an toàn)
            import sys as _s
            print(f"[KLACUT] Không cài được hộp thoại duyệt chi phí: {e}", file=_s.stderr)
        self.bridge.agentDone.connect(self.on_agent_done)
        self._callbacks: dict[int, object] = {}
        self._cb_id = 0
        self.agent = None
        self.agent_busy = False
        self._approval_evt = threading.Event()
        self._approval_answer = "approved"
        self.draft_rev = -1
        self.draft_path: str | None = None
        self.pv_src: dict | None = None         # bản xem trước đang nạp trong trình phát (path, offset, rev, full)
        self._pv_seek: float | None = None      # vị trí (giây timeline) cần tua khi file vừa nạp xong
        self._pv_play = False                   # nạp xong thì phát
        self._pv_resume: float | None = None    # hết đoạn phát nhanh -> chờ bản đầy đủ rồi phát tiếp từ đây
        self._play_from = 0.0                   # vị trí bắt đầu phát (nút Dừng quay về đây)
        self._want_play_at: float | None = None # muốn phát từ giây này, đang chờ đoạn đó dựng xong
        self._pv_ext_pending = False            # đã xin đoạn dài hơn để nối tiếp khi sắp hết đoạn đang phát
        self._pv_intent = False                 # người dùng đang muốn PHÁT (kể cả lúc file đang nạp)
        self._pv_counts = (0, 0)
        from .preview_ctl import PreviewController
        self.pv = PreviewController(self)
        # chạy kiểm thử không màn hình: không tự dựng nền (trừ khi bật rõ ràng bằng biến môi trường)
        self.pv.enabled = not (QApplication.platformName() == "offscreen"
                               and not os.environ.get("KLACUT_PREVIEW_OFFSCREEN"))
        self.selected: str | None = None
        self._build_ui()
        self._build_menu()
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.tick)
        self.watch.start(600)
        self.autover = QTimer(self)                          # Mốc 6: phiên bản tự động định kỳ (10 phút, nếu có đổi)
        self.autover.timeout.connect(self._autosave_version)
        self.autover.start(10 * 60 * 1000)
        if project_dir:
            self.open_project(project_dir)

    # ================================================================ UI
    # ================================================================ UI
    def _panel(self, title: str, body: QWidget, tools: list | None = None, right: QWidget | None = None,
               ic: str | None = None) -> QWidget:
        """Khung panel: thanh tiêu đề (icon + tên) + nội dung."""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("panelHeader")
        head.setMinimumHeight(38)
        h = QHBoxLayout(head)
        h.setContentsMargins(10, 2, 6, 2)
        h.setSpacing(4)
        if ic:
            il = QLabel()
            il.setPixmap(icon(ic, T.C["accent2"]).pixmap(16, 16))
            h.addWidget(il)
        lab = QLabel(title)
        lab.setObjectName("panelTitle")
        h.addWidget(lab)
        h.addStretch(1)
        if right is not None:
            h.addWidget(right)
        for icn, tip, fn in (tools or []):
            b = QToolButton()
            b.setIcon(icon(icn))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False, f=fn: f())
            h.addWidget(b)
        v.addWidget(head)
        v.addWidget(body, 1)
        return box

    def _tool(self, ic: str, tip: str, fn, size: int = 18, checkable: bool = False) -> QToolButton:
        b = QToolButton()
        b.setIcon(icon(ic))
        b.setIconSize(QSize(size, size))
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.clicked.connect(lambda checked=False: fn())
        return b

    def _build_toolbar(self):
        """Header: ☰ menu · logo KLACUT · KLACUT · dự án · trạng thái lưu · không gian làm việc · tìm lệnh · cài đặt."""
        from . import shell as S
        head = QWidget()
        head.setObjectName("header")
        head.setFixedHeight(50)
        h = QHBoxLayout(head)
        h.setContentsMargins(8, 4, 12, 4)
        h.setSpacing(6)
        self.b_menu = QToolButton()
        self.b_menu.setIcon(icon("menu"))
        self.b_menu.setIconSize(QSize(18, 18))
        self.b_menu.setToolTip("Menu: Tệp, Sửa, Dựng nhanh, Nhịp nhạc, Hiệu ứng, Tách người, Công cụ")
        self.b_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.app_menu = QMenu(self)
        self.b_menu.setMenu(self.app_menu)
        h.addWidget(self.b_menu)
        h.addSpacing(4)
        h.addWidget(S.LogoMark(24))
        h.addSpacing(2)
        h.addWidget(S.Wordmark("KLACUT", 14.5))
        h.addWidget(S.vsep())
        # dự án: bấm để mở menu Dự án mới / Mở / Mở thư mục
        self.proj_lbl = QToolButton()
        self.proj_lbl.setObjectName("headBtn")
        self.proj_lbl.setText("Chưa mở dự án")
        self.proj_lbl.setIcon(icon("folder"))
        self.proj_lbl.setIconSize(QSize(16, 16))
        self.proj_lbl.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.proj_lbl.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.proj_lbl.setToolTip("Dự án đang mở — bấm để tạo / mở dự án khác")
        pm = QMenu(self)
        pm.addAction(icon("new"), "Dự án mới…  (Ctrl+N)", self.new_project)
        pm.addAction(icon("folder"), "Mở dự án…  (Ctrl+O)", self.open_dialog)
        self._recent_menu(pm)
        self.a_open_dir = pm.addAction(icon("folder"), "Mở thư mục dự án", self.open_project_folder)
        self.proj_lbl.setMenu(pm)
        h.addWidget(self.proj_lbl)
        self.save_ic = QLabel()
        self.save_ic.setPixmap(icon("cloud_check", T.C["ok"]).pixmap(16, 16))
        self.save_lbl = QLabel("")
        self.save_lbl.setObjectName("saveOk")
        self.save_lbl.setToolTip("KLACUT ghi project.json ngay sau mỗi thao tác (có Lịch sử để hoàn tác)")
        h.addWidget(self.save_ic)
        h.addWidget(self.save_lbl)
        h.addStretch(1)
        wl = QLabel()
        wl.setPixmap(icon("workspace", T.C["dim"]).pixmap(16, 16))
        h.addWidget(wl)
        wt = QLabel("Không gian làm việc:")
        wt.setObjectName("headDim")
        h.addWidget(wt)
        self.ws_combo = QComboBox()
        self.ws_combo.setObjectName("headCombo")
        self.ws_combo.addItems(list(S.WORKSPACES))
        self.ws_combo.setToolTip("Sắp xếp nhanh kích thước các panel (không đổi dữ liệu dự án)")
        self.ws_combo.activated.connect(lambda *_: S.apply_workspace(self, self.ws_combo.currentText()))
        h.addWidget(self.ws_combo)
        h.addSpacing(6)
        self.search = S.SearchBox(self._search_entries)
        self.search.setMinimumWidth(220)
        self.search.setMaximumWidth(320)
        h.addWidget(self.search, 1)
        h.addSpacing(4)
        h.addWidget(self._tool("settings", "Cài đặt (API key, đường dẫn…)", self.open_settings, 18))
        self.setMenuWidget(head)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)

    def _build_ui(self):
        from . import shell as S
        self._build_toolbar()
        # --- media bin (lưới ảnh thu nhỏ)
        try:
            from .media_list import MediaList
            self.media_list = MediaList()        # kéo 1 hoặc nhiều media ra timeline
        except Exception as e:
            print(f"[klacut] media_list: {e}", file=sys.stderr)
            self.media_list = QListWidget()
        self.media_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.media_list.setIconSize(QSize(128, 72))
        self.media_list.setGridSize(QSize(142, 112))
        self.media_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.media_list.setMovement(QListWidget.Movement.Static)
        self.media_list.setWordWrap(True)
        self.media_list.itemClicked.connect(self.on_media_clicked)
        self.media_list.itemDoubleClicked.connect(self.on_media_double)
        self.media_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.media_list.customContextMenuRequested.connect(self.on_media_menu)
        from PySide6.QtWidgets import QAbstractItemView
        self.media_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        media_box = S.MediaDrop()
        media_box.dropped.connect(self.import_paths)
        media_box.resized.connect(self._compact_media_filters)
        mh = QHBoxLayout(media_box)
        mh.setContentsMargins(6, 8, 8, 8)
        mh.setSpacing(8)
        # cột danh mục: lọc danh sách media đang có / mở thư viện tương ứng / mở thư mục dự án
        fcol = QWidget()
        fv = QVBoxLayout(fcol)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(2)
        self.media_filter = ""
        self._filter_btns = []
        for ic, lab, kind in (("workspace", "Tất cả", ""), ("video", "Video", "video"), ("image", "Ảnh", "image"),
                              ("music", "Âm thanh", "audio")):
            b = QPushButton(lab)
            b.setObjectName("filterBtn")
            b.setIcon(icon(ic))
            b.setIconSize(QSize(16, 16))
            b.setCheckable(True)
            b.setChecked(kind == "")
            b.setToolTip(f"Chỉ hiện media loại: {lab}" if kind else "Hiện mọi media của dự án")
            b.clicked.connect(lambda checked=False, k=kind: self.set_media_filter(k))
            fv.addWidget(b)
            self._filter_btns.append((kind, b))
            b.setProperty("full", lab)
        for ic, lab, fn, tip in (("text", "Văn bản", lambda: self.editor_category("mg"), "Mở Thư viện: chữ & đồ họa"),
                                 ("sticker", "Sticker", lambda: self.editor_category("sticker"), "Mở Thư viện: sticker"),
                                 ("sparkle", "Hiệu ứng", lambda: self.editor_category("fx"), "Mở Thư viện: hiệu ứng hạt")):
            b = QPushButton(lab)
            b.setObjectName("filterBtn")
            b.setIcon(icon(ic))
            b.setIconSize(QSize(16, 16))
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False, f=fn: f())
            b.setProperty("full", lab)
            fv.addWidget(b)
        fv.addSpacing(10)
        b_dir = QPushButton("Thư mục dự án")
        b_dir.setObjectName("filterBtn")
        b_dir.setIcon(icon("folder"))
        b_dir.setIconSize(QSize(16, 16))
        b_dir.setToolTip("Mở thư mục dự án trong Explorer")
        b_dir.clicked.connect(self.open_project_folder)
        b_dir.setProperty("full", "Thư mục dự án")
        fv.addWidget(b_dir)
        fv.addStretch(1)
        fcol.setFixedWidth(118)
        self._media_fcol = fcol
        mh.addWidget(fcol)
        mv = QVBoxLayout()
        mv.setSpacing(6)
        b_imp = QPushButton("  Nhập media…")
        b_imp.setIcon(icon("import", "#FFFFFF"))
        b_imp.setObjectName("primary")
        b_imp.setToolTip("Nhập video / ảnh / âm thanh vào dự án (Ctrl+I) — hoặc kéo thả file vào khung này")
        b_imp.clicked.connect(self.import_media)
        mv.addWidget(b_imp)
        zone = QFrame()
        zone.setObjectName("dropZone")
        zl = QHBoxLayout(zone)
        zl.setContentsMargins(10, 6, 10, 6)
        zi = QLabel()
        zi.setPixmap(icon("upload_cloud", T.C["dim"]).pixmap(22, 22))
        zl.addWidget(zi)
        zt = QLabel("Kéo thả file vào đây\nhoặc bấm “Nhập media…”")
        zt.setObjectName("hint")
        zt.setWordWrap(True)
        zl.addWidget(zt, 1)
        media_box.zone = zone
        mv.addWidget(zone)
        mv.addWidget(self.media_list, 1)
        hint = QLabel("Nhấp đúp = đưa vào timeline · Ctrl/Shift+chọn nhiều rồi KÉO ra timeline hoặc chuột phải › "
                      "Thêm vào timeline")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        mv.addWidget(hint)
        fmt = QLabel("Hỗ trợ: MP4, MOV, MKV, AVI, WEBM, MP3, WAV, M4A, PNG, JPG, WEBP")
        fmt.setObjectName("hint")
        fmt.setWordWrap(True)
        mv.addWidget(fmt)
        mh.addLayout(mv, 1)
        self.library = LibraryPanel()
        self.library.activated.connect(self.on_library)
        self.library.clicked.connect(self.on_library_click)
        ua = self.library.user_audio
        ua.preview.connect(self.preview_audio)
        ua.add.connect(self.add_user_audio)
        ua.addLibrary.connect(self.add_audio_library)
        ua.rescan.connect(lambda: self._lib_job("audiolib_scan", {}))
        self.left_tabs = QTabWidget()
        self.left_tabs.setDocumentMode(True)
        self.left_tabs.setObjectName("inspectorTabs")
        self.left_tabs.setIconSize(QSize(14, 14))
        self.left_tabs.addTab(media_box, icon("film"), "Media")
        self.left_tabs.addTab(self.library, icon("library"), "Thư viện")
        self.left_tabs.addTab(self._build_agent(), icon("sparkle"), "Agent AI")
        try:                                       # Smart Scene + Auto QC: lỗi module mới không làm hỏng giao diện cũ
            self.left_tabs.addTab(self._build_smartscene_launcher(), icon("film"), "Phân cảnh")
        except Exception as e:
            print(f"[KLACUT] Phân cảnh & QC không mở được: {e}", file=sys.stderr)
        self.left_tabs.setTabToolTip(0, "Media của dự án")
        self.left_tabs.setTabToolTip(1, "Thư viện chữ, đồ họa, hiệu ứng, sticker, phụ đề, âm thanh")
        self.left_tabs.setTabToolTip(2, "Agent AI dựng video theo yêu cầu")
        # --- monitor
        mon = QWidget()
        mon.setObjectName("monitor")
        pv = QVBoxLayout(mon)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(0)
        self.mon_stack = QStackedWidget()
        # 24/11/2026: trên Windows khung video tự báo chiều cao tối thiểu = chiều cao lúc vừa hiện (đo thật: 391 px)
        # -> khung Chương trình bị ép >= 503 px, thanh ngăn timeline KHÔNG kéo lên được. Bỏ qua cỡ tự báo, tối thiểu cứng.
        self.mon_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.mon_stack.setMinimumHeight(110)        # 24/11: 140 -> 110: chừa chỗ kéo timeline lên ở 1366 @125% (khung Nguồn hiện)
        ph = QLabel("Bấm  F5  để dựng bản nháp và xem trước\n\nBản nháp tự cũ đi khi bạn sửa timeline")
        ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph.setWordWrap(True)                       # khung hẹp: chữ xuống dòng, không ép rộng
        ph.setObjectName("hint")
        ph.setStyleSheet(f"background:{T.C['bg0']}; font-size: 11pt;")
        self.mon_stack.addWidget(ph)
        self.mon_ph = ph
        self._ph_text = ph.text()
        # 24/11: chỉnh chữ trực tiếp trên khung Chương trình (phủ lên ảnh khung hình; xem gui/text_overlay.py)
        from .text_overlay import TextOverlay
        self.text_ov = TextOverlay(ph)
        self._still_excluded: set = set()
        if HAS_MEDIA:
            self.video = QVideoWidget()
            self.video.setMinimumSize(240, 140)          # thấp hơn -> kéo timeline lên được cao (trước 300)
            self.video.setStyleSheet("background:black;")
            self.player = QMediaPlayer()
            self.audio_out = follow_default(QAudioOutput())
            self.player.setAudioOutput(self.audio_out)
            self.player.setVideoOutput(self.video)
            self.player.positionChanged.connect(self.on_player_pos)
            self.player.mediaStatusChanged.connect(self._on_media_status)
            self.player.playbackStateChanged.connect(self._sync_play_icon)
            self.mon_stack.addWidget(self.video)
            from .video_rebind import VideoRebinder      # đổi chỗ / hiện lại -> gắn lại hình (chống khung đen)
            self.video_rebinder = VideoRebinder(self.video, lambda: self._rebind_video("monitor"),
                                                lambda: not self.player.source().isEmpty())
        else:
            self.player = None
            ph.setText("Thiếu QtMultimedia: cài đầy đủ PySide6 (pip install PySide6) để xem trước.")
        pv.addWidget(self.mon_stack, 1)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.sliderMoved.connect(self.on_seek)
        self.seek.setToolTip("Tua theo timeline")
        sk = QWidget()
        skl = QHBoxLayout(sk)
        skl.setContentsMargins(12, 8, 12, 0)
        skl.addWidget(self.seek)
        pv.addWidget(sk)
        # 24/11/2026: hàng nút CO GIÃN (trước ép khung Chương trình rộng >= 546 px) — thiếu chỗ thì gom vào nút »
        items: list = []
        self.tc_lbl = QLabel("00:00.00")
        self.tc_lbl.setObjectName("timecode")
        self.tc_lbl.setToolTip("Vị trí playhead")
        items.append(self.tc_lbl)
        slash = QLabel("/")
        slash.setObjectName("timecodeDim")
        items.append(slash)
        self.dur_lbl = QLabel("00:00.00")
        self.dur_lbl.setObjectName("timecodeDim")
        self.dur_lbl.setToolTip("Tổng thời lượng timeline")
        items.append(self.dur_lbl)
        items.append("~")
        items.append(self._tool("prev", "Về đầu (Home)", lambda: self.jump(0.0)))
        items.append(self._tool("back", "Lùi 1 giây (Shift+←)", lambda: self.jump(self.timeline.playhead - 1)))
        self.b_play = self._tool("play", "Phát / dừng (Space)", self.toggle_play, 22)
        self.b_play.setObjectName("playBtn")
        self.b_play.setStyleSheet(f"QToolButton#playBtn {{ background: {T.C['accent']}; border-radius: 8px; padding: 7px; }}"
                                  f"QToolButton#playBtn:hover {{ background: {T.C['accent2']}; }}")
        self.b_play.setIcon(icon("play", "#FFFFFF"))
        items.append(self.b_play)
        self.b_stop_pv = self._tool("stop", "Dừng (về chỗ bắt đầu phát)", self.stop_play)
        items.append(self.b_stop_pv)
        items.append(self._tool("fwd", "Tới 1 giây (Shift+→)", lambda: self.jump(self.timeline.playhead + 1)))
        items.append(self._tool("next", "Tới cuối (End)", lambda: self.jump(P.timeline_duration(self.proj or {"tracks": [], "captions": {"items": []}}))))
        self.b_snap = self._tool("camera", "Chụp khung hình (Ctrl+Alt+E): ảnh PNG đủ độ phân giải, y như video xuất "
                                           "(chữ, phụ đề, hiệu ứng) → lưu vào anh_chup trong dự án và thêm vào Media",
                                 self.snapshot_program)
        items.append(self.b_snap)
        items.append("~")
        if HAS_MEDIA:
            vi = QLabel()
            vi.setPixmap(icon("speaker", T.C["dim"]).pixmap(16, 16))
            items.append(vi)
            self.vol = QSlider(Qt.Orientation.Horizontal)
            self.vol.setRange(0, 100)
            self.vol.setValue(100)
            self.vol.setFixedWidth(84)
            self.vol.setToolTip("Âm lượng xem trước (không đổi âm lượng trong video xuất)")
            self.vol.valueChanged.connect(lambda v: self.audio_out.setVolume(v / 100.0))
            items.append(self.vol)
        self.transport_bar = S.elastic_bar(items, "programCtlBar")
        tr = QWidget()
        row = QHBoxLayout(tr)
        row.setContentsMargins(8, 2, 10, 8)
        row.addWidget(self.transport_bar)
        pv.addWidget(tr)
        self.draft_lbl = QLabel("")
        self.draft_lbl.setObjectName("hint")
        self.b_draft = QPushButton("  Dựng bản nháp (F5)")
        self.b_draft.setIcon(icon("render"))
        self.b_draft.setToolTip("Dựng lại bản xem trước cả timeline ngay rồi phát (F5). Bình thường KLACUT tự dựng "
                                "nền sau mỗi lần sửa — chỉ các đoạn bị sửa mới dựng lại")
        from .. import preview as PV
        self.pv_quality = QComboBox()
        self.pv_quality.setToolTip("Chất lượng XEM TRƯỚC (thấp = dựng nhanh hơn). Không ảnh hưởng video xuất")
        for k in ("thap", "vua", "cao"):
            self.pv_quality.addItem(PV.QUALITY_LABEL[k], k)
        self.pv_quality.setCurrentIndex(["thap", "vua", "cao"].index(self.pv.quality))
        self.pv_quality.currentIndexChanged.connect(lambda i: self._set_pv_quality(self.pv_quality.itemData(i)))
        self.pv.progress.connect(self._pv_progress)
        self.pv.ready.connect(self._pv_ready)
        self.pv.failed.connect(self._pv_failed)
        self.b_draft.clicked.connect(self.build_draft)
        self.b_ref = QPushButton("  Video tham chiếu")
        self.b_ref.setIcon(icon("reference"))
        self.b_ref.setToolTip("Lấy ý tưởng & thiết kế từ video mẫu (file hoặc link TikTok/YouTube/Facebook) → bảng prompt → dựng"
                              " (Ctrl+Shift+R)")
        self.b_ref.clicked.connect(self.open_reference)
        self.b_bigmon = self._tool("expand", "Phóng to khung Chương trình (ẩn/hiện các panel khác)", self.toggle_big_monitor, 16)
        self.b_bigmon.setCheckable(True)
        drow = QWidget()
        dl = QHBoxLayout(drow)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(6)
        # 24/11/2026: nhãn trạng thái co lại được, các nút vào thanh co giãn (trước ép tiêu đề rộng >= 627 px)
        self.draft_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.draft_lbl.setMinimumWidth(0)
        dl.addWidget(self.draft_lbl, 1)
        self.b_align = self._build_align_button()
        self.draft_bar = S.elastic_bar([self.b_draft, self.b_bigmon, self.b_align, self.pv_quality, self.b_ref],
                                       "programHeadBar")
        self.draft_bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        dl.addWidget(self.draft_bar)
        drow.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        # SOURCE MONITOR (23/11/2026): panel "Nguồn" RIÊNG cạnh "Chương trình" (kiểu Premiere) — mỗi panel kéo ra
        # cửa sổ / màn hình riêng độc lập. Module riêng: lỗi không làm hỏng khung cũ.
        self.source = None
        self.src_box = None
        self.mon_tabs = None                                      # (bản 23/11 sáng dùng tab — giữ tên cho tương thích)
        mon.setFocusPolicy(Qt.FocusPolicy.ClickFocus)            # bấm vào khung Chương trình -> Space phát timeline
        try:
            from .source_monitor import SourceMonitor
            self.source = SourceMonitor()
            b_hide = QToolButton()
            b_hide.setIcon(icon("minus"))
            b_hide.setToolTip("Ẩn khung Nguồn (nhấp đúp video trong Media để mở lại)")
            b_hide.clicked.connect(self.hide_source)
            self.src_box = self._panel("Nguồn", self.source, right=b_hide, ic="video")
            self.src_box.setMinimumWidth(220)
        except Exception as e:
            self.source = None
            self.src_box = None
            print(f"[KLACUT] Source Monitor không mở được: {e}", file=sys.stderr)
        monitor_panel = self._panel("Chương trình", mon, right=drow, ic="monitor")
        self.prog_box = monitor_panel
        # --- tab phải (Inspector)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setObjectName("inspectorTabs")
        self.tabs.setIconSize(QSize(14, 14))
        self.tabs.addTab(self._build_inspector(), icon("props"), "Thuộc tính")
        _cap_page = self._build_captions()
        _cap_scroll = QScrollArea()                # ô SRT kéo cao được -> cả tab cuộn khi màn thấp
        _cap_scroll.setObjectName("captionsScroll")
        _cap_scroll.setWidgetResizable(True)
        _cap_scroll.setFrameShape(QScrollArea.NoFrame)
        _cap_scroll.setWidget(_cap_page)
        self.sub_panel = None
        try:                                       # giao diện phụ đề 2 tầng mới; lỗi -> quay về tab cũ
            from .subtitle_panel import SubtitleVoicePanel
            from .subtitle_panel.backend import MainBackend
            self.sub_panel = SubtitleVoicePanel(
                MainBackend(self),
                actions={"generate": self.captions_generate, "import": self.captions_import,
                         "export": self.captions_export, "align": self.align_script_dialog,
                         "effects": self.caption_preset_dialog,
                         "ai_cards": self.captions_ai_cards, "keywords": self.captions_keyword_tiers,
                         "rows": self.captions_edit_rows,
                         "clear": lambda: self.run_cmd("captions_clear", {}), "tts": self._tts_run},
                run_async=self.run_async, background=self._sub_background)
            self.sub_panel.statusMessage.connect(lambda m: self.status_lbl.setText(m))
            _sub_scroll = QScrollArea()
            _sub_scroll.setObjectName("captionsScroll")
            _sub_scroll.setWidgetResizable(True)
            _sub_scroll.setFrameShape(QScrollArea.NoFrame)
            _sub_scroll.setWidget(self.sub_panel)
            self.tabs.addTab(_sub_scroll, icon("mic"), "Phụ đề && giọng")
            self.tabs.addTab(self._build_history(), icon("history"), "Lịch sử")
            self._legacy_caption_page = _cap_scroll        # tab cũ không còn hiện; giữ widget ẩn vì mã khác còn đọc ô của nó
        except Exception as e:
            self.sub_panel = None
            print(f"[KLACUT] Giao diện phụ đề mới không mở được, dùng bản cũ: {e}", file=sys.stderr)
            self.tabs.addTab(_cap_scroll, icon("mic"), "Phụ đề && giọng")
            self.tabs.addTab(self._build_history(), icon("history"), "Lịch sử")
        self.product_tab = None
        try:                                       # AI MEDIA HUNTER: lỗi module mới không được làm hỏng giao diện cũ
            from .hunter_panel import HunterPanel
            self.hunter_panel = HunterPanel(self)
            self.tabs.addTab(self.hunter_panel, icon("search"), "Tìm tư liệu AI")
        except Exception as e:
            self.hunter_panel = None
            print(f"[KLACUT] Tìm tư liệu AI không mở được: {e}", file=sys.stderr)
        self.remake_panel = None
        self.remake_tab = None
        self.aimc_panel = None
        self._mount_remake()
        self._mount_product_tab()
        self.top_split = top = QSplitter(Qt.Orientation.Horizontal)
        top.setObjectName("topSplit")
        top.setChildrenCollapsible(False)
        self.left_card = S.card(self.left_tabs)
        self.left_card.setMinimumWidth(180)   # 24/11: 180+280+210 vừa màn dọc 720 px (@150%)
        if self.src_box is not None:
            self.mon_split = QSplitter(Qt.Orientation.Horizontal)       # [Nguồn | Chương trình]
            self.mon_split.setObjectName("monSplit")
            self.mon_split.setChildrenCollapsible(False)
            self.mon_split.setOpaqueResize(False)
            self.mon_split.addWidget(self.src_box)
            self.mon_split.addWidget(monitor_panel)
            self.mon_split.setStretchFactor(1, 1)
            self.src_box.hide()                     # mặc định như cũ: chỉ khung Chương trình; mở Nguồn khi cần
            self._src_shown = False
            # 24/11/2026: hẹp không đủ cho 2 khung cạnh nhau -> TỰ gộp Nguồn / Chương trình thành 2 tab (không đổi
            # cha của khung video -> không mất hình), đủ rộng thì tự tách lại. Chế độ: auto | split | tabs.
            from PySide6.QtWidgets import QTabBar
            self.mon_tabbar = QTabBar()
            self.mon_tabbar.setObjectName("monTabBar")
            self.mon_tabbar.setDocumentMode(True)
            self.mon_tabbar.setExpanding(False)
            self.mon_tabbar.addTab(icon("video"), "Nguồn")
            self.mon_tabbar.addTab(icon("monitor"), "Chương trình")
            self.mon_tabbar.setCurrentIndex(1)
            self.mon_tabbar.hide()
            self.mon_tabbar.currentChanged.connect(
                lambda i: (setattr(self, "_mon_last", "source" if i == 0 else "program"), self._apply_mon_layout()))
            self.mon_wrap = QWidget()
            mw = QVBoxLayout(self.mon_wrap)
            mw.setContentsMargins(0, 0, 0, 0)
            mw.setSpacing(0)
            mw.addWidget(self.mon_tabbar)
            mw.addWidget(self.mon_split, 1)
            self._mon_mode = "auto"
            self._mon_compact = False
            self._big_mode = False
            self._src_big = False
            self.mon_card = S.card(self.mon_wrap)
            self._mon_watch = _ResizeWatch(self.mon_card, self._apply_mon_layout)
        else:
            self.mon_split = None
            self.mon_card = S.card(monitor_panel)
        self.mon_card.setMinimumWidth(280)
        self.right_card = S.card(self.tabs)
        self.right_card.setMinimumWidth(210)
        # Cột trái / phải KHÔNG được ép chiều cao tối thiểu của cả hàng trên (trang tab cao nhất từng chặn kéo
        # timeline lên). Trang nào cao hơn chỗ còn lại thì phần dưới tự cuộn / thu gọn.
        self.left_tabs.setMinimumHeight(160)
        self.tabs.setMinimumHeight(160)
        top.addWidget(self.left_card)
        top.addWidget(self.mon_card)
        top.addWidget(self.right_card)
        # co giãn cửa sổ: cả 3 cột đổi cỡ THEO TỈ LỆ (trước chỉ cột giữa -> thu nhỏ thì khung xem trước bị bóp hết)
        top.setStretchFactor(0, 2)
        top.setStretchFactor(1, 5)
        top.setStretchFactor(2, 3)
        top.setSizes([400, 820, 520])
        top.setOpaqueResize(False)                 # kéo thanh ngăn: vẽ vạch, thả mới đổi cỡ -> hết giật (video/panel nặng)
        # --- timeline
        self.timeline = TimelineWidget()
        self.media_cache = MediaCache()
        self.timeline.set_cache(self.media_cache)
        self.media_cache.updated.connect(self.refresh_media_icons)
        self.timeline.command.connect(self.run_cmd)
        self.timeline.batch.connect(self.run_batch)
        self.timeline.selectionChanged.connect(self.on_select)
        self._wire_text_overlay()
        self.timeline.playheadChanged.connect(self.on_playhead)
        if hasattr(self.timeline, "mediaDropped"):
            self.timeline.mediaDropped.connect(self.on_media_dropped)
        if hasattr(self.timeline, "libraryDropped"):
            self.timeline.libraryDropped.connect(self.on_library_dropped)
        if hasattr(self.timeline, "sourceDropped"):
            self.timeline.sourceDropped.connect(self.on_source_dropped)
        if self.source is not None:
            self.source.set_cache(self.media_cache)
            self.source.placeRequested.connect(self.on_source_place)
            self.source.snapshotRequested.connect(self.on_source_snapshot)
            self.source.playStarted.connect(self._pause_program)
            self.source.message.connect(lambda t: self.statusBar().showMessage(t, 6000))
        self._still_timer = QTimer(self)
        self._still_timer.setSingleShot(True)
        self._still_timer.setInterval(300)
        self._still_timer.timeout.connect(self.update_still)
        self._still_busy = False
        self._still_again = False
        sc = QScrollArea()
        sc.setWidget(self.timeline)
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tl_panel = QWidget()
        tl_panel.setObjectName("timelinePanel")
        tv = QVBoxLayout(tl_panel)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(0)
        tv.addWidget(self._build_timeline_bar())
        tv.addWidget(self._build_meter_split(sc), 1)
        self.tl_card = S.card(tl_panel)
        self.tl_card.setMinimumHeight(160)         # 24/11: 200 -> 160 cho vừa laptop 1366x768 ở DPI 125%
        self.main_split = split = QSplitter(Qt.Orientation.Vertical)
        split.setObjectName("mainSplit")
        split.setChildrenCollapsible(False)
        split.addWidget(top)
        split.addWidget(self.tl_card)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([560, 360])
        split.setOpaqueResize(False)               # kéo timeline lên/xuống không còn giật/nhảy
        self._setup_detach(monitor_panel, tl_panel)
        bg = QWidget()
        bg.setObjectName("appBg")
        bl = QVBoxLayout(bg)
        bl.setContentsMargins(8, 8, 8, 6)
        # Vùng làm việc trung tâm: trang 0 = dựng chính (giữ nguyên), trang 1 = KLACUT Quick Edit (tạo khi mở lần đầu)
        self.central_stack = QStackedWidget()
        self.central_stack.addWidget(split)
        bl.addWidget(self.central_stack)
        self.qe_panel = None
        self.setCentralWidget(bg)
        self._build_category_toolbar()
        self._build_status()
        QShortcut(QKeySequence("F5"), self, activated=self.build_draft)
        QShortcut(QKeySequence("Ctrl+Alt+E"), self, activated=self.snapshot_active)
        self.sfx_player = None

    def _build_meter_split(self, timeline_area: QWidget) -> QWidget:
        """Timeline | thanh đo âm lượng L/R bên phải (kéo thanh chia để đổi bề rộng, ẩn / hiện bằng nút trên thanh
        công cụ timeline; nhớ sau khi đóng phần mềm)."""
        from . import audio_meter as AM
        from .timeline_widget import load_ui_prefs
        sp = QSplitter(Qt.Orientation.Horizontal)
        sp.setObjectName("tlMeterSplit")
        sp.setChildrenCollapsible(False)
        sp.setHandleWidth(4)
        sp.addWidget(timeline_area)
        self.meter = AM.AudioMeter()
        self.meter.setObjectName("audioMeter")
        sp.addWidget(self.meter)
        sp.setStretchFactor(0, 1)
        sp.setStretchFactor(1, 0)
        prefs = load_ui_prefs()
        w = int(min(AM.MAX_W, max(AM.MIN_W, int(prefs.get("meter_w", AM.DEFAULT_W) or AM.DEFAULT_W))))
        sp.setSizes([1600, w])
        self.meter_split = sp
        sp.splitterMoved.connect(lambda *_: self._save_meter())
        if HAS_MEDIA and getattr(self, "player", None) is not None:
            try:
                self.meter.attach(self.player)
            except (ImportError, AttributeError, RuntimeError) as e:
                print(f"[KLACUT] Thanh đo âm lượng không gắn được vào trình phát: {e}")
        self.meter.setVisible(bool(prefs.get("meter_on", True)))
        if hasattr(self, "meter_act"):
            self.meter_act.setChecked(not self.meter.isHidden())
        return sp

    def toggle_meter(self, on: bool | None = None) -> None:
        if not hasattr(self, "meter"):
            return
        on = self.meter.isHidden() if on is None else bool(on)
        self.meter.setVisible(on)
        if hasattr(self, "meter_act"):
            self.meter_act.setChecked(on)
        self._save_meter()

    def _save_meter(self) -> None:
        from .timeline_widget import save_ui_prefs
        if not hasattr(self, "meter"):
            return
        kw = {"meter_on": not self.meter.isHidden()}
        if self.meter.isVisible() and self.meter.width() > 0:
            kw["meter_w"] = int(self.meter.width())
        save_ui_prefs(**kw)

    def _build_track_select_btn(self, bar: QToolBar, modes: QActionGroup) -> None:
        """Nhóm công cụ Track Select kiểu Premiere: 1 nút; NHẤN GIỮ chuột (hoặc bấm mũi tên nhỏ) mở menu chọn
        Forward (A) / Backward (Shift+A). Phím A / Shift+A chọn nhanh."""
        from .timeline_widget import TRACK_SELECT_LABELS
        btn = QToolButton()
        btn.setObjectName("trackSelectBtn")
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        menu = QMenu(btn)
        acts = {}
        for key, sc in (("track_fwd", "A"), ("track_bwd", "Shift+A")):
            title, tip = TRACK_SELECT_LABELS[key]
            a = QAction(icon(key), title, self)
            a.setCheckable(True)
            a.setToolTip(f"{title}: {tip} — nhấn giữ nút để đổi công cụ")
            a.setShortcut(QKeySequence(sc))
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            modes.addAction(a)
            menu.addAction(a)

            def pick(checked=False, k=key, act=a):
                btn.setDefaultAction(act)
                btn.setMenu(menu)
                self.timeline.set_tool(k)
            a.triggered.connect(pick)
            acts[key] = a
            self.tool_actions[key] = a
        btn.setDefaultAction(acts["track_fwd"])
        btn.setMenu(menu)
        self.addAction(acts["track_fwd"])                    # phím tắt hoạt động cả khi nút đang hiện công cụ kia
        self.addAction(acts["track_bwd"])
        self.track_select_btn = btn
        bar.addWidget(btn)

    def _build_timeline_bar(self) -> QToolBar:
        """Thanh công cụ timeline kiểu Premiere: công cụ chọn/dao/bàn tay/kính lúp, tách, xóa, hoàn tác, zoom."""
        bar = QToolBar("Công cụ timeline")
        bar.setObjectName("tlBar")
        bar.setIconSize(QSize(16, 16))
        bar.setFixedHeight(32)                                             # 24/11: thanh công cụ 30–34 px kiểu Premiere
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)      # 24/11: chỉ icon, tên ở tooltip
        modes = QActionGroup(self)
        modes.setExclusive(True)
        self.tool_actions = {}
        for key, text, label in [('pointer', 'Chọn', 'Chọn / kéo clip'), ('cut', 'Dao cắt', 'Dao cắt: bấm vào clip'),
                                 ('hand', 'Bàn tay', 'Bàn tay: kéo vùng timeline'), ('zoom_in', 'Kính lúp', 'Kính lúp: bấm để phóng to')]:
            action = QAction(icon(key), text, self)
            action.setToolTip(label if label.startswith(text) else f"{text}: {label}")
            action.setCheckable(True)
            action.setChecked(key == 'pointer')
            modes.addAction(action)
            action.triggered.connect(lambda checked=False, mode=key: self.timeline.set_tool(mode))
            bar.addAction(action)
            self.tool_actions[key] = action
            if key == 'pointer':
                self._build_track_select_btn(bar, modes)
        bar.addSeparator()

        def act(ic, text, tip, fn):
            a = QAction(icon(ic), text, self)
            a.setToolTip(tip)
            a.triggered.connect(lambda checked=False: fn())
            bar.addAction(a)
            return a
        act("split", "Tách (S)", "Cắt clip tại playhead (S)", lambda: self.timeline.split_selected())
        act("trash", "Xóa (Del)", "Xóa clip đang chọn (Del)", self.delete_selected)
        act("ripple", "Xóa kéo liền", "Xóa kéo liền clip đang chọn",
            lambda: self.run_cmd('clip_delete', {'clip': self.timeline.selected, 'ripple': True}) if self.timeline.selected else None)
        act("fit", "Đóng khoảng trống", "Đóng khoảng trống đang chọn (bấm vào khoảng trống rồi Shift+Del). Chưa chọn "
            "khoảng trống: đóng TẤT CẢ khoảng trống trên track của clip đang chọn (hoặc V1). Chỉ track đó dịch, "
            "giọng đọc / phụ đề / track khác giữ nguyên. Ctrl+Z để hoàn tác",
            lambda: self.timeline.close_gap() or self.timeline.close_all_gaps())
        bar.addSeparator()
        act("undo", "Hoàn tác", "Hoàn tác (Ctrl+Z)", self.undo)
        act("redo", "Làm lại", "Làm lại (Ctrl+Y)", self.redo)
        self.meter_act = act("wave", "Thanh đo âm lượng", "Ẩn / hiện thanh đo âm lượng L/R (dBFS) bên phải timeline",
                             lambda: self.toggle_meter())
        self.meter_act.setCheckable(True)
        self.meter_act.setChecked(True)
        bar.addSeparator()
        addt = QToolButton()
        addt.setObjectName("addTrackBtn")
        addt.setText("+ Track")
        addt.setIcon(icon("plus"))
        addt.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        addt.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        addt.setToolTip("+ Track: thêm track video (V2, V3… — lớp trên đè lớp dưới) hoặc track âm thanh (A1, A2…)")
        am = QMenu(self)
        am.addAction(icon("film"), "Thêm track video").triggered.connect(
            lambda checked=False: self.run_cmd("track_add", {"kind": "video"}))
        am.addAction(icon("music"), "Thêm track âm thanh").triggered.connect(
            lambda checked=False: self.run_cmd("track_add", {"kind": "audio"}))
        addt.setMenu(am)
        bar.addWidget(addt)
        # chế độ thả media lên timeline: Ghi đè / Chèn (giữ Ctrl khi thả = dùng chế độ còn lại)
        self.drop_mode_btns = {}
        dgrp = QActionGroup(self)
        dgrp.setExclusive(True)
        for key, text, tip in (("overwrite", "Ghi đè", "Thả media: GHI ĐÈ phần bị chồng trên track đích, track khác "
                                                     "giữ nguyên (giữ Ctrl khi thả = Chèn)"),
                               ("insert", "Chèn", "Thả media: CHÈN tại điểm thả, clip vắt qua bị chia đôi, clip phía sau "
                                                  "(mọi track không khóa) dời sang phải (giữ Ctrl khi thả = Ghi đè)")):
            a = QAction(icon(key), text, self)
            a.setCheckable(True)
            a.setToolTip(f"{text}: {tip}")
            a.setChecked(key == self.timeline.drop_mode)
            a.triggered.connect(lambda checked=False, k=key: setattr(self.timeline, "drop_mode", k))
            dgrp.addAction(a)
            bar.addAction(a)
            self.drop_mode_btns[key] = a
        more = QToolButton()
        more.setText("Công cụ timeline")
        more.setIcon(icon("tools"))
        more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more.setToolTip("Công cụ timeline: Rolling, Slip, tốc độ, fade, khung nhấn, chữ, track…")
        mm = QMenu(self)
        for key, label, fn in [('roll', 'Rolling edit: dịch chỗ nối', lambda: self.editor_trim('clip_roll')),
                               ('slip', 'Slip: trượt nội dung nguồn', lambda: self.editor_trim('clip_slip')),
                               ('stretch', 'Đổi tốc độ clip', self.editor_speed),
                               ('pen', 'Bút: fade âm thanh clip', self.editor_fade),
                               ('rectangle', 'Thêm khung nhấn', lambda: self.on_library('mg', 'highlight_box')),
                               ('text', 'Thêm chữ', self.add_text),
                               (None, None, None),
                               ('fit', 'Dọn khoảng trống trên V1', lambda: self.run_cmd("track_close_gaps", {"track": "V1"})),
                               ('plus', 'Thêm track video phụ (B-roll)', lambda: self.run_cmd("track_add", {"kind": "video"}))]:
            if key is None:
                mm.addSeparator()
                continue
            a = mm.addAction(icon(key), label)
            a.triggered.connect(lambda checked=False, callback=fn: callback())
        more.setMenu(mm)
        bar.addWidget(more)
        sp = QWidget()
        sp.setStyleSheet("background: transparent;")
        sp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(sp)
        for ic, tip, fn in (("zoom_out", "Thu nhỏ (Ctrl+lăn chuột)", lambda: self.zoom_timeline(1 / 1.4)),
                            ("zoom_in", "Phóng to (Ctrl+lăn chuột)", lambda: self.zoom_timeline(1.4)),
                            ("fit", "Vừa khung timeline (Z)", self.timeline_fit)):
            a = QAction(icon(ic), "", self)
            a.setToolTip(tip)
            a.triggered.connect(lambda checked=False, f=fn: f())
            bar.addAction(a)
            w = bar.widgetForAction(a)
            if w is not None:
                w.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        return bar

    def _build_status(self):
        """Thanh trạng thái: dự án · trạng thái · tỷ lệ · độ phân giải · FPS · tự động lưu · thời lượng · tiến trình · VI."""
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)

        def pair(title, tip):
            w = QWidget()
            w.setStyleSheet("background: transparent;")
            l = QHBoxLayout(w)
            l.setContentsMargins(0, 0, 0, 0)
            l.setSpacing(0)
            t = QLabel(title)
            val = QLabel("—")
            val.setObjectName("stVal")
            l.addWidget(t)
            l.addWidget(val)
            w.setToolTip(tip)
            return w, val
        w, self.st_proj = pair("● Dự án:", "Dự án đang mở")
        w.findChild(QLabel).setStyleSheet(f"color:{T.C['ok']};")
        sb.addWidget(w)
        self.status_lbl = QLabel("")
        self.status_lbl.setToolTip("Trạng thái / thao tác gần nhất")
        sb.addWidget(self.status_lbl, 1)
        for attr, title, tip in (("st_aspect", "Tỷ lệ:", "Tỷ lệ khung hình của dự án"),
                                 ("st_res", "Độ phân giải:", "Độ phân giải dự án"),
                                 ("st_fps", "FPS:", "Số khung hình / giây của dự án")):
            w, val = pair(title, tip)
            setattr(self, attr, val)
            sb.addPermanentWidget(w)
        w, self.st_auto = pair("Tự động lưu:", "project.json được ghi ngay sau mỗi thao tác; Lịch sử giữ các bản để hoàn tác")
        self.st_auto.setObjectName("stOk")
        self.st_auto.setText("sau mỗi thao tác")
        sb.addPermanentWidget(w)
        w, self.st_dur = pair("Tổng thời lượng:", "Tổng thời lượng timeline")
        sb.addPermanentWidget(w)
        self.pbar = QProgressBar()
        self.pbar.setMaximumWidth(220)
        self.pbar.setVisible(False)
        sb.addPermanentWidget(self.pbar)
        self.b_vi = QPushButton("VI")
        self.b_vi.setFixedWidth(46)
        self.b_vi.setToolTip("Bộ gõ Telex có sẵn của KLACUT (bật khi Unikey không gõ được dấu). Bấm để bật/tắt.")
        self.b_vi.clicked.connect(lambda: self.set_telex(not self._telex_on()))
        sb.addPermanentWidget(self.b_vi)

    # ---------------------------------------------------------------- tiện ích của khung giao diện mới (chỉ trình bày)
    def _search_entries(self) -> list:
        """Mọi lệnh có sẵn để ô tìm (Ctrl+F) chạy: menu ☰, công cụ timeline, danh mục, tab."""
        out = []

        def walk(menu, path):
            for a in menu.actions():
                if a.menu() is not None:
                    walk(a.menu(), path + [a.text()])
                elif not a.isSeparator() and a.text() and a.isEnabled():
                    sc = a.shortcut().toString() if not a.shortcut().isEmpty() else ""
                    out.append((a.text().replace("…", "").strip(), " › ".join(path) + (f"   {sc}" if sc else ""), a.trigger))
        walk(self.app_menu, [])
        for a in getattr(self, "category_actions", []):
            out.append((a.text(), "Danh mục", a.trigger))
        for key, a in getattr(self, "tool_actions", {}).items():
            out.append((a.toolTip(), "Công cụ timeline", a.trigger))
        for tw, where in ((self.left_tabs, "Panel trái"), (self.tabs, "Inspector")):
            for i in range(tw.count()):
                out.append((tw.tabText(i).replace("&&", "&"), where, lambda t=tw, k=i: t.setCurrentIndex(k)))
        out.append(("Dựng bản nháp (F5)", "Chương trình", self.build_draft))
        out.append(("Video tham chiếu", "Chương trình", self.open_reference))
        return out

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def open_project_folder(self):
        if not self.sess:
            QMessageBox.information(self, "Thư mục dự án", "Chưa mở dự án.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.sess.dir)))

    def _compact_media_filters(self, width: int):
        """Panel Media hẹp (màn 1366, DPI 150%): cột danh mục chỉ còn icon (tooltip giữ tên) để không cắt chữ."""
        compact = width < 340
        fcol = getattr(self, "_media_fcol", None)
        if fcol is None or getattr(self, "_media_compact", None) == compact:
            return
        self._media_compact = compact
        fcol.setFixedWidth(40 if compact else 118)
        for b in fcol.findChildren(QPushButton):
            b.setText("" if compact else (b.property("full") or ""))
            if compact and not b.toolTip():
                b.setToolTip(b.property("full") or "")

    def set_media_filter(self, kind: str):
        self.media_filter = kind
        for k, b in self._filter_btns:
            b.setChecked(k == kind)
        self._apply_media_filter()

    def _apply_media_filter(self):
        for i in range(self.media_list.count()):
            it = self.media_list.item(i)
            k = it.data(Qt.ItemDataRole.UserRole + 1)
            it.setHidden(bool(self.media_filter) and k != self.media_filter)

    def _setup_detach(self, monitor_panel, tl_panel) -> None:
        """Panel tách được ra cửa sổ riêng (màn hình thứ 2) — kéo thanh tiêu đề / tab ra ngoài, kéo về để gắn lại."""
        self.detacher = None
        try:
            from .detach import DetachManager, grip
            from ..util import home_dir
            store = None if QApplication.platformName() == "offscreen" else home_dir() / "layout.json"
            dm = DetachManager(self, store)
            gl, gr = grip("Media / Thư viện"), grip("Thuộc tính / Phụ đề")
            self.left_tabs.setCornerWidget(gl, Qt.Corner.TopRightCorner)
            self.tabs.setCornerWidget(gr, Qt.Corner.TopRightCorner)
            gm = grip("Chương trình")
            head = monitor_panel.findChild(QFrame, "panelHeader")
            if head is not None and head.layout() is not None:
                head.layout().insertWidget(0, gm)
            tbar = tl_panel.findChild(QToolBar, "tlBar")
            gt = grip("Timeline")
            if tbar is not None:
                tbar.insertWidget(tbar.actions()[0] if tbar.actions() else None, gt)
            dm.add("left", "Media / Thư viện", self.left_card, self.top_split, [gl, self.left_tabs.tabBar()])
            if self.mon_split is not None:          # Nguồn và Chương trình tách RIÊNG (vd. Chương trình ra màn hình 2)
                dm.add("monitor", "Chương trình", self.prog_box, self.mon_split, [gm, head])
                gs = grip("Nguồn")
                sh = self.src_box.findChild(QFrame, "panelHeader")
                if sh is not None and sh.layout() is not None:
                    sh.layout().insertWidget(0, gs)
                dm.add("source", "Nguồn", self.src_box, self.mon_split, [gs, sh])
            else:
                dm.add("monitor", "Chương trình", self.mon_card, self.top_split, [gm, head])
            dm.changed.connect(self._on_detach_changed)
            dm.add("right", "Thuộc tính / Phụ đề", self.right_card, self.top_split, [gr, self.tabs.tabBar()])
            dm.add("timeline", "Timeline", self.tl_card, self.main_split, [gt, tbar])
            self.detacher = dm
        except Exception as e:                     # tính năng mới lỗi -> giao diện cũ vẫn chạy
            print(f"[KLACUT] Không bật được tách panel: {e}", file=sys.stderr)

    def _floating(self, w) -> bool:
        dm = getattr(self, "detacher", None)
        return bool(dm and dm.is_floating(w))

    def toggle_big_monitor(self):
        big = self.b_bigmon.isChecked()
        if big and getattr(self, "_src_big", False):
            self._src_big = False                  # chỉ phóng to 1 khung tại một thời điểm
            a = getattr(self, "act_src_big", None)
            if a is not None:
                a.setChecked(False)
        self._set_side_panels(not big)
        self._big_mode = big                       # phóng to Chương trình: tạm ẩn Nguồn đang gắn
        if getattr(self, "mon_split", None) is not None:
            self._apply_mon_layout()

    def _set_side_panels(self, show: bool):
        hid = getattr(self, "_ui_hidden", set())
        for n in ("left_card", "right_card", "tl_card"):
            w = getattr(self, n)
            if not self._floating(w):              # panel đang ở cửa sổ riêng: không ẩn
                w.setVisible(show and n not in hid)

    def toggle_big_source(self, on: bool | None = None):
        """Phóng to RIÊNG khung Nguồn (ẩn Media / Thuộc tính / timeline / Chương trình); bấm lại để trả về."""
        if self.src_box is None:
            return
        on = (not self._src_big) if on is None else bool(on)
        if on:
            self.show_source()
            if self.b_bigmon.isChecked():
                self.b_bigmon.setChecked(False)
                self._big_mode = False
        self._src_big = on
        self._set_side_panels(not on)
        a = getattr(self, "act_src_big", None)
        if a is not None and a.isChecked() != on:
            a.setChecked(on)
        self._apply_mon_layout()

    def show_right_tab(self, which: str):
        sub = None
        if which in ("remake", "aimc"):
            sub = getattr(self, "remake_panel", None) if which == "remake" else getattr(self, "aimc_panel", None)
            w = getattr(self, "remake_tab", None) if sub is not None else None
        else:
            w = {"hunter": getattr(self, "hunter_panel", None), "product": getattr(self, "product_tab", None)}.get(which)
        if w is not None and self.tabs.indexOf(w) >= 0:
            self.right_card.setVisible(True)
            self.b_bigmon.setChecked(False)
            self.toggle_big_monitor()
            if getattr(self, "detacher", None) is not None:
                self.detacher.raise_if_floating(self.right_card)
            self.tabs.setCurrentWidget(w)
            if sub is not None:
                w.setCurrentWidget(sub)
            return
        msg = {"remake": "AI Remake đang tắt — bật ở ☰ › Công cụ › Bật AI Remake (thử nghiệm).",
               "aimc": "AI MC nằm trong tab AI Remake — bật ở ☰ › Công cụ › Bật AI Remake (thử nghiệm).",
               "hunter": "Tìm tư liệu AI chưa mở được (xem cửa sổ dòng lệnh để biết lỗi).",
               "product": "Tab Sản phẩm thuộc Tìm tư liệu AI — hiện chưa mở được."}[which]
        QMessageBox.information(self, "KLACUT", msg)

    def _mount_product_tab(self):
        """Tab 'Sản phẩm': chuyển nguyên khối A · Sản phẩm của Tìm tư liệu AI sang tab riêng (cùng ô nhập, cùng nút, cùng dữ liệu)."""
        hp = getattr(self, "hunter_panel", None)
        if hp is None or self.product_tab is not None:
            return
        try:
            from PySide6.QtWidgets import QGroupBox
            ga = next((g for g in hp.findChildren(QGroupBox) if g.title().startswith("A ")), None)
            if ga is None:
                return
            page = QWidget()
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 0, 0, 0)
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            body = QWidget()
            bv = QVBoxLayout(body)
            bv.setContentsMargins(10, 8, 10, 10)
            bv.addWidget(ga)
            nxt = QPushButton("  Sang bước tìm tư liệu →")
            nxt.setIcon(icon("search"))
            nxt.setToolTip("Mở tab Tìm tư liệu AI (nguồn, bộ lọc, kết quả) cho sản phẩm này")
            nxt.clicked.connect(lambda: self.show_right_tab("hunter"))
            bv.addWidget(nxt)
            bv.addStretch(1)
            sa.setWidget(body)
            pv.addWidget(sa)
            self.product_tab = page
            self.tabs.addTab(page, icon("package"), "Sản phẩm")
            back = QPushButton("  Thông tin sản phẩm (ảnh, mã, từ khóa) ở tab Sản phẩm")
            back.setIcon(icon("package"))
            back.setStyleSheet("text-align: left; padding-left: 10px;")
            hp.imgs.setObjectName("dropList")          # chỉ đổi kiểu hiển thị (viền nét đứt) cho ô kéo thả ảnh
            back.clicked.connect(lambda: self.show_right_tab("product"))
            lay = hp.findChild(QScrollArea, "", Qt.FindChildOption.FindDirectChildrenOnly).widget().layout()
            lay.insertWidget(0, back)
        except Exception as e:                     # khối A vẫn nằm ở tab Tìm tư liệu AI như cũ
            self.product_tab = None
            print(f"[KLACUT] Không tách được tab Sản phẩm: {e}", file=sys.stderr)

    @staticmethod
    def _add_system_fonts(combo: QComboBox) -> None:
        """Thêm mọi font đã cài trên máy (theo danh sách font của Qt = đúng font Windows đang có) vào ô chọn."""
        from PySide6.QtGui import QFontDatabase
        have = {combo.itemText(i).casefold() for i in range(combo.count())}
        fams = [f for f in QFontDatabase.families() if not f.startswith("@") and not QFontDatabase.isPrivateFamily(f)
                and f.casefold() not in have]
        if not fams:
            return
        combo.insertSeparator(combo.count())
        for f in sorted(fams, key=str.casefold):
            combo.addItem(f, f)
            combo.setItemData(combo.count() - 1, f, Qt.ItemDataRole.ToolTipRole)

    def _section(self, form: QFormLayout, title: str) -> None:
        lab = QLabel(title.upper())
        lab.setObjectName("section")
        form.addRow(lab)

    # ---------------------------------------------------------------- hộp chữ (đồng bộ 2 chiều với khung Chương trình)
    def _build_textbox_fields(self, form: QFormLayout) -> None:
        """Vị trí / kích thước / xoay / kiểu của chữ thường. Sửa ô nào là áp dụng ngay (gộp 0,35 s = 1 bước Hoàn tác);
        kéo chữ trên khung Chương trình thì các ô này chạy theo."""
        self._tb_box = QWidget()
        fl = QFormLayout(self._tb_box)
        self._tb_form = fl
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setVerticalSpacing(6)
        self._section(fl, "Hộp chữ — sửa là áp dụng ngay")
        F: dict = {}

        def spin(lo, hi, dec=0, suf=""):
            w = QDoubleSpinBox()
            w.setRange(lo, hi)
            w.setDecimals(dec)
            if suf:
                w.setSuffix(suf)
            w.setKeyboardTracking(False)
            return w

        def color_btn():
            b = QPushButton()
            b.setFixedHeight(24)
            b.setProperty("hex", "#FFFFFF")
            return b
        F["x"], F["y"] = spin(-5000, 20000, 0, " px"), spin(-5000, 20000, 0, " px")
        F["w"], F["h"] = spin(0, 20000, 0, " px"), spin(0, 20000, 0, " px")
        F["w"].setSpecialValueText("tự co")
        F["h"].setSpecialValueText("tự co")
        F["scale"] = spin(5, 1000, 0, " %")
        F["rot"] = spin(-180, 180, 1, " °")
        from .font_picker import FontPicker
        F["font"] = FontPicker()
        F["color"], F["outline_color"], F["shadow_color"], F["bg_color"] = (color_btn() for _ in range(4))
        F["opacity"], F["bg_opacity"] = spin(0, 100, 0, " %"), spin(0, 100, 0, " %")
        F["align"] = QComboBox()
        for k, lab in (("left", "Trái"), ("center", "Giữa"), ("right", "Phải")):
            F["align"].addItem(lab, k)
        F["bold"], F["italic"], F["bg"] = QCheckBox("Đậm"), QCheckBox("Nghiêng"), QCheckBox("Nền chữ")
        F["outline"], F["shadow"] = spin(0, 60, 0), spin(0, 60, 0)
        rows = [("Vị trí X", "x"), ("Vị trí Y", "y"), ("Rộng", "w"), ("Cao", "h"), ("Tỷ lệ", "scale"), ("Góc xoay", "rot"),
                ("Font", "font"), ("Màu chữ", "color"), ("Độ đục", "opacity"), ("Căn lề", "align")]
        for lab, k in rows:
            fl.addRow(lab, F[k])
        bi = QWidget(); bl = QHBoxLayout(bi); bl.setContentsMargins(0, 0, 0, 0)
        self._tb_bi = bi
        bl.addWidget(F["bold"]); bl.addWidget(F["italic"]); bl.addStretch(1)
        fl.addRow("", bi)
        for lab, k in (("Viền", "outline"), ("Màu viền", "outline_color"), ("Bóng đổ", "shadow"),
                       ("Màu bóng", "shadow_color")):
            fl.addRow(lab, F[k])
        fl.addRow("", F["bg"])
        fl.addRow("Màu nền", F["bg_color"])
        fl.addRow("Độ đục nền", F["bg_opacity"])
        ob = QWidget(); ol = QHBoxLayout(ob); ol.setContentsMargins(0, 0, 0, 0)
        for lab, to in (("Lên trên cùng", "front"), ("Xuống dưới cùng", "back")):
            b = QPushButton(lab)
            b.clicked.connect(lambda _=False, to=to: self.selected and self.run_cmd("text_order",
                                                                                    {"clip": self.selected, "to": to}))
            ol.addWidget(b)
        fl.addRow("Thứ tự lớp", ob)
        form.addRow(self._tb_box)
        self.tb_fields = F
        self._tb_pending: dict = {}
        self._tb_timer = QTimer(self)
        self._tb_timer.setSingleShot(True)
        self._tb_timer.setInterval(350)
        self._tb_timer.timeout.connect(self._tb_flush)
        self._tb_loading = False
        for k, w in F.items():
            if isinstance(w, QDoubleSpinBox):
                w.valueChanged.connect(lambda v, k=k: self._tb_queue(k, v))
            elif isinstance(w, QCheckBox):
                w.toggled.connect(lambda v, k=k: self._tb_queue(k, bool(v)))
            elif k == "font":
                w.fontPicked.connect(lambda fam: self._tb_queue("font", fam))      # chỉ khi đã CHỌN xong 1 font
            elif k == "align":
                w.currentIndexChanged.connect(lambda _i, w=w: self._tb_queue("align", w.currentData()))
            else:
                w.clicked.connect(lambda _=False, k=k, w=w: self._tb_pick(k, w))
        self.t_size.valueChanged.connect(lambda v: self._tb_queue("size", int(v)))

    def _tb_pick(self, k, w):
        c = QColorDialog.getColor(QColor(w.property("hex") or "#FFFFFF"), self, "Chọn màu")
        if c.isValid():
            self._tb_set_color(w, c.name())
            self._tb_queue(k, c.name().upper())

    @staticmethod
    def _tb_set_color(w, hx):
        w.setProperty("hex", hx)
        w.setStyleSheet(f"QPushButton {{ background: {hx}; border: 1px solid #555; border-radius: 4px; }}")
        w.setToolTip(hx)

    def _tb_clip(self):
        if not self.selected or not self.proj:
            return None
        try:
            _t, c = P.find_clip(self.proj, self.selected)
        except KeyError:
            return None
        return c if c.get("kind") in ("text", "mg") else None

    MG_FIELDS = ("x", "y", "scale", "rot")

    def _tb_rows_for(self, kind: str) -> None:
        """Mẫu đồ họa: chỉ Vị trí / Tỷ lệ / Góc xoay / Thứ tự lớp (kiểu dáng của mẫu giữ nguyên)."""
        fl = getattr(self, "_tb_form", None)
        if fl is None:
            return
        for k, w in self.tb_fields.items():
            if k in ("bold", "italic"):                   # nằm chung 1 hàng (_tb_bi), xử lý bên dưới
                continue
            show = kind == "text" or k in self.MG_FIELDS
            if hasattr(fl, "setRowVisible"):
                fl.setRowVisible(w, show)
            else:
                w.setVisible(show)
                lab = fl.labelForField(w)
                if lab is not None:
                    lab.setVisible(show)
        if hasattr(self, "_tb_bi"):
            if hasattr(fl, "setRowVisible"):
                fl.setRowVisible(self._tb_bi, kind == "text")
            else:
                self._tb_bi.setVisible(kind == "text")

    def _tb_queue(self, k, v):
        if self._tb_loading or self._tb_clip() is None:
            return
        if self._tb_clip().get("kind") == "mg" and k not in self.MG_FIELDS:
            return
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        if k in ("x", "w"):
            v = float(v) / W
        elif k in ("y", "h"):
            v = float(v) / H
        self._tb_pending[k] = v
        self._tb_timer.start()

    def _tb_flush(self):
        c = self._tb_clip()
        args, self._tb_pending = self._tb_pending, {}
        if c is None or not args:
            return
        if c.get("kind") == "mg":
            self._tb_flush_mg(c, args)
            return
        if ("x" in args) != ("y" in args) and (c.get("style") or {}).get("x") is None:
            # chữ kiểu cũ (top / bottom) mới chỉnh 1 trục: lấy trục còn lại từ hình học hiện tại
            from .text_overlay import measure
            W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
            b = measure(c, W, H)["box"]
            args.setdefault("x", b.cx / W)
            args.setdefault("y", b.cy / H)
        self.run_cmd("text_set", {"clip": c["id"], **args})

    def _tb_show(self, st: dict) -> None:
        """Đổ thông số (style) lên các ô — không phát lệnh."""
        F = getattr(self, "tb_fields", None)
        if not F or not self.proj:
            return
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        self._tb_loading = True
        try:
            for k, v in st.items():
                if k not in F and k != "size":
                    continue
                if k == "size":
                    self.t_size.setValue(int(v))
                elif k in ("x", "w"):
                    F[k].setValue(float(v or 0) * W)
                elif k in ("y", "h"):
                    F[k].setValue(float(v or 0) * H)
                elif isinstance(F[k], QDoubleSpinBox):
                    F[k].setValue(float(v or 0))
                elif isinstance(F[k], QCheckBox):
                    F[k].setChecked(bool(v))
                elif k == "font":
                    F[k].set_current_family(v or "Arial")       # đang gõ / đang xổ danh sách thì không ghi đè
                elif k == "align":
                    F[k].setCurrentIndex(max(0, F[k].findData(v or "center")))
                else:
                    self._tb_set_color(F[k], str(v or "#FFFFFF"))
        finally:
            self._tb_loading = False

    def _tb_flush_mg(self, c: dict, args: dict) -> None:
        """Ô Vị trí / Tỷ lệ / Góc xoay của mẫu -> phép biến đổi cả khối (tâm khối đặt đúng X, Y đã nhập)."""
        from .. import mg_transform as MT
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        tf = MT.tf_of(c.get("mg"))
        k = float(args.get("scale", tf["k"] * 100)) / 100.0
        rot = float(args.get("rot", tf["rot"]))
        m = self.text_ov._measure_mg(c) if getattr(self, "text_ov", None) is not None else None
        if m is None:                                         # chưa có ảnh mẫu: chỉ đổi tỷ lệ / góc
            self.run_cmd("mg_set", {"clip": c["id"], "tf_k": k, "tf_rot": rot})
            return
        bc = m["base"][0]
        cx = float(args.get("x", m["box"].cx / W)) * W
        cy = float(args.get("y", m["box"].cy / H)) * H
        t = MT.solve_offset(W, H, bc, (cx, cy), k, rot)
        self.run_cmd("mg_set", {"clip": c["id"], "tf_x": t["x"], "tf_y": t["y"], "tf_k": t["k"], "tf_rot": t["rot"]})

    def _tb_load(self, c: dict) -> None:
        if c.get("kind") == "mg":
            from .. import mg_transform as MT
            W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
            tf = MT.tf_of(c.get("mg"))
            st = {"scale": tf["k"] * 100, "rot": tf["rot"]}
            m = self.text_ov._measure_mg(c) if getattr(self, "text_ov", None) is not None else None
            if m:
                st.update(x=m["box"].cx / W, y=m["box"].cy / H)
            self._tb_show(st)
            return
        from .. import textbox as TB
        from .text_overlay import measure
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        s = TB.full(c.get("style"))
        b = measure(c, W, H)["box"]
        st = {k: s[k] for k in ("scale", "rot", "font", "color", "opacity", "align", "bold", "italic", "outline",
                                "outline_color", "shadow", "shadow_color", "bg", "bg_color", "bg_opacity", "size")}
        st.update(x=b.cx / W, y=b.cy / H, w=(s["w"] or 0), h=(s["h"] or 0))
        self._tb_show(st)

    def _build_inspector(self) -> QWidget:
        self.insp = QStackedWidget()
        empty = QLabel("Chọn một clip trên timeline\nđể chỉnh thuộc tính")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setObjectName("hint")
        self.insp.addWidget(empty)
        # clip
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(12, 8, 12, 12)
        f.setVerticalSpacing(7)
        self.i_name = QLabel("")
        self.i_name.setStyleSheet("font-weight:600; font-size:10.5pt;")
        self.i_name.setWordWrap(True)
        f.addRow(self.i_name)
        self.i_speed = QDoubleSpinBox(); self.i_speed.setRange(0.1, 8); self.i_speed.setSingleStep(0.1); self.i_speed.setDecimals(2)
        self.i_speed.setSuffix(" ×")
        self.i_vol = QDoubleSpinBox(); self.i_vol.setRange(0, 4); self.i_vol.setSingleStep(0.1)
        self.i_fit = QComboBox(); self.i_fit.addItems(["cover", "contain", "blur"])
        self.i_fx = QSlider(Qt.Orientation.Horizontal); self.i_fx.setRange(0, 100)
        self.i_fy = QSlider(Qt.Orientation.Horizontal); self.i_fy.setRange(0, 100)
        self.i_zoom = QDoubleSpinBox(); self.i_zoom.setRange(1, 4); self.i_zoom.setSingleStep(0.1)
        self.i_fi = QDoubleSpinBox(); self.i_fi.setRange(0, 10); self.i_fi.setSingleStep(0.25); self.i_fi.setSuffix(" s")
        self.i_fo = QDoubleSpinBox(); self.i_fo.setRange(0, 10); self.i_fo.setSingleStep(0.25); self.i_fo.setSuffix(" s")
        self.i_mute = QCheckBox("Tắt tiếng clip")
        self.i_role = QComboBox(); self.i_role.addItems(["main", "voice", "music", "sfx"])
        self.i_kb = QComboBox(); self.i_kb.addItems(["none", "in", "out", "panL", "panR", "up", "down"])
        self.i_kbs = QDoubleSpinBox(); self.i_kbs.setRange(0.03, 0.4); self.i_kbs.setSingleStep(0.01); self.i_kbs.setValue(0.15)
        self._section(f, "Khung hình")
        f.addRow("Lấp khung", self.i_fit)
        f.addRow("Lệch ngang", self.i_fx)
        f.addRow("Lệch dọc", self.i_fy)
        f.addRow("Phóng to", self.i_zoom)
        self._section(f, "Chuyển động máy quay")
        f.addRow("Kiểu", self.i_kb)
        f.addRow("Độ mạnh", self.i_kbs)
        self._section(f, "Tốc độ & âm thanh")
        f.addRow("Tốc độ", self.i_speed)
        f.addRow("Âm lượng", self.i_vol)
        f.addRow("Fade vào", self.i_fi)
        f.addRow("Fade ra", self.i_fo)
        f.addRow("Vai trò", self.i_role)
        f.addRow("", self.i_mute)
        self._section(f, "Người & nền (AI)")
        rowp = QWidget()
        rl = QHBoxLayout(rowp)
        rl.setContentsMargins(0, 0, 0, 0)
        b_bg = QPushButton("Thay nền…"); b_bg.clicked.connect(self.background_dialog)
        b_ol = QPushButton("Viền sáng…"); b_ol.clicked.connect(self.outline_dialog)
        rl.addWidget(b_bg); rl.addWidget(b_ol)
        f.addRow(rowp)
        b = QPushButton("Áp dụng")
        b.setObjectName("primary")
        b.clicked.connect(self.apply_inspector)
        f.addRow(b)
        sa = QScrollArea(); sa.setWidget(w); sa.setWidgetResizable(True)
        self.insp.addWidget(sa)
        # chữ / đồ họa
        w2 = QWidget()
        f2 = QFormLayout(w2)
        f2.setContentsMargins(12, 8, 12, 12)
        f2.setVerticalSpacing(7)
        self.t_text = QLineEdit()
        self.t_start = QDoubleSpinBox(); self.t_start.setRange(0, 3600); self.t_start.setDecimals(2); self.t_start.setSuffix(" s")
        self.t_dur = QDoubleSpinBox(); self.t_dur.setRange(0.1, 600); self.t_dur.setDecimals(2); self.t_dur.setSuffix(" s")
        self.t_size = QSpinBox(); self.t_size.setRange(20, 300)
        self.t_pos = QComboBox(); self.t_pos.addItems(["top", "center", "bottom"])
        self.t_anim = QComboBox(); self.t_anim.addItems(["none", "fade", "pop"])
        self._section(f2, "Chữ / đồ họa")
        f2.addRow("Nội dung", self.t_text)
        f2.addRow("Bắt đầu", self.t_start)
        f2.addRow("Thời lượng", self.t_dur)
        f2.addRow("Cỡ chữ", self.t_size)
        f2.addRow("Vị trí", self.t_pos)
        f2.addRow("Hiệu ứng", self.t_anim)
        rowb = QWidget()
        rb = QHBoxLayout(rowb)
        rb.setContentsMargins(0, 0, 0, 0)
        b_back = QPushButton("Đưa ra sau người"); b_back.clicked.connect(lambda: self._behind_selected(True))
        b_front = QPushButton("Ra trước"); b_front.clicked.connect(lambda: self._behind_selected(False))
        rb.addWidget(b_back); rb.addWidget(b_front)
        f2.addRow(rowb)
        b2 = QPushButton("Áp dụng")
        b2.setObjectName("primary")
        b2.clicked.connect(self.apply_text)
        f2.addRow(b2)
        self._build_textbox_fields(f2)
        sa2 = QScrollArea(); sa2.setWidget(w2); sa2.setWidgetResizable(True)
        self.insp.addWidget(sa2)
        self.t3d_props = None
        self._t3d_page = -1
        try:                                       # bảng thuộc tính chữ 3D Premium
            from .text3d_props import Text3DProps
            self.t3d_props = Text3DProps()
            self._t3d_page = self.insp.addWidget(self.t3d_props)
            self.t3d_props.changed.connect(
                lambda a: self.run_cmd("text3d_set", {"clip": self.selected, **a, "at": self._t3d_at()})
                if self.selected else None)
            self.t3d_props.kfAction.connect(
                lambda a: self.run_cmd("text3d_kf", {"clip": self.selected, **a}) if self.selected else None)
            self.t3d_props.seekTo.connect(lambda t: self.timeline.set_playhead(round(t, 3), emit=True))
            self.t3d_props.presetChosen.connect(
                lambda pid: self.run_cmd("text3d_preset", {"clip": self.selected, "preset": pid}) if self.selected else None)
            self.t3d_props.savePreset.connect(self._t3d_save_preset)
        except Exception as e:  # noqa: BLE001
            print(f"[KLACUT] Bảng thuộc tính chữ 3D lỗi: {e}", file=sys.stderr)
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.insp, 1)
        b3 = QPushButton("  Thêm chữ tại playhead")
        b3.setIcon(icon("text"))
        b3.clicked.connect(self.add_text)
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(12, 0, 12, 10)
        wl.addWidget(b3)
        v.addWidget(wrap)
        return box

    def _build_captions(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(10, 8, 10, 10)
        r = QHBoxLayout()
        bgen = QPushButton("Tạo từ giọng nói")
        bgen.setObjectName("primary")
        bgen.clicked.connect(self.captions_generate)
        r.addWidget(bgen)
        for lab, fn in [("Căn theo kịch bản…", self.align_script_dialog), ("Kiểu có hiệu ứng…", self.caption_preset_dialog)]:
            b = QPushButton(lab)
            b.clicked.connect(fn)
            r.addWidget(b)
        v.addLayout(r)
        r1 = QHBoxLayout()
        for lab, fn in [("Nhập SRT…", self.captions_import), ("Xuất SRT…", self.captions_export),
                        ("Xóa phụ đề", lambda: self.run_cmd("captions_clear", {}))]:
            b = QPushButton(lab)
            b.clicked.connect(fn)
            r1.addWidget(b)
        v.addLayout(r1)
        lab = QLabel("NỘI DUNG (SRT) — sửa chính tả rồi bấm Áp dụng")
        lab.setObjectName("section")
        v.addWidget(lab)
        self.cap_edit = QPlainTextEdit()
        self.cap_edit.setStyleSheet(f"font-family:{T.FONT_MONO}; font-size:9pt;")
        from .resize_grip import HeightGrip
        v.addWidget(self.cap_edit)
        self.cap_grip = HeightGrip(self.cap_edit, default=210)          # kéo thanh dưới ô để đổi chiều cao
        v.addWidget(self.cap_grip)
        hint = QLabel("Chữ 2 tầng: sửa tay bằng  /  để ngắt thẻ và *chữ to* để chọn chữ chính, "
                      "vd.  chúng ta *lo lắng nhất* / chính là *bụi bẩn*  ·  thẻ chỉ chữ nhỏ: thêm  **")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        rb = QGridLayout()                       # 2 hàng x 2 nút: không bị cắt chữ khi cột phải hẹp (màn dọc)
        rb.setColumnStretch(0, 1)
        rb.setColumnStretch(1, 1)
        b = QPushButton("Áp dụng văn bản phụ đề")
        b.clicked.connect(self.captions_apply_text)
        rb.addWidget(b, 0, 0)
        bai = QPushButton("AI chia thẻ lại")
        bai.setToolTip("AI hiểu nghĩa câu: ngắt thẻ đúng chỗ, chọn đúng cụm trọng tâm làm chữ to (không sửa chữ). "
                       "Dùng API key đã cài; tốn rất ít.")
        bai.clicked.connect(self.captions_ai_cards)
        rb.addWidget(bai, 1, 0)
        bkw = QPushButton("Phân tầng theo từ khóa")
        bkw.setObjectName("btnKeywordTiers")
        bkw.setToolTip("Nhập danh sách từ / cụm từ: chữ trong danh sách thành chữ TO (tầng 2), còn lại chữ nhỏ. "
                       "Chạy trên máy, không dùng AI, không đổi chữ / thời gian / số thẻ.")
        bkw.clicked.connect(self.captions_keyword_tiers)
        rb.addWidget(bkw, 1, 1)
        btab = QPushButton("Sửa 2 dòng (bảng)…")
        btab.setToolTip("Bảng từng thẻ: Dòng trên (chữ nhỏ) | Dòng dưới (chữ TO) — sửa khi AI chia sai dòng")
        btab.clicked.connect(self.captions_edit_rows)
        rb.addWidget(btab, 0, 1)
        v.addLayout(rb)
        f = QFormLayout()
        from ..caption_cards import ANIMS
        from ..fonts import available as fonts_available
        from ..subtitles import CAPTION_PRESETS, caption_label
        self._section(f, "Mẫu phụ đề")
        self.c_preset = QComboBox()
        for k in CAPTION_PRESETS:
            self.c_preset.addItem(caption_label(k), k)
        self.c_preset.setToolTip("Chữ 2 tầng (chữ phụ nhỏ + chữ chính IN HOA phát sáng) và các kiểu cũ")
        bp = QPushButton("Áp mẫu")
        bp.setObjectName("primary")
        bp.clicked.connect(self.captions_apply_preset)
        rp = QHBoxLayout()
        rp.addWidget(self.c_preset, 1)
        rp.addWidget(bp)
        f.addRow(rp)
        self._section(f, "Kiểu nhanh")
        self.c_mode = QComboBox(); self.c_mode.addItems(["word", "plain"])
        self.c_size = QSpinBox(); self.c_size.setRange(20, 200); self.c_size.setValue(66)
        self.c_words = QSpinBox(); self.c_words.setRange(1, 10); self.c_words.setValue(4)
        self.c_margin = QSpinBox(); self.c_margin.setRange(0, 900); self.c_margin.setValue(340)
        self.c_posy = QSpinBox(); self.c_posy.setRange(5, 95); self.c_posy.setValue(70); self.c_posy.setSuffix(" %")
        self.c_posy.setToolTip("Vị trí dọc của phụ đề: 5 % = sát trên, 95 % = sát dưới (tránh nút TikTok: ≤ 80 %)")
        self.c_posx = QSpinBox(); self.c_posx.setRange(10, 90); self.c_posx.setValue(50); self.c_posx.setSuffix(" %")
        self.c_posx.setToolTip("Vị trí ngang (mẫu chữ 2 tầng): 50 % = giữa")
        self.c_anim = QComboBox()
        for k, lab in ANIMS.items():
            self.c_anim.addItem(lab, k)
        self.c_anim.setToolTip("Hiệu ứng chữ chính (mẫu chữ 2 tầng)")
        self.c_font = QComboBox()
        for k, lab, ok in fonts_available():
            self.c_font.addItem(lab + ("" if ok else " (chưa cài – dùng font thay)"), k)
        self._add_system_fonts(self.c_font)
        self.c_font.setToolTip("Font chữ chính — mẫu đề xuất ở trên, bên dưới là mọi font đã cài trên máy")
        self.c_hi = QPushButton("#FFD400")
        self.c_hi.clicked.connect(self.pick_highlight)
        self.c_sub = QPushButton("#FFFFFF")
        self.c_sub.clicked.connect(lambda: self._pick_color_btn(self.c_sub, "Màu chữ phụ"))
        self.c_glow = QPushButton("#3FD0FF")
        self.c_glow.clicked.connect(lambda: self._pick_color_btn(self.c_glow, "Màu phát sáng"))
        for b in (self.c_hi, self.c_sub, self.c_glow):
            self._paint_color_btn(b)
        f.addRow("Kiểu", self.c_mode)
        f.addRow("Cỡ chữ", self.c_size)
        f.addRow("Số từ / cụm", self.c_words)
        f.addRow("Vị trí dọc", self.c_posy)
        f.addRow("Vị trí ngang", self.c_posx)
        f.addRow("Hiệu ứng chữ chính", self.c_anim)
        f.addRow("Font chữ chính", self.c_font)
        f.addRow("Màu chữ chính / từ đang đọc", self.c_hi)
        f.addRow("Màu chữ phụ", self.c_sub)
        f.addRow("Màu phát sáng", self.c_glow)
        bs = QPushButton("Áp dụng kiểu")
        bs.clicked.connect(self.captions_style)
        f.addRow("", bs)
        self._section(f, "Giọng đọc (TTS) tại playhead")
        fw = QWidget()                            # khung kiểu chữ cuộn được — màn thấp không bị ép dẹt các hàng
        fw.setLayout(f)
        fsa = QScrollArea()
        fsa.setWidgetResizable(True)
        fsa.setWidget(fw)
        fsa.setMinimumHeight(200)
        v.addWidget(fsa, 2)
        self.tts_text = QPlainTextEdit()
        self.tts_text.setMaximumHeight(70)
        self.tts_text.setPlaceholderText("Nhập lời đọc…")
        v.addWidget(self.tts_text)
        r2 = QHBoxLayout()
        self.tts_voice = QComboBox(); self.tts_voice.setEditable(True)
        self.tts_voice.addItems(["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"])
        bt = QPushButton("Tạo giọng & thêm")
        bt.clicked.connect(self.add_tts)
        r2.addWidget(self.tts_voice, 1)
        r2.addWidget(bt)
        v.addLayout(r2)
        return w

    def _build_history(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(8, 8, 8, 8)
        self.hist = QListWidget()
        v.addWidget(self.hist, 1)
        r = QHBoxLayout()
        bu, br = QPushButton("Hoàn tác"), QPushButton("Làm lại")
        bu.setIcon(icon("undo")); br.setIcon(icon("redo"))
        bu.clicked.connect(self.undo)
        br.clicked.connect(self.redo)
        r.addWidget(bu)
        r.addWidget(br)
        v.addLayout(r)
        return w

    def _build_agent(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        self.chat = QTextBrowser()
        v.addWidget(self.chat, 1)
        self.chat_in = QLineEdit()
        self.chat_in.setPlaceholderText("Nhờ agent: 'Dựng video review 45 giây từ m1, phụ đề scatter, thêm nhạc…'")
        self.chat_in.returnPressed.connect(self.send_agent)
        v.addWidget(self.chat_in)
        r = QHBoxLayout()
        self.b_send = QPushButton("Gửi")
        self.b_send.setObjectName("primary")
        self.b_send.clicked.connect(self.send_agent)
        self.b_stop = QPushButton("Dừng")
        self.b_stop.clicked.connect(self.stop_agent)
        b_set = QPushButton("API key…")
        b_set.clicked.connect(self.open_settings)
        b_cx = QPushButton("Codex…")
        b_cx.clicked.connect(self.setup_codex)
        for x in (self.b_send, self.b_stop, b_set, b_cx):
            r.addWidget(x)
        v.addLayout(r)
        return w

    # ================================================================ tiện ích giao diện mới
    def jump(self, t: float):
        self.timeline.set_playhead(max(0.0, t), emit=True)

    def zoom_timeline(self, factor: float):
        self.timeline.auto_fit = False
        L.zoom_at(self.timeline.view, factor, (L.HEADER_W + self.timeline.width()) / 2)
        self.timeline.update()

    def delete_selected(self):
        if self.timeline.selected:
            self.timeline.delete_selection()     # 1 clip -> clip_delete như cũ; nhiều clip -> clips_delete (1 lần Undo)

    def _sync_play_icon(self, *_):
        playing = self.player and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.b_play.setIcon(icon("pause" if playing else "play", "#FFFFFF"))

    def refresh_media_icons(self):
        if not self.proj:
            return
        for i in range(self.media_list.count()):
            it = self.media_list.item(i)
            m = self.proj["media"].get(self.media_id(it))
            if m and m["kind"] in ("video", "image"):
                pm = self.media_cache.first_thumb(m)
                if pm is not None:
                    it.setIcon(QIcon(pm.scaled(128, 72, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation)))

    def on_library_dropped(self, d: dict) -> None:
        """Kéo mục thư viện thả vào timeline: bộ lọc / chuyển cảnh -> các clip được thả (1 lần Hoàn tác);
        mục khác -> thêm đúng thời điểm thả."""
        if not self._need():
            return
        cat, key, clips = d.get("cat"), d.get("key"), list(d.get("clips") or [])
        if cat in ("lut", "trans"):
            if not clips:
                return
            if cat == "lut":
                ops = [{"cmd": "clip_color", "args": {"clip": c, "preset": key}} for c in clips]
            else:
                ops = [{"cmd": "transition_add", "args": {"clip": c, "kind": key}} for c in clips]
            if len(ops) == 1:
                self.run_cmd(ops[0]["cmd"], ops[0]["args"])
            else:
                self.run_batch(ops)
            if cat == "lut":
                from .. import luts as LU
                from .library import OLD_FILTERS
                lab = LU.label(key) if key in LU.LUTS else dict((k, l) for k, l, _i in OLD_FILTERS).get(key, key)
                self.status_lbl.setText(f"Bộ lọc \"{lab}\" cho {len(clips)} clip — Ctrl+Z để bỏ")
            else:
                from .. import transitions as TR
                self.status_lbl.setText(f"Chuyển cảnh \"{TR.label(key)}\" cho {len(clips)} clip — Ctrl+Z để bỏ")
            return
        self.on_library(cat, key, at=d.get("time"))

    def on_library(self, cat: str, key: str, at=None):
        if not self._need():
            return
        t = round(float(at), 2) if at is not None else round(self.timeline.playhead, 2)
        if cat in ("text3d", "stk"):                                # chữ 3D / sticker: giữa khung tại đầu phát
            self.text_ov.arm_place(None)
            if at is not None:
                self.timeline.set_playhead(t, emit=True)
            self._ov_create({("__stk" if cat == "stk" else "__t3d"): key, "x": 0.5, "y": 0.5})
            return
        if cat == "mg" and str(key).startswith("text:"):            # chữ thường: đặt giữa khung rồi gõ ngay
            self.text_ov.arm_place(None)
            if at is not None:
                self.timeline.set_playhead(t, emit=True)
            self._ov_create({**self.text_preset(key), "x": 0.5, "y": 0.5})
            return
        if cat == "mg":
            from .library import MG_LABELS
            if getattr(self, "text_ov", None) is not None:
                self.text_ov.arm_place(None)                     # nhấp đúp = thêm tại đầu phát như cũ (bỏ chế độ đặt)
            args = {"template": key, "start": t}
            if key not in ("flash", "progress_bar", "scribble"):
                ask = {"counter": "Số bắt đầu (vd. 1.2M):", "price_tag": "Giá (vd. 299.000đ):",
                       "rating": "Tiêu chí (vd. Chất liệu):",
                       "editorial": "Chữ ( | tách tầng, _chú thích nhỏ_, *cụm nhấn* ) vd. Ngưng thu | _thuế nhà thầu_ | qua thẻ:",
                       "explainer": "Tiêu đề slide (vd. Với doanh nghiệp | _nếu có thể_ | *tự kê khai*):",
                       "bignum": "Số lớn (vd. -7%, 11.76%, 2.5M):", "data_table": "Tiêu đề cột giá trị (vd. Doanh nghiệp):",
                       "icon": "Nhãn trên icon (vd. VAT, có thể trống):"}.get(key, "Nội dung chữ:")
                if key == "icon":
                    from .. import motion_editorial as ME
                    ic, okc = QInputDialog.getItem(self, "Icon", "Kiểu icon:", ME.ICONS, 0, False)
                    if not okc:
                        return
                    args["icon"] = ic
                text, ok = QInputDialog.getText(self, MG_LABELS.get(key, (key,))[0], ask)
                if not ok:
                    return
                if text:
                    args["text"] = text
                more = {"counter": "Đếm đến (vd. 5.7M):", "bullets": "Các ý, cách nhau bởi |  (vd. Mát|Bền|Rẻ):",
                        "lower_third": "Dòng phụ (có thể để trống):", "price_tag": "Giá cũ gạch ngang (có thể trống):",
                        "logo_reveal": "Slogan (có thể trống):", "chapter": "Số chương (vd. 01):",
                        "bignum": "Nhãn nhỏ đè góc (vd. ngân sách, có thể trống):",
                        "data_table": "Các dòng, cách nhau bởi ;  (vd. VAT ADS|+11.76% ; Phí thẻ|+1.5%):"}.get(key)
                if more:
                    t2, ok2 = QInputDialog.getText(self, MG_LABELS.get(key, (key,))[0], more)
                    if ok2 and t2:
                        if key == "data_table":
                            args["items"] = [r.strip() for r in t2.split(";") if r.strip()]
                        else:
                            args["text2"] = t2
            if key == "progress_bar":
                args.update(start=0.0, duration=max(1.0, P.timeline_duration(self.proj)))
            self.run_cmd("mg_add", args)
        elif cat == "textart":
            text, ok = QInputDialog.getText(self, "Chữ 3D", "Nội dung (vd. 200K, -50%, SALE):", text="200K")
            if ok and text:
                self._run_slow("textart_add", {"text": text, "start": t, "style": key}, "Đang vẽ chữ 3D…")
        elif cat == "fx":
            self._run_slow("fx_add", {"kind": key, "start": t, "duration": 1.0 if key == "lightleak" else 4.0},
                           "Đang tạo hiệu ứng…")
        elif cat == "sticker":
            self._run_slow("sticker_add", {"emoji": key, "start": t}, "Đang thêm sticker…")
        elif cat == "captions":
            self._apply_caption_preset(key)
        elif cat == "trans":
            self.apply_transition(key)
        elif cat == "lut":
            self.apply_lut(key)
        elif cat == "sfx":
            self.run_cmd("sfx_add", {"name": key, "at": t})

    def preview_audio(self, path: str):
        if not HAS_MEDIA or not path:
            return
        if self.sfx_player is None:
            self.sfx_player = QMediaPlayer()
            self.sfx_out = follow_default(QAudioOutput())
            self.sfx_player.setAudioOutput(self.sfx_out)
        self.sfx_player.stop()
        self.sfx_player.setSource(QUrl.fromLocalFile(path))
        self.sfx_player.play()

    def add_user_audio(self, kind: str, lid: str):
        if not self._need():
            return
        if self.sfx_player is not None:
            self.sfx_player.stop()
        if kind == "music":
            self.run_cmd("music_add", {"library": lid, "volume": 0.18})
        else:
            self.run_cmd("sfx_add", {"name": lid, "at": round(self.timeline.playhead, 2), "volume": 0.8})

    def _lib_job(self, name: str, args: dict):
        from ..commands import REGISTRY, Ctx

        def work():
            return REGISTRY[name].func(Ctx(self.sess, self.proj or {}, "user"), **args)

        def done(r, e):
            if e:
                QMessageBox.warning(self, "Thư viện SFX", str(e))
            else:
                self.status_lbl.setText(f"Thư viện: {r.get('files', 0)} file ({r.get('sfx', 0)} SFX, {r.get('music', 0)} nhạc)")
            self.library.user_audio.reload_categories()
        self.status_lbl.setText("Đang quét thư viện SFX/nhạc…")
        self.run_async(work, done)

    def add_audio_library(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục SFX / nhạc của bạn")
        if d:
            self._lib_job("audiolib_add", {"path": d})

    def on_library_click(self, cat: str, key: str):
        if cat == "text3d":                                         # chọn mẫu chữ 3D -> nhấp / kéo trên khung để đặt
            self.arm_t3d_place(key)
            return
        if cat == "stk":                                            # sticker: nhấp / kéo trên khung để đặt
            self.arm_t3d_place(key, sticker=True)
            return
        if cat == "mg" and str(key).startswith("text:"):
            self.arm_text_place(key)
            return
        if cat == "mg" and key not in self.MG_NO_PLACE:          # đợt 2: mẫu đồ họa cũng đặt trực tiếp trên khung
            self.arm_mg_place(key)
            return
        if cat == "lut":
            self.apply_lut(key, silent=True)
            return
        if cat == "trans":
            self.apply_transition(key, silent=True)
            return
        if cat == "fx":
            self.status_lbl.setText("Nhấp đúp (hoặc kéo thả vào timeline) để thêm hiệu ứng tại đầu phát")
            return
        if cat != "sfx" or not HAS_MEDIA:
            return
        from ..sfx import ensure_builtin
        try:
            f = ensure_builtin(key)
        except Exception:
            return
        if self.sfx_player is None:
            self.sfx_player = QMediaPlayer()
            self.sfx_out = follow_default(QAudioOutput())
            self.sfx_player.setAudioOutput(self.sfx_out)
        self.sfx_player.setSource(QUrl.fromLocalFile(str(f)))
        self.sfx_player.play()

    def _build_menu(self):
        mb = self.app_menu                     # menu chữ cũ nay nằm trong nút ☰ ở header (phím tắt giữ nguyên)
        m = mb.addMenu("Tệp")
        self._act(m, "Dự án mới…", self.new_project, "Ctrl+N")
        self._act(m, "Mở dự án…", self.open_dialog, "Ctrl+O")
        self._recent_menu(m)
        self._act(m, "Nhập media…", self.import_media, "Ctrl+I")
        m.addSeparator()
        self._act(m, "Xuất video…", self.export_dialog, "Ctrl+E")
        self._act(m, "Phiên bản bản dựng (V1, V2…)…", self.open_versions)              # Mốc 6
        m.addSeparator()
        self._act(m, "Thoát", self.close, "Ctrl+Q")
        m = mb.addMenu("Sửa")
        self._act(m, "Hoàn tác", self.undo, "Ctrl+Z")
        self._act(m, "Làm lại", self.redo, "Ctrl+Y")
        self._act(m, "Cắt tại playhead   (S trên timeline)", lambda: self.timeline.split_selected())
        self._act(m, "Dọn khoảng trống trên V1", lambda: self.run_cmd("track_close_gaps", {"track": "V1"}))
        self._act(m, "Đóng tất cả khoảng trống (track đang chọn, giữ vị trí clip đầu)",
                  lambda: self.timeline.close_all_gaps())
        self._act(m, "Thêm track video phụ (B-roll)", lambda: self.run_cmd("track_add", {"kind": "video"}))
        self._act(m, "Vừa khung timeline   (Z trên timeline)", self.timeline_fit)
        m.addSeparator()
        self.a_telex = self._act(m, "Bộ gõ Telex có sẵn (khi Unikey không gõ được)", lambda: self.set_telex(not self._telex_on()),
                                 "Ctrl+Shift+V")
        self.a_telex.setCheckable(True)
        m = mb.addMenu("Dựng nhanh")
        self._act(m, "⚡ Một chạm: cắt + phụ đề + SFX + nhạc…", self.vlog_auto_dialog, "Ctrl+Shift+A")
        self._act(m, "🎬 Video tham chiếu & bảng prompt…", self.open_reference, "Ctrl+Shift+R")
        m.addSeparator()
        self._act(m, "Auto cắt vlog (clip đang chọn)…", self.vlog_cut_dialog, "Ctrl+Shift+X")
        self._act(m, "Thêm nhạc nền…", self.music_dialog, "Ctrl+Shift+M")
        self._act(m, "Thêm SFX tại playhead…", self.sfx_dialog, "Ctrl+Shift+S")
        self._act(m, "Tự động chèn SFX…", self.sfx_auto_dialog)
        self._act(m, "Thêm motion graphics tại playhead…", self.mg_dialog, "Ctrl+G")
        self._act(m, "Chữ giá vàng 3D tại playhead…", self.textart_dialog, "Ctrl+Shift+G")
        self._act(m, "Kiểu phụ đề có hiệu ứng (preset)…", self.caption_preset_dialog)
        self._act(m, "Chèn B-roll (media đang chọn) tại playhead…", self.broll_dialog, "Ctrl+B")
        m.addSeparator()
        self._act(m, "Căn phụ đề theo kịch bản…", self.align_script_dialog)
        self._act(m, "Tách giọng khỏi nhạc (media đang chọn)", self.separate_media)
        m = mb.addMenu("Nhịp nhạc")
        self._act(m, "Bắt nhịp nhạc nền (BPM)", self.beats_info)
        self._act(m, "Đặt mốc beat lên timeline…", self.beat_markers_dialog)
        self._act(m, "Dựng montage / clip nhảy theo beat (media đang chọn)…", self.beat_montage_dialog, "Ctrl+Shift+B")
        self._act(m, "Chớp sáng / zoom giật theo beat…", self.beat_fx_dialog)
        self._act(m, "Khớp điểm cắt, chữ, SFX vào beat", lambda: self._run_slow("beat_snap", {}, "Đang khớp beat…"))
        m = mb.addMenu("Hiệu ứng")
        self._act(m, "Hiệu ứng hạt / ánh sáng tại playhead…", self.fx_dialog, "Ctrl+Shift+F")
        self._act(m, "Máy quay chậm (Ken Burns) cho clip đang chọn…", self.motion_dialog, "Ctrl+K")
        self._act(m, "Sticker / emoji tại playhead…", self.sticker_dialog, "Ctrl+Shift+E")
        self._act(m, "Tạo video bằng Remotion…", self.remotion_dialog)
        m = mb.addMenu("Tách người")
        self._act(m, "Tách người khỏi nền (clip đang chọn)", self.matte_selected)
        self._act(m, "Thay nền sau người…", self.background_dialog)
        self._act(m, "Viền sáng quanh người…", self.outline_dialog)
        self._act(m, "Đưa chữ/đồ họa đang chọn ra SAU người", lambda: self._behind_selected(True))
        self._act(m, "Đưa chữ/đồ họa đang chọn ra TRƯỚC người", lambda: self._behind_selected(False))
        self._act(m, "Phụ đề nằm sau người (bật/tắt)", self.toggle_caption_behind)
        m = mb.addMenu("Công cụ")
        self._act(m, "Cắt khoảng im lặng của clip đang chọn", self.cut_silence)
        self._act(m, "Phát hiện pha cầu (media đang chọn)…", self.rally_from_menu)
        self._act(m, "Thiết lập thành phần (model, GPU, giọng offline…)…", self.open_setup_wizard)
        self._act(m, "Kiểm tra môi trường (doctor)…", self.show_doctor)
        m.addSeparator()
        self.a_remake = self._act(m, "Bật AI Remake (thử nghiệm)", lambda: self.toggle_remake())
        self.a_remake.setCheckable(True)
        self._act(m, "AI MC – Đồng bộ khẩu hình (trong tab AI Remake)", lambda: self.show_right_tab("aimc"))
        try:
            from ..remake import is_enabled
            self.a_remake.setChecked(is_enabled())
        except Exception:
            pass
        self._act(m, "Kiểm tra chất lượng (Auto QC)…", self.open_qc, "Ctrl+Shift+Q")    # Mốc 6
        self._act(m, "Khôi phục phiên làm việc dở…", lambda: self.check_recovery(manual=True))
        self._act(m, "Dữ liệu dự án (relink, dọn bộ đệm)…", self.open_data)
        self._act(m, "AI && Chi phí (Local / Cloud)…", self.open_ai_hub)
        self._act(m, "Cài đặt…", self.open_settings)
        self._build_layout_menu(mb)

    # ------------------------------------------------------------ BỐ CỤC (24/11/2026)
    PANEL_NAMES = {"left_card": "Media / Thư viện", "right_card": "Thuộc tính / Phụ đề", "tl_card": "Timeline"}

    def _build_layout_menu(self, mb):
        m = mb.addMenu("Bố cục")
        self._layout_acts = {}
        for n, lab in (("left_card", "Hiện Media / Thư viện"), ("source", "Hiện khung Nguồn"),
                       ("right_card", "Hiện Thuộc tính / Phụ đề"), ("tl_card", "Hiện Timeline")):
            a = self._act(m, lab, lambda n=n: self.toggle_panel(n))
            a.setCheckable(True)
            a.setChecked(n != "source")
            self._layout_acts[n] = a
        m.addSeparator()
        self.act_src_big = self._act(m, "Phóng to khung Nguồn", lambda: self.toggle_big_source())
        self.act_src_big.setCheckable(True)
        self._act(m, "Phóng to khung Chương trình", lambda: (self.b_bigmon.toggle(), self.toggle_big_monitor()))
        sub = m.addMenu("Nguồn + Chương trình")
        self._mon_mode_acts = {}
        for k, lab in (("auto", "Tự động (hẹp thì gộp thành tab)"), ("split", "Luôn đặt cạnh nhau"),
                       ("tabs", "Luôn gộp thành tab")):
            a = self._act(sub, lab, lambda k=k: self.set_mon_mode(k))
            a.setCheckable(True)
            a.setChecked(k == "auto")
            self._mon_mode_acts[k] = a
        m.addSeparator()
        self._act(m, "Khôi phục bố cục mặc định", self.reset_ui_layout)

    def _sync_layout_menu(self):
        acts = getattr(self, "_layout_acts", {})
        hid = getattr(self, "_ui_hidden", set())
        for n, a in acts.items():
            a.setChecked(bool(getattr(self, "_src_shown", False)) if n == "source" else n not in hid)

    def toggle_panel(self, name: str, show: bool | None = None):
        """Ẩn / hiện 1 panel (Media, Nguồn, Thuộc tính, Timeline). Panel đang ở cửa sổ riêng: gắn lại rồi ẩn."""
        if name == "source":
            want = (not self._src_shown) if show is None else bool(show)
            self.show_source() if want else self.hide_source()
            self._sync_layout_menu()
            return
        w = getattr(self, name, None)
        if w is None:
            return
        hid = self.__dict__.setdefault("_ui_hidden", set())
        want = (name in hid) if show is None else bool(show)
        dm = getattr(self, "detacher", None)
        slot = {"left_card": "left", "right_card": "right", "tl_card": "timeline"}.get(name)
        if not want and dm is not None and slot in dm.slots and dm.is_floating(w):
            dm.dock(slot)
        (hid.discard if want else hid.add)(name)
        big = self.b_bigmon.isChecked() or getattr(self, "_src_big", False)
        w.setVisible(want and not big)
        self._sync_layout_menu()

    def _ui_store(self):
        if QApplication.platformName() == "offscreen" and not os.environ.get("KLACUT_UI_LAYOUT"):
            return None
        from ..util import home_dir
        return home_dir() / "ui_layout.json"

    def ui_layout_state(self) -> dict:
        return {"version": 1, "top": self.top_split.sizes(), "main": self.main_split.sizes(),
                "mon": self.mon_split.sizes() if getattr(self, "mon_split", None) is not None else None,
                "hidden": sorted(getattr(self, "_ui_hidden", set())), "mon_mode": getattr(self, "_mon_mode", "auto"),
                "window": [self.width(), self.height()]}

    def save_ui_layout(self) -> None:
        f = self._ui_store()
        if f is None:
            return
        try:
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.ui_layout_state(), ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        except OSError as e:
            print(f"[KLACUT] Không lưu được bố cục: {e}", file=sys.stderr)

    @staticmethod
    def _sizes_fit(sp, sizes, vertical: bool) -> bool:
        """Kích thước đã lưu còn hợp với chỗ hiện có? (đủ số khung, không nhỏ hơn tối thiểu, không vượt chỗ)."""
        if not isinstance(sizes, list) or len(sizes) != sp.count() or not all(isinstance(x, int) for x in sizes):
            return False
        room = (sp.height() if vertical else sp.width()) - sp.handleWidth() * (sp.count() - 1)
        if sum(sizes) > room + 8 or sum(sizes) <= 0:
            return False
        for i, x in enumerate(sizes):
            w = sp.widget(i)
            mn = w.minimumHeight() if vertical else w.minimumWidth()
            if w.isVisible() and x < mn:
                return False
        return True

    def restore_ui_layout(self) -> dict:
        """Khôi phục bố cục đã lưu — CHỈ khi còn vừa chỗ hiện tại (màn hình khác / cửa sổ nhỏ hơn thì bỏ qua phần
        không vừa, dùng bố cục theo tỉ lệ). Trả về phần nào đã khôi phục (để kiểm thử / báo lỗi)."""
        out = {}
        f = self._ui_store()
        if f is None or not f.exists():
            return out
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"[KLACUT] Bỏ qua ui_layout.json hỏng: {e}", file=sys.stderr)
            return out
        return self.apply_ui_layout(d)

    def apply_ui_layout(self, d: dict) -> dict:
        out = {}
        if not isinstance(d, dict):
            return out
        for n in d.get("hidden") or []:
            if n in self.PANEL_NAMES:
                self.toggle_panel(n, False)
                out.setdefault("hidden", []).append(n)
        if d.get("mon_mode") in ("auto", "split", "tabs"):
            self.set_mon_mode(d["mon_mode"])
            out["mon_mode"] = d["mon_mode"]
        for key, sp, vert in (("top", self.top_split, False), ("main", self.main_split, True),
                              ("mon", getattr(self, "mon_split", None), False)):
            if sp is not None and self._sizes_fit(sp, d.get(key), vert):
                sp.setSizes(d[key])
                out[key] = True
            elif sp is not None and d.get(key) is not None:
                out[key] = False                       # không vừa chỗ hiện tại -> giữ bố cục theo tỉ lệ
        self._sync_layout_menu()
        return out

    def reset_ui_layout(self):
        """Khôi phục bố cục mặc định: gắn lại mọi panel, hiện đủ, Nguồn ẩn, tự gộp tab, chia theo không gian làm việc."""
        dm = getattr(self, "detacher", None)
        if dm is not None:
            dm.dock_all()
        if self.b_bigmon.isChecked():
            self.b_bigmon.setChecked(False)
            self.toggle_big_monitor()
        if getattr(self, "_src_big", False):
            self.toggle_big_source(False)
        for n in list(getattr(self, "_ui_hidden", set())):
            self.toggle_panel(n, True)
        self.set_mon_mode("auto")
        if getattr(self, "src_box", None) is not None:
            self.hide_source()
        from . import shell as S
        S.apply_workspace(self, self.ws_combo.currentText())
        f = self._ui_store()
        if f is not None and f.exists():
            try:
                f.unlink()
            except OSError as e:
                print(f"[KLACUT] Không xóa được bố cục đã lưu: {e}", file=sys.stderr)
        self._sync_layout_menu()
        self.statusBar().showMessage("Đã khôi phục bố cục mặc định", 5000)

    def _act(self, menu: QMenu, text: str, fn, shortcut: str | None = None) -> QAction:
        a = QAction(text, self)
        a.triggered.connect(lambda checked=False: fn())
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(f"{text.rstrip('…').strip()} ({shortcut})")
        menu.addAction(a)
        self.addAction(a)                      # menu nằm trong nút ☰ -> gắn vào cửa sổ để phím tắt luôn chạy
        return a

    # ================================================================ du an
    def new_project(self):
        parent = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa dự án")
        if not parent:
            return
        name, ok = QInputDialog.getText(self, "Dự án mới", "Tên dự án:")
        if not ok or not name.strip():
            return
        fmt, ok = QInputDialog.getItem(self, "Khung hình", "Định dạng:", list(FORMATS), 0, False)
        if not ok:
            return
        w, h = FORMATS[fmt]
        try:
            Session.create(Path(parent) / name.strip(), name.strip(), w, h, 30)
        except Exception as e:
            QMessageBox.warning(self, "Lỗi", str(e))
            return
        self.open_project(str(Path(parent) / name.strip()))

    # ------------------------------------------------------------ dự án gần đây
    def _recent_menu(self, parent: QMenu) -> QMenu:
        """Mục 'Mở gần đây' (Open Recent): danh sách dự án mở trước đó, nạp lại mỗi lần bấm."""
        sub = parent.addMenu(icon("history"), "Mở gần đây")
        sub.setToolTipsVisible(True)
        sub.aboutToShow.connect(lambda m=sub: self._fill_recent(m))
        return sub

    def _fill_recent(self, m: QMenu) -> None:
        from . import recent as RC
        m.clear()
        items = RC.entries()
        cur = str(self.sess.dir.resolve()).lower() if self.sess else ""
        n = 0
        for x in items:
            if not x["ok"]:
                continue
            n += 1
            lab = f"{n}.  {x['name']}" if n <= 9 else f"     {x['name']}"
            if str(Path(x["path"]).resolve()).lower() == cur:
                lab += "   (đang mở)"
            a = m.addAction(lab.replace("&", "&&"))
            a.setToolTip(x["path"])
            a.triggered.connect(lambda checked=False, p=x["path"]: self.open_recent(p))
        gone = [x for x in items if not x["ok"]]
        if not n:
            a = m.addAction("(chưa có dự án nào)")
            a.setEnabled(False)
        m.addSeparator()
        if gone:
            m.addAction(f"Bỏ {len(gone)} dự án không còn tồn tại khỏi danh sách",
                        lambda: [RC.remove(x["path"]) for x in gone])
        if items:
            m.addAction("Xóa danh sách gần đây", RC.clear)

    def open_recent(self, path: str) -> None:
        if not (Path(path) / "project.json").is_file():
            from . import recent as RC
            QMessageBox.warning(self, "Mở gần đây", f"Không còn dự án tại:\n{path}\n\nĐã bỏ khỏi danh sách.")
            RC.remove(path)
            return
        self.open_project(path)

    def open_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục dự án (có project.json)")
        if d:
            self.open_project(d)

    def open_project(self, d: str):
        try:
            self.sess = Session.open(d)
        except Exception as e:
            QMessageBox.warning(self, "Không mở được", str(e))
            return
        self.agent = None
        self.draft_rev = -1
        self._pv_unload()
        if getattr(self, "source", None) is not None:
            self.source.release()
        self.pv.set_project_dir(self.sess.dir)
        if getattr(self, "ref_win", None) is not None:
            self.ref_win.close()
            self.ref_win = None
        self.chat.clear()
        if getattr(self, "remake_panel", None) is not None:
            try:
                self.remake_panel.rid = None
                QTimer.singleShot(0, self.remake_panel.reload_list)
            except Exception:
                pass
        if getattr(self, "aimc_panel", None) is not None:
            QTimer.singleShot(0, self.aimc_panel.reload)
        self.timeline.auto_fit = True
        self.reload(force=True)
        if getattr(self, "qe_panel", None) is not None:      # Quick Edit theo dự án vừa mở
            self.qe_panel.set_project(self.sess.dir)
        self.setWindowTitle(f"KLACUT — {self.sess.dir.name}")
        if QApplication.platformName() != "offscreen" or os.environ.get("KLACUT_RECENT"):
            try:
                from . import recent as RC
                RC.add(self.sess.dir, self.sess.dir.name)          # Tệp › Mở gần đây
            except OSError as e:
                print(f"[KLACUT] Không ghi được dự án gần đây: {e}", file=sys.stderr)
        if self.player:
            self.mon_stack.setCurrentIndex(0)
        self._auto_ver_key = (str(self.sess.dir), (self.proj or {}).get("revision"))
        if QApplication.platformName() != "offscreen" or os.environ.get("KLACUT_RECOVERY_CHECK"):
            QTimer.singleShot(800, self.check_recovery)            # Mốc 6: phiên làm việc dở?

    def reload(self, force: bool = False):
        if not self.sess:
            return
        try:
            self.proj = self.sess.load()
        except Exception:
            return  # dang bi ghi giua chung, lan tick sau se doc lai
        self.last_mtime = self.sess.mtime()
        self.timeline.set_project(self.proj)
        if getattr(self, "text_ov", None) is not None:
            self.text_ov.set_project(self.proj)
        src = getattr(self, "source", None)
        if src is not None and src.mid and src.mid not in self.proj.get("media", {}):
            src.release()                                      # media đã bị gỡ khỏi dự án -> nhả file nguồn
        sel = set(self._selected_medias()) if self.media_list.count() else set()
        self.media_list.clear()
        hidden = ("textart_", "fx_", "_matte", "_vocals", "_music.wav")
        for mid, m in self.proj["media"].items():
            name = m["name"]
            if any(h in name for h in hidden) or "/emoji/" in str(m.get("path", "")).replace("\\", "/") \
                    or "sfx_cache" in str(m.get("path", "")):
                continue                     # ẩn media sinh tự động (chữ 3D, hiệu ứng, SFX, sticker...)
            kind_ic = {"video": "film", "image": "image", "audio": "music"}.get(m["kind"], "film")
            kind_vn = {"video": "Video", "image": "Ảnh", "audio": "Âm thanh"}.get(m["kind"], m["kind"])
            dur = "" if m["kind"] == "image" else "  ·  " + fmt_time(m["duration"])[:5]
            it = QListWidgetItem(icon(kind_ic, T.C["dim"]), f"{name}\n{kind_vn}{dur}  ·  {mid}")
            it.setToolTip(f"{mid} · {name}\n{m.get('width', 0)}×{m.get('height', 0)} · {fmt_time(m['duration'])}")
            it.setData(Qt.ItemDataRole.UserRole, mid)
            it.setData(Qt.ItemDataRole.UserRole + 1, m["kind"])
            self.media_list.addItem(it)
            if mid in sel:
                it.setSelected(True)
        self._apply_media_filter()
        self.refresh_media_icons()
        self.refresh_history()
        self.refresh_caption_text()
        self.on_select(self.timeline.selected or "")
        dur = P.timeline_duration(self.proj)
        st = self.proj["settings"]
        self.status_lbl.setText(f"Trạng thái: Sẵn sàng  ·  bản sửa {self.proj['revision']}")
        self.proj_lbl.setText(f"Dự án: {self.proj['name']}")
        self._update_status_info(st, dur)
        self.dur_lbl.setText(fmt_time(dur))
        self.seek.setRange(0, int(dur * 1000))
        self.pv.update(self.proj)
        if self._pv_playing() and self.pv_src is not None and self.pv_src.get("rev") != self.proj.get("revision"):
            self.pv.request_play(self.timeline.playhead)   # đang phát mà timeline vừa đổi: dựng chỗ đang phát trước
        self._pv_label()
        self.schedule_still()

    def _update_status_info(self, st: dict, dur: float):
        """Các ô ở thanh trạng thái + trạng thái lưu ở header (chỉ hiển thị, đọc từ dự án)."""
        from math import gcd
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        g = gcd(w, h) or 1
        self.st_proj.setText(f" {self.proj['name']}")
        self.st_aspect.setText(f" {w // g}:{h // g}" if w and h else " —")
        self.st_res.setText(f" {w} × {h}")
        self.st_fps.setText(f" {st.get('fps')}")
        self.st_dur.setText(f" {fmt_time(dur)}")
        self.save_lbl.setText("Đã lưu (" + time.strftime("%H:%M:%S", time.localtime(self.last_mtime)) + ")"
                              if self.last_mtime else "")

    def tick(self):
        if self.sess and self.sess.mtime() != self.last_mtime:
            self.reload()          # agent/CLI/Codex vua sua du an -> cap nhat ngay

    # ================================================================ lenh
    def run_cmd(self, name: str, args: dict):
        if not self.sess:
            return None
        try:
            r = self.sess.execute(name, args, actor="user")
        except Exception as e:
            QMessageBox.warning(self, "Lỗi", str(e))
            r = None
        self.reload()
        return r

    def run_batch(self, ops: list):
        self.run_cmd("timeline_apply", {"ops": ops})

    def open_tts(self):
        """Công cụ TTS chung (cửa sổ riêng, đổi kích thước được). Module riêng: lỗi không làm hỏng phần mềm cũ."""
        dlg = getattr(self, "_tts_dlg", None)
        if dlg is None:
            try:
                from .tts_panel import TTSWindow
                dlg = self._tts_dlg = TTSWindow(self)
            except Exception as e:
                QMessageBox.warning(self, "TTS", f"Không mở được TTS: {e}")
                return
        else:
            dlg.load_takes()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_opendesign(self):
        """Open Design (cửa sổ riêng). Module riêng: lỗi không làm hỏng phần mềm cũ."""
        dlg = getattr(self, "_od_dlg", None)
        if dlg is None:
            try:
                from .opendesign_panel import OpenDesignWindow
                dlg = self._od_dlg = OpenDesignWindow(self)
            except Exception as e:
                QMessageBox.warning(self, "Open Design", f"Không mở được Open Design: {e}")
                return
        else:
            dlg.check()
            dlg.load_jobs()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _build_smartscene_launcher(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(10, 10, 10, 10)
        t = QLabel("<b>Phân cảnh &amp; QC</b><br>Kịch bản → Giọng đọc → Phân cảnh → Duyệt → Tạo Timeline → QC → Xuất video."
                   "<br><br>Tự chia cảnh theo lời đọc thật, gợi ý ảnh / video sản phẩm có sẵn, chữ trên hình chỉ lấy từ "
                   "dữ liệu đã duyệt; QC đo thật bản xuất (khung hình, âm lượng, đồng bộ, vùng an toàn chữ…).")
        t.setWordWrap(True)
        v.addWidget(t)
        b = QPushButton("Mở Phân cảnh && QC…")
        b.setObjectName("primary")
        b.clicked.connect(lambda checked=False: self.open_smartscene())
        v.addWidget(b)
        v.addStretch(1)
        return w

    def open_smartscene(self):
        """Cửa sổ Phân cảnh & QC (Smart Scene). Module riêng: lỗi không làm hỏng phần mềm cũ."""
        dlg = getattr(self, "_smartscene_dlg", None)
        if dlg is None:
            try:
                from PySide6.QtWidgets import QDialog
                from .smartscene_panel import SmartScenePanel
                dlg = QDialog(self)
                dlg.setWindowTitle("Phân cảnh & QC — Smart Scene")
                dlg.resize(1180, 860)
                lay = QVBoxLayout(dlg)
                lay.setContentsMargins(0, 0, 0, 0)
                dlg.panel = SmartScenePanel(self)
                lay.addWidget(dlg.panel)
                self._smartscene_dlg = dlg
            except Exception as e:
                QMessageBox.warning(self, "Phân cảnh & QC", f"Không mở được: {e}")
                return
        dlg.panel.refresh()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def run_async(self, fn, callback):
        self._cb_id += 1
        cid = self._cb_id
        self._callbacks[cid] = callback

        def work():
            try:
                self.bridge.asyncDone.emit(cid, fn(), None)
            except Exception as e:
                self.bridge.asyncDone.emit(cid, None, e)
        threading.Thread(target=work, daemon=True).start()

    def _on_async_done(self, cid: int, res, err):
        cb = self._callbacks.pop(cid, None)
        if cb:
            cb(res, err)

    def undo(self):
        if self.sess:
            try:
                self.sess.undo("user")
            except Exception as e:
                self.statusBar().showMessage(str(e), 3000)
            self.reload()

    def redo(self):
        if self.sess:
            try:
                self.sess.redo("user")
            except Exception as e:
                self.statusBar().showMessage(str(e), 3000)
            self.reload()

    def refresh_history(self):
        self.hist.clear()
        if not self.sess:
            return
        try:
            h = self.sess.history()
        except Exception:
            return
        for e in reversed(h["entries"]):
            it = QListWidgetItem(("● " if e["current"] else "   ") +
                                 f"{time.strftime('%H:%M:%S', time.localtime(e['time']))} [{e['actor']}] {e['label']}")
            self.hist.addItem(it)

    # ================================================================ media
    def import_media(self):
        if not self.sess:
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn media", "", "Media (*.mp4 *.mov *.mkv *.avi *.webm *.m4v "
                                                "*.mp3 *.wav *.m4a *.aac *.png *.jpg *.jpeg *.webp);;Tất cả (*)")
        self.import_paths(files)

    def import_paths(self, files: list):
        """Nhập danh sách file (từ hộp chọn file hoặc kéo-thả) — cùng lệnh media_import như trước."""
        if not self.sess:
            QMessageBox.information(self, "Nhập media", "Mở hoặc tạo dự án trước khi nhập media.")
            return
        if files:
            n = len(files)
            self.statusBar().showMessage(f"Đang nhập {n} file…")
            self.run_async(lambda: self.sess.execute("media_import", {"paths": files, "skip_errors": True},
                                                     actor="user"),
                           lambda r, e: self._import_done(n, r, e))

    def _import_done(self, n: int, r, e):
        self.reload()
        if e:
            self.statusBar().clearMessage()
            QMessageBox.warning(self, "Nhập media", str(e))
            return
        res = (r or {}).get("result", r) or {}
        got = len(res.get("imported", []) or [])
        errs = res.get("errors", []) or []
        self.statusBar().showMessage(f"Đã nhập {got}/{n} file" + (f" · {len(errs)} lỗi" if errs else ""), 6000)
        if errs:
            lines = "\n".join(f"• {Path(x['path']).name}: {x['error']}" for x in errs[:15])
            more = f"\n… và {len(errs) - 15} file khác" if len(errs) > 15 else ""
            QMessageBox.warning(self, "Nhập media", f"Đã nhập {got}/{n} file. Các file sau không nhập được:\n\n"
                                f"{lines}{more}")

    def on_media_dropped(self, info: dict):
        """Thả media (từ thư viện hoặc Explorer) lên timeline: 1 lệnh media_place = 1 lần Undo."""
        if not self.sess:
            QMessageBox.information(self, "Thả media", "Mở hoặc tạo dự án trước.")
            return
        args = {k: v for k, v in info.items() if k in ("medias", "paths", "track", "start", "mode") and v is not None}
        if not args.get("medias") and not args.get("paths"):
            return
        args["image_duration"] = float(getattr(self, "image_default_dur", 3.0))
        if args.get("paths"):
            self.statusBar().showMessage(f"Đang nhập và đặt {len(args['paths'])} file lên timeline…")
            self.run_async(lambda: self.sess.execute("media_place", args, actor="user"), self._place_done)
        else:
            try:
                r = self.sess.execute("media_place", args, actor="user")
            except Exception as e:
                self._place_done(None, e)
                return
            self._place_done(r, None)

    def _place_done(self, r, e):
        self.reload()
        if e:
            self.statusBar().clearMessage()
            QMessageBox.warning(self, "Thả media", f"Không đặt được media lên timeline — timeline giữ nguyên.\n\n{e}")
            return
        res = (r or {}).get("result", r) or {}
        placed = res.get("placed", []) or []
        errs = res.get("errors", []) or []
        word = {"insert": "Đã chèn", "overwrite": "Đã ghi đè"}.get(res.get("mode"), "Đã đặt")
        extra = ""
        if res.get("mode") == "insert" and res.get("shifted"):
            extra = f", đẩy {len(res['shifted'])} clip sau sang phải"
        elif res.get("mode") == "overwrite" and (res.get("removed") or res.get("trimmed") or res.get("split")):
            extra = (f", thay {len(res.get('removed', []))} clip, cắt {len(res.get('trimmed', []))}, "
                     f"chia {len(res.get('split', []))}")
        self.statusBar().showMessage(f"{word} {len(placed)} clip lên timeline{extra} (Ctrl+Z để hoàn tác)"
                                     + (f" · {len(errs)} file lỗi" if errs else ""), 6000)
        if errs:
            QMessageBox.warning(self, "Thả media", "Một số file không nhập được:\n\n" +
                                "\n".join(f"• {Path(x['path']).name}: {x['error']}" for x in errs[:15]))

    def media_id(self, item) -> str:
        return item.data(Qt.ItemDataRole.UserRole)

    def on_media_clicked(self, item):
        """Bấm 1 lần vào media. Có khung Nguồn (kiểu Premiere) thì KHÔNG đụng khung Chương trình: Chương trình luôn là
        bản dựng timeline đúng khung dự án (vd 9:16). Lỗi cũ 27/11: bấm (hoặc nhấp đúp để mở Nguồn) -> Chương trình
        phát thẳng file gốc ngang 16:9 như thể khung dự án đổi theo."""
        if self.source is not None:
            return
        if self.player and self.proj:
            m = self.proj["media"].get(self.media_id(item))
            if m and m["kind"] != "image":
                self.player.setSource(QUrl.fromLocalFile(m["path"]))
                self.player.pause()

    def on_media_double(self, item):
        """Nhấp đúp video / âm thanh -> mở trong Source Monitor (kiểu Premiere). Ảnh: thêm vào timeline như cũ."""
        mid = self.media_id(item)
        if self.open_in_source(mid):
            return
        self.run_cmd("clip_add", {"media": mid})

    # ------------------------------------------------------------ SOURCE MONITOR
    def open_in_source(self, mid: str) -> bool:
        m = (self.proj or {}).get("media", {}).get(mid)
        if self.source is None or not m or m.get("kind") not in ("video", "audio"):
            return False
        if not Path(m["path"]).exists():
            QMessageBox.warning(self, "Nguồn", f"Không thấy file:\n{m['path']}")
            return True
        self._pause_program()
        self.show_source()
        self._mon_tab("source")
        self.source.load(mid, m)
        self.source.setFocus()
        self.statusBar().showMessage("Nguồn: I = điểm In, O = điểm Out, kéo 'Hình + Tiếng' / 'Chỉ hình' / 'Chỉ tiếng' "
                                     "xuống timeline (giữ Ctrl khi thả = Ghi đè)", 8000)
        return True

    def _src_floating(self) -> bool:
        dm = getattr(self, "detacher", None)
        return bool(dm and self.src_box is not None and dm.is_floating(self.src_box))

    def show_source(self):
        """Hiện khung Nguồn: đang ở cửa sổ riêng -> đưa lên trước; đang ẩn -> mở cạnh khung Chương trình."""
        if self.src_box is None:
            return
        if self._src_floating():
            self.detacher.raise_if_floating(self.src_box)
            return
        first = not self._src_shown
        self._src_shown = True
        self.src_box.show()
        self._mon_card_vis()
        self._sync_layout_menu()
        if first and self.mon_split is not None and self.mon_split.indexOf(self.src_box) >= 0:
            w = max(2, self.mon_split.width())
            self.mon_split.setSizes([int(w * 0.45), w - int(w * 0.45)])

    def hide_source(self):
        if self.src_box is None:
            return
        if self.source is not None:
            self.source.pause()
        if self._src_floating():
            self.detacher.dock("source")
        self._src_shown = False
        self.src_box.hide()
        self._mon_card_vis()
        self._sync_layout_menu()

    def _on_detach_changed(self, name: str, floating: bool):
        if name == "source" and not floating:
            self._src_shown = True                 # gắn Nguồn lại vào cửa sổ chính -> hiện cạnh Chương trình
        if name in ("monitor", "source"):
            # 27/11: gắn lại (setVideoOutput) không đủ khi khung video đã chuyển cửa sổ -> vẫn đen (nhất là lúc GẮN
            # trở lại cửa sổ chính). Thay bằng khung video MỚI tạo trong cửa sổ hiện tại.
            QTimer.singleShot(60, lambda n=name: self._fresh_video(n))
        self._mon_card_vis()

    def _fresh_video(self, name: str):
        if name == "source":
            if self.source is not None and hasattr(self.source, "fresh_video"):
                self.source.fresh_video()
            return
        if not self.player or not HAS_MEDIA:
            return
        old, cur = self.video, self.mon_stack.currentIndex()
        pos = self.player.position()
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        new = QVideoWidget()
        new.setMinimumSize(old.minimumSize())
        new.setStyleSheet("background:black;")
        i = self.mon_stack.indexOf(old)
        self.mon_stack.insertWidget(i, new)
        self.mon_stack.removeWidget(old)
        self.mon_stack.setCurrentIndex(cur)
        self.player.setVideoOutput(new)
        self.video = new
        from .video_rebind import VideoRebinder
        self.video_rebinder = VideoRebinder(new, lambda: self._rebind_video("monitor"),
                                            lambda: not self.player.source().isEmpty())
        old.hide()
        old.deleteLater()
        if not playing and not self.player.source().isEmpty():
            self.player.setPosition(pos)

    def _rebind_video(self, name: str):
        """Khung video vừa chuyển sang cửa sổ khác (tách / gắn panel): bộ phát vẫn ra tiếng nhưng MẤT HÌNH (lỗi
        gặp 23/11/2026) -> gắn lại đầu ra hình cho bộ phát; đang dừng thì tua tại chỗ để vẽ lại khung hiện tại."""
        if name == "source":
            if self.source is not None:
                self.source.rebind_video()
            return
        if not self.player or not HAS_MEDIA:
            return
        pos = self.player.position()
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.player.setVideoOutput(None)
        self.player.setVideoOutput(self.video)
        if not playing and not self.player.source().isEmpty():
            self.player.setPosition(pos)

    def _mon_card_vis(self):
        self._apply_mon_layout()

    MON_TABS_IN, MON_TABS_OUT = 600, 660            # px: hẹp hơn -> gộp tab; rộng hơn -> tách lại (chống nhấp nháy)

    def _apply_mon_layout(self):
        """MỘT chỗ duy nhất quyết định khung Nguồn / Chương trình hiện thế nào trong cửa sổ chính:
        cạnh nhau, gộp 2 tab (hẹp hoặc người dùng chọn), phóng to 1 khung, hay đang ở cửa sổ riêng."""
        if getattr(self, "mon_split", None) is None:
            return
        dm = getattr(self, "detacher", None)
        src_float = self._src_floating()
        prog_float = bool(dm and dm.is_floating(self.prog_box))
        src_in = self._src_shown and not src_float and not self._big_mode
        prog_in = not prog_float and not self._src_big
        compact = False
        if src_in and prog_in:
            if self._mon_mode == "tabs":
                compact = True
            elif self._mon_mode == "auto":
                w = self.mon_card.width()
                compact = w < (self.MON_TABS_OUT if self._mon_compact else self.MON_TABS_IN)
        if compact and not self._mon_compact:            # vừa chuyển sang dạng tab: mở đúng khung đang dùng
            self.mon_tabbar.blockSignals(True)
            self.mon_tabbar.setCurrentIndex(0 if getattr(self, "_mon_last", "program") == "source" else 1)
            self.mon_tabbar.blockSignals(False)
        self._mon_compact = compact
        self.mon_tabbar.setVisible(compact)
        if compact:
            cur = self.mon_tabbar.currentIndex()
            self.src_box.setVisible(cur == 0)
            self.prog_box.setVisible(cur == 1)
        else:
            if not src_float:
                self.src_box.setVisible(src_in)
            if not prog_float:
                self.prog_box.setVisible(prog_in)
        if src_float:
            self.src_box.show()
        if prog_float:
            self.prog_box.show()
        self.mon_card.setVisible((src_in or prog_in) and "mon_card" not in getattr(self, "_ui_hidden", set()))

    def _mon_tab(self, which: str):
        """Đang gộp tab: chuyển sang tab Nguồn / Chương trình (vd. vừa mở nguồn, bấm F5)."""
        self._mon_last = which
        tb = getattr(self, "mon_tabbar", None)
        if tb is not None and self._mon_compact:
            tb.setCurrentIndex(0 if which == "source" else 1)

    def set_mon_mode(self, mode: str):
        if mode not in ("auto", "split", "tabs") or getattr(self, "mon_split", None) is None:
            return
        self._mon_mode = mode
        for k, a in getattr(self, "_mon_mode_acts", {}).items():
            a.setChecked(k == mode)
        self._apply_mon_layout()

    def _source_active(self) -> bool:
        """Space phát NGUỒN khi khung Nguồn đang được chọn (bấm vào / vừa mở), không thì phát timeline như cũ."""
        if self.source is None or not self.source.mid:
            return False
        fw = QApplication.focusWidget()
        return fw is not None and (fw is self.source or self.source.isAncestorOf(fw))

    def _pause_program(self):
        if self.player and (self._pv_playing() or self._want_play_at is not None or self._pv_intent):
            self._toggle_program()

    def _source_done(self, r):
        if not r:
            return
        from ..source_range import WHAT_LABEL
        word = {"insert": "Chèn", "overwrite": "Ghi đè"}.get(r.get("mode"), "Đặt")
        where = r.get("track") or r.get("audio_track") or ""
        msg = f"{word} {WHAT_LABEL.get(r.get('what'), '')} {float(r.get('length', 0)):.2f}s → {where} tại " \
              f"{fmt_time(float(r.get('start', 0)))} (Ctrl+Z để hoàn tác)"
        if r.get("note"):
            msg += f" · {r['note']}"
        self.statusBar().showMessage(msg, 8000)

    def on_source_dropped(self, info: dict):
        self._source_done(self.run_cmd("source_place", dict(info)))

    def on_source_place(self, d: dict):
        """Nút Chèn ( , ) / Ghi đè ( . ) trong khung Nguồn: đặt tại playhead timeline vào TRACK ĐÍCH (ô mã track nền
        xanh trên đầu track, kiểu Premiere): hình -> track hình đích, tiếng -> track âm thanh đích. Chưa chọn track
        đích thì là V1 và track Âm thanh gốc (không bao giờ tự chọn track giọng đọc / SFX / nhạc)."""
        if not self.proj:
            return
        tg = P.source_targets(self.proj)
        args = {"media": d["media"], "src_in": d["in"], "src_out": d["out"], "what": d["what"],
                "start": round(float(self.timeline.playhead), 3), "mode": d.get("mode", "insert")}
        if d["what"] == "audio":
            if tg.get("audio"):
                args["track"] = tg["audio"]
        else:
            if tg.get("video"):
                args["track"] = tg["video"]
            if d["what"] == "av" and tg.get("audio"):
                args["audio_track"] = tg["audio"]
        self._source_done(self.run_cmd("source_place", args))

    def add_medias_to_timeline(self, ids: list[str]) -> None:
        """Thêm nhiều media nối đuôi nhau theo thứ tự trong lưới — 1 lần Hoàn tác."""
        if not ids:
            return
        if len(ids) == 1:
            self.run_cmd("clip_add", {"media": ids[0]})
            return
        self.run_batch([{"cmd": "clip_add", "args": {"media": i}} for i in ids])
        self.status_lbl.setText(f"Đã thêm {len(ids)} media vào timeline — Ctrl+Z để bỏ")

    def on_media_menu(self, pos):
        it = self.media_list.itemAt(pos)
        if not it:
            return
        mid = self.media_id(it)
        sel = self.media_list.selected_ids() if hasattr(self.media_list, "selected_ids") else self._selected_medias()
        many = sel if (mid in sel and len(sel) > 1) else [mid]     # chuột phải trong nhóm đang chọn -> cả nhóm
        m = QMenu(self)
        a1 = m.addAction("Thêm vào timeline" + (f" ({len(many)} media)" if len(many) > 1 else ""))
        a2 = m.addAction("Phát hiện pha cầu / cắt tự động…")
        a3 = m.addAction("Gỡ khỏi dự án")
        ch = m.exec(self.media_list.mapToGlobal(pos))
        if ch == a1:
            self.add_medias_to_timeline(many)
        elif ch == a2:
            self.rally_dialog(mid)
        elif ch == a3:
            self.run_cmd("media_remove", {"media": mid})

    def rally_dialog(self, mid: str):
        def analyze(params, cb):
            self.run_async(lambda: self.sess.execute("analyze_rallies", params, actor="user"), cb)

        def apply(args):
            self.status_lbl.setText("Đang cắt tự động…")
            self.run_cmd("auto_rally_cut", args)

        RallyDialog(self, mid, analyze, apply).exec()

    def cut_silence(self):
        if not self.timeline.selected:
            QMessageBox.information(self, "Chọn clip", "Hãy chọn một clip trên timeline trước.")
            return
        self.status_lbl.setText("Đang tìm khoảng im lặng…")
        sel = self.timeline.selected
        self.run_async(lambda: self.sess.execute("auto_cut_silence", {"clip": sel}, actor="user"),
                       lambda r, e: (QMessageBox.warning(self, "Lỗi", str(e)) if e else None, self.reload()))

    # ================================================================ vlog / review
    def timeline_fit(self):
        self.timeline.auto_fit = True
        self.timeline.fit_view()

    def _need(self) -> bool:
        if not self.sess:
            QMessageBox.information(self, "Chưa mở dự án", "Hãy tạo hoặc mở dự án trước (menu Tệp).")
            return False
        return True

    def _selected_media(self) -> str | None:
        it = self.media_list.currentItem()
        return self.media_id(it) if it else None

    def _run_slow(self, name: str, args: dict, msg: str):
        self.status_lbl.setText(msg)

        def done(r, e):
            if e:
                QMessageBox.warning(self, "Lỗi", str(e))
            else:
                self.status_lbl.setText("Xong: " + json.dumps(r, ensure_ascii=False)[:160])
            self.reload()
        self.run_async(lambda: self.sess.execute(name, args, actor="user"), done)

    def _main_clip(self) -> str | None:
        if self.timeline.selected:
            _, c = P.find_clip(self.proj, self.timeline.selected)
            if c.get("media"):
                return c["id"]
        v1 = next((t for t in self.proj["tracks"] if t["kind"] == "video"), None)
        if v1 and len(v1["clips"]) == 1:
            return v1["clips"][0]["id"]
        QMessageBox.information(self, "Chọn clip", "Hãy chọn clip video chính trên timeline (bấm vào clip trên V1).")
        return None

    def vlog_auto_dialog(self):
        if not self._need():
            return
        cid = self._main_clip()
        if not cid:
            return
        from ..subtitles import CAPTION_PRESETS
        r = form_dialog(self, "Một chạm cho vlog / review", [
            ("silence", "Cắt khoảng lặng", "bool", True),
            ("fillers", "Bỏ từ đệm ừm/à/ờ (cần Whisper, chậm hơn)", "bool", False),
            ("zoom_alt", "Zoom xen kẽ che jump-cut (1 = tắt)", "float", 1.1, (1.0, 1.5, 0.02)),
            ("captions", "Tạo phụ đề (Whisper)", "bool", True),
            ("caption_preset", "Kiểu phụ đề", "choice", "tiktok_pop", list(CAPTION_PRESETS)),
            ("emphasis", "Từ khóa nhấn (cách nhau bởi dấu phẩy)", "str", ""),
            ("sfx", "Tự chèn SFX", "bool", True),
            ("music", "File nhạc nền (bỏ trống = không)", "str", ""),
            ("music_volume", "Âm lượng nhạc", "float", 0.18, (0.0, 1.5, 0.02)),
        ], note=f"Áp dụng cho clip {cid}. Mọi bước gộp thành 1 mục Lịch sử (Ctrl+Z để hoàn tác).")
        if r is None:
            return
        r["clip"] = cid
        r["emphasis"] = [w.strip() for w in r["emphasis"].split(",") if w.strip()]
        if not r["music"]:
            r.pop("music")
        self._run_slow("vlog_auto", r, "Đang tự động dựng vlog… (Whisper lần đầu sẽ tải model)")

    def vlog_cut_dialog(self):
        if not self._need():
            return
        cid = self._main_clip()
        if not cid:
            return
        r = form_dialog(self, f"Auto cắt vlog — {cid}", [
            ("noise_db", "Ngưỡng im lặng (dB) — tăng về -40 nếu cắt hụt", "float", -33, (-70, -10, 1)),
            ("min_silence", "Khoảng lặng tối thiểu bị cắt (s)", "float", 0.45, (0.1, 5, 0.05)),
            ("pad", "Giữ thêm mỗi đầu đoạn (s)", "float", 0.08, (0, 1, 0.02)),
            ("zoom_alt", "Zoom xen kẽ che jump-cut (1 = tắt)", "float", 1.1, (1.0, 1.5, 0.02)),
            ("fillers", "Bỏ từ đệm ừm/à/ờ (Whisper)", "bool", False),
        ])
        if r is not None:
            r["clip"] = cid
            self._run_slow("auto_vlog_cut", r, "Đang cắt khoảng lặng…")

    def music_dialog(self):
        if not self._need():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Chọn nhạc nền", "", "Âm thanh (*.mp3 *.wav *.m4a *.aac *.ogg *.flac)")
        if not p:
            return
        r = form_dialog(self, "Nhạc nền", [
            ("volume", "Âm lượng (0.1-0.3 là vừa)", "float", 0.18, (0, 2, 0.02)),
            ("fade_in", "Fade vào (s)", "float", 1.0, (0, 10, 0.5)),
            ("fade_out", "Fade ra (s)", "float", 2.0, (0, 10, 0.5)),
            ("src_in", "Bắt đầu từ giây thứ (của bài nhạc)", "float", 0.0, (0, 3600, 1)),
            ("loop", "Lặp nếu bài ngắn hơn video", "bool", True),
        ], note="Nhạc tự hạ xuống khi có tiếng nói (ducking) và phủ đúng độ dài video.")
        if r is not None:
            r["path"] = p
            self.run_cmd("music_add", r)

    def sfx_dialog(self):
        if not self._need():
            return
        from .. import sfx as SFX
        lst = SFX.list_sfx(self.sess.dir)
        names = [f"{x['name']} — {x['desc']}" if x["source"] == "builtin" else f"{x['name']} — (của bạn)" for x in lst]
        r = form_dialog(self, "Thêm SFX", [
            ("name", "Âm thanh", "choice", names[0], names),
            ("at", "Tại giây", "float", round(self.timeline.playhead, 2), (0, 36000, 0.05)),
            ("volume", "Âm lượng", "float", 0.8, (0, 4, 0.05)),
        ], note="Thêm SFX riêng: chép file .wav/.mp3 vào thư mục sfx trong dự án hoặc ~/.klacut/sfx.")
        if r is not None:
            r["name"] = r["name"].split(" — ")[0]
            self.run_cmd("sfx_add", r)

    def sfx_auto_dialog(self):
        if not self._need():
            return
        r = form_dialog(self, "Tự động chèn SFX", [
            ("cuts", "Chỗ cắt chuyển cảnh (whoosh)", "bool", False),
            ("broll", "Khi B-roll xuất hiện", "bool", True),
            ("text", "Khi chữ xuất hiện (pop)", "bool", True),
            ("mg", "Khi motion graphics xuất hiện (theo mẫu)", "bool", True),
            ("markers", "Tại các dấu mốc", "bool", False),
            ("volume", "Âm lượng", "float", 0.6, (0, 4, 0.05)),
            ("min_gap", "Giãn cách tối thiểu (s)", "float", 0.6, (0, 10, 0.1)),
        ], note="Chạy lại sẽ thay các SFX tự động cũ (SFX bạn tự thêm được giữ nguyên).")
        if r is not None:
            on = [k for k in ("cuts", "broll", "text", "mg", "markers") if r.pop(k)]
            self.run_cmd("sfx_auto", {**r, "on": on})

    def mg_dialog(self):
        if not self._need():
            return
        from .. import motion
        names = [f"{n} — {d[2]}" for n, d in motion.TEMPLATES.items()]
        r = form_dialog(self, "Thêm motion graphics", [
            ("template", "Mẫu", "choice", names[0], names),
            ("text", "Chữ chính", "str", ""),
            ("text2", "Chữ phụ (bullets: ý 1|ý 2|ý 3)", "str", ""),
            ("start", "Bắt đầu (s)", "float", round(self.timeline.playhead, 2), (0, 36000, 0.1)),
            ("duration", "Thời lượng (s, 0 = mặc định)", "float", 0, (0, 600, 0.5)),
            ("color", "Màu nhấn (#RRGGBB, trống = mặc định)", "color", ""),
            ("x", "Vị trí ngang 0-1 (-1 = mặc định)", "float", -1, (-1, 1, 0.02)),
            ("y", "Vị trí dọc 0-1 (-1 = mặc định)", "float", -1, (-1, 1, 0.02)),
            ("value", "Số sao (rating)", "float", 5, (0, 5, 0.5)),
            ("icon", "Biểu tượng (bullets: check/cross/dot · counter: eye/heart/star/up)", "choice", "check",
             ["check", "cross", "dot", "eye", "heart", "star", "up", "none"]),
            ("shape", "Nét vẽ tay (scribble)", "choice", "circle", ["circle", "underline", "double", "cross", "arrow", "box"]),
            ("dir", "Hướng mũi tên", "choice", "down", ["down", "up", "left", "right"]),
        ])
        if r is None:
            return
        tpl = r["template"].split(" — ")[0]
        args = {"template": tpl, "start": r["start"]}
        for k in ("text", "text2", "color"):
            if r[k]:
                args[k] = r[k]
        if r["duration"] > 0:
            args["duration"] = r["duration"]
        for k in ("x", "y"):
            if r[k] >= 0:
                args[k] = r[k]
        if tpl == "rating":
            args["value"] = r["value"]
        if tpl in ("bullets", "counter"):
            args["icon"] = r["icon"] if tpl == "counter" or r["icon"] in ("check", "cross", "dot") else "check"
            if tpl == "counter" and r["icon"] in ("check", "cross", "dot"):
                args["icon"] = "eye"
        if tpl == "scribble":
            args["shape"] = r["shape"]
        if tpl == "arrow":
            args["dir"] = r["dir"]
        self.run_cmd("mg_add", args)

    def textart_dialog(self):
        if not self._need():
            return
        r = form_dialog(self, "Chữ nghệ thuật 3D (giá, % giảm, SALE…)", [
            ("text", "Nội dung (vd. 200K, 299.000đ, -50%)", "str", "200K"),
            ("style", "Kiểu", "choice", "gold", ["gold", "silver", "red", "neon", "green"]),
            ("start", "Bắt đầu (s)", "float", round(self.timeline.playhead, 2), (0, 36000, 0.1)),
            ("duration", "Thời lượng (s)", "float", 3.0, (0.5, 60, 0.5)),
            ("anim", "Hiệu ứng", "choice", "pop", ["pop", "zoom", "slide", "fade", "none"]),
            ("width", "Bề rộng (0-1 khung)", "float", 0.7, (0.1, 1, 0.05)),
            ("x", "Tâm ngang 0-1", "float", 0.5, (0, 1, 0.02)),
            ("y", "Tâm dọc 0-1", "float", 0.62, (0, 1, 0.02)),
            ("italic", "Nghiêng", "bool", False),
            ("sfx", "Âm thanh đi kèm", "choice", "cash", ["cash", "pop", "hit", "ding", "bubble", "none"]),
        ], note="Sửa sau: chọn clip trên track V3 rồi nhờ agent/CLI 'textart_set', hoặc xóa và thêm lại.")
        if r is not None and r["text"]:
            self.status_lbl.setText("Đang vẽ chữ 3D…")
            self._run_slow("textart_add", r, "Đang vẽ chữ 3D…")

    def caption_preset_dialog(self):
        if not self._need():
            return
        from ..subtitles import CAPTION_PRESETS, caption_label
        labels = {caption_label(k): k for k in CAPTION_PRESETS}
        r = form_dialog(self, "Kiểu phụ đề có hiệu ứng", [
            ("name", "Mẫu", "choice", caption_label("tm_xanh_phat_sang"), list(labels)),
            ("emphasis", "Từ khóa nhấn (dấu phẩy)", "str", ""),
        ], note="scatter: rải chữ, từ khóa to phát sáng + nét vẽ tay · tiktok_pop: từ đang đọc nảy to · karaoke: đổi màu · "
                "boxed: nền hộp · review_bold: chữ HOA đậm · typewriter: hiện dần · clean: gọn nhẹ · slide_up: trượt lên · neon: viền màu."
                " · Chữ 2 tầng: chữ phụ nhỏ + chữ chính IN HOA phát sáng (chỉnh vị trí, màu, hiệu ứng ở tab Phụ đề).")
        if r is not None:
            em = [w.strip() for w in r["emphasis"].split(",") if w.strip()]
            self.run_cmd("captions_preset", {"name": labels.get(r["name"], r["name"]), **({"emphasis": em} if em else {})})

    def broll_dialog(self):
        if not self._need():
            return
        mid = self._selected_media()
        if not mid:
            QMessageBox.information(self, "Chọn media", "Chọn 1 media (ảnh/video sản phẩm) ở danh sách bên trái trước.")
            return
        r = form_dialog(self, f"Chèn B-roll {mid}", [
            ("at", "Tại giây", "float", round(self.timeline.playhead, 2), (0, 36000, 0.1)),
            ("duration", "Thời lượng (s)", "float", 3.0, (0.2, 600, 0.5)),
            ("src_in", "Lấy từ giây (video nguồn)", "float", 0.0, (0, 36000, 0.5)),
            ("fit", "Khung", "choice", "cover", ["cover", "blur", "contain"]),
            ("zoom", "Phóng to", "float", 1.0, (1, 3, 0.05)),
        ])
        if r is not None:
            self.run_cmd("broll_add", {"media": mid, **r})

    def _selected_medias(self) -> list[str]:
        return [self.media_id(it) for it in self.media_list.selectedItems()]

    def align_script_dialog(self):
        if not self._need():
            return
        r = form_dialog(self, "Căn phụ đề theo kịch bản", [
            ("text", "Kịch bản (mỗi câu một dòng)", "text", ""),
            ("max_words", "Tối đa chữ mỗi câu phụ đề", "int", 10, (3, 30)),
        ], note="Phụ đề sẽ dùng đúng chữ trong kịch bản, thời gian theo giọng nói. Chưa có phụ đề thì tự chạy Whisper trước.")
        if r and r["text"]:
            self._run_slow("captions_align_script", r, "Đang căn phụ đề theo kịch bản…")

    def separate_media(self):
        mid = self._selected_media()
        if self._need() and mid:
            self._run_slow("audio_separate", {"media": mid}, "Đang tách giọng (lần đầu tải model ~300 MB)…")
        elif self.sess:
            QMessageBox.information(self, "Chọn media", "Chọn 1 video/âm thanh ở danh sách media trước.")

    def beats_info(self):
        if not self._need():
            return
        mid = self._selected_media()
        if mid and self.proj["media"][mid]["kind"] != "image":
            self._run_slow("analyze_beats", {"media": mid}, "Đang bắt nhịp…")
        else:
            self._run_slow("beat_markers", {"every": 4}, "Đang bắt nhịp nhạc nền…")

    def beat_markers_dialog(self):
        if not self._need():
            return
        r = form_dialog(self, "Mốc beat", [("every", "Mỗi N beat", "int", 1, (1, 16)),
                                           ("downbeats", "Chỉ phách mạnh", "bool", False)])
        if r is not None:
            self._run_slow("beat_markers", r, "Đang bắt nhịp…")

    def beat_montage_dialog(self):
        if not self._need():
            return
        meds = [m for m in self._selected_medias() if self.proj["media"][m]["kind"] != "audio"]
        musics = [m for m, v in self.proj["media"].items() if v["kind"] == "audio" or v.get("has_audio")]
        if not meds:
            QMessageBox.information(self, "Chọn media", "Giữ Ctrl và chọn nhiều video/ảnh ở danh sách media trước.")
            return
        if not musics:
            QMessageBox.information(self, "Thiếu nhạc", "Hãy nhập 1 file nhạc vào dự án trước.")
            return
        names = [f"{m} · {self.proj['media'][m]['name']}" for m in musics]
        r = form_dialog(self, f"Montage theo beat ({len(meds)} media)", [
            ("music", "Nhạc", "choice", names[0], names),
            ("pattern", "Số beat mỗi đoạn (lặp vòng)", "str", "4,2,2"),
            ("start_beat", "Bỏ qua bao nhiêu beat đầu (intro)", "int", 0, (0, 2000)),
            ("max_total", "Độ dài tối đa (s)", "float", 30, (2, 600, 1)),
            ("fit", "Khung", "choice", "cover", ["cover", "blur", "contain"]),
            ("order", "Thứ tự", "choice", "sequential", ["sequential", "shuffle"]),
            ("clear", "Xóa V1 trước", "bool", True),
        ], note="Ví dụ pattern: 4 = nhịp chậm · 2,2,1,1 = dồn dập · 1,1,0.5,0.5 = cao trào.")
        if r is None:
            return
        try:
            pat = [float(x) for x in r["pattern"].replace(" ", "").split(",") if x]
        except ValueError:
            QMessageBox.warning(self, "Lỗi", "Pattern phải là các số cách nhau bởi dấu phẩy")
            return
        args = {"media": meds, "music": r["music"].split(" · ")[0], "pattern": pat, "start_beat": r["start_beat"],
                "max_total": r["max_total"], "fit": r["fit"], "order": r["order"], "clear": r["clear"]}
        self._run_slow("beat_montage", args, "Đang bắt nhịp và dựng montage…")

    def beat_fx_dialog(self):
        if not self._need():
            return
        r = form_dialog(self, "Hiệu ứng theo beat", [
            ("kind", "Loại", "choice", "flash", ["flash", "zoom"]),
            ("every", "Mỗi N beat", "int", 4, (1, 32)),
            ("offset", "Lệch N beat", "int", 0, (0, 31)),
            ("amount", "Độ mạnh (flash 0-1, zoom 0.03-0.3)", "float", 0.6, (0.01, 1, 0.01)),
            ("downbeats", "Chỉ phách mạnh", "bool", False),
        ])
        if r is not None:
            if r["kind"] == "zoom" and r["amount"] > 0.3:
                r["amount"] = 0.08
            self._run_slow("beat_fx", r, "Đang thêm hiệu ứng theo beat…")

    def fx_dialog(self):
        if not self._need():
            return
        from .. import fxgen
        names = [f"{k} — {v}" for k, v in fxgen.KINDS.items()]
        r = form_dialog(self, "Hiệu ứng hạt / ánh sáng", [
            ("kind", "Loại", "choice", names[0], names),
            ("start", "Bắt đầu (s)", "float", round(self.timeline.playhead, 2), (0, 36000, 0.1)),
            ("duration", "Thời lượng (s, tối đa 60)", "float", 5.0, (0.5, 60, 0.5)),
            ("intensity", "Mật độ", "float", 1.0, (0.3, 3, 0.1)),
            ("speed", "Tốc độ", "float", 1.0, (0.3, 3, 0.1)),
            ("color", "Màu (#RRGGBB, trống = mặc định)", "color", ""),
        ])
        if r is not None:
            r["kind"] = r["kind"].split(" — ")[0]
            if not r["color"]:
                r.pop("color")
            self._run_slow("fx_add", r, "Đang tạo hiệu ứng…")

    def motion_dialog(self):
        if not self._need():
            return
        if not self.timeline.selected:
            QMessageBox.information(self, "Chọn clip", "Chọn 1 clip video/ảnh trên timeline trước.")
            return
        r = form_dialog(self, f"Máy quay chậm — {self.timeline.selected}", [
            ("mode", "Kiểu", "choice", "in", ["in", "out", "panL", "panR", "up", "down", "none"]),
            ("strength", "Độ mạnh", "float", 0.15, (0.03, 0.4, 0.01)),
            ("focus_x", "Điểm phóng ngang 0-1", "float", 0.5, (0, 1, 0.05)),
            ("focus_y", "Điểm phóng dọc 0-1", "float", 0.5, (0, 1, 0.05)),
        ], note="in = phóng vào · out = lùi ra · panL/panR = lia trái/phải · up/down = lia lên/xuống")
        if r is not None:
            self.run_cmd("clip_motion", {"clip": self.timeline.selected, **r})

    def sticker_dialog(self):
        if not self._need():
            return
        from .. import emoji as E
        names = sorted({k for k in E.NAMES})
        r = form_dialog(self, "Sticker / emoji", [
            ("emoji", "Emoji (dán emoji hoặc gõ tên: sốc, lửa, tiền, like, tiệc, mắt, sao…)", "str", "sốc"),
            ("path", "…hoặc ảnh PNG của bạn (đường dẫn, để trống nếu dùng emoji)", "str", ""),
            ("start", "Bắt đầu (s)", "float", round(self.timeline.playhead, 2), (0, 36000, 0.1)),
            ("duration", "Thời lượng (s)", "float", 2.5, (0.3, 60, 0.5)),
            ("anim", "Hiệu ứng", "choice", "pop", ["pop", "wiggle", "bounce", "float", "zoom", "slide", "fade", "none"]),
            ("size", "Bề rộng (0-1 khung)", "float", 0.22, (0.03, 1, 0.01)),
            ("x", "Tâm ngang 0-1", "float", 0.8, (0, 1, 0.02)),
            ("y", "Tâm dọc 0-1", "float", 0.3, (0, 1, 0.02)),
            ("sfx", "Âm thanh", "choice", "pop", ["pop", "bubble", "click", "whoosh_fast", "none"]),
        ], note="Tên có sẵn: " + ", ".join(names[:40]) + "…")
        if r is None:
            return
        if r["path"]:
            r.pop("emoji")
        else:
            r.pop("path")
        self._run_slow("sticker_add", r, "Đang thêm sticker…")

    def _selected_clip(self) -> dict | None:
        if not self.timeline.selected:
            QMessageBox.information(self, "Chọn clip", "Chọn 1 clip trên timeline trước.")
            return None
        return P.find_clip(self.proj, self.timeline.selected)[1]

    def matte_selected(self):
        c = self._need() and self._selected_clip()
        if c:
            self._run_slow("matte_create", {"media": c["media"]},
                           "Đang tách người bằng AI (GPU nếu có; video dài sẽ mất vài phút)…")

    def background_dialog(self):
        c = self._need() and self._selected_clip()
        if not c:
            return
        r = form_dialog(self, f"Thay nền — {c['id']}", [
            ("type", "Kiểu nền", "choice", "gradient", ["gradient", "color", "blur", "image", "none"]),
            ("color", "Màu 1", "color", "#6C3CF0"),
            ("color2", "Màu 2 (gradient)", "color", "#FF3CAC"),
            ("speed", "Gradient chạy màu (0 = đứng yên)", "float", 0.004, (0, 0.05, 0.002)),
            ("amount", "Độ mờ (blur)", "float", 30, (8, 60, 1)),
            ("image", "Ảnh nền (đường dẫn, kiểu image)", "str", ""),
        ], note="Lần đầu sẽ tự tách người (AI), video dài mất vài phút.")
        if r is None:
            return
        if not r["image"]:
            r.pop("image")
        self._run_slow("clip_background", {"clip": c["id"], **r}, "Đang tách người và thay nền…")

    def outline_dialog(self):
        c = self._need() and self._selected_clip()
        if not c:
            return
        r = form_dialog(self, f"Viền sáng quanh người — {c['id']}", [
            ("color", "Màu viền", "color", "#FFFFFF"), ("size", "Độ lan 4-30", "float", 10, (2, 40, 1)),
            ("off", "Tắt viền", "bool", False)])
        if r is not None:
            self._run_slow("clip_outline", {"clip": c["id"], **r}, "Đang tạo viền sáng…")

    def _behind_selected(self, behind: bool):
        c = self._need() and self._selected_clip()
        if c:
            self.run_cmd("set_behind", {"clip": c["id"], "behind": behind})

    def toggle_caption_behind(self):
        if self._need():
            cur = bool(self.proj["captions"]["style"].get("behind"))
            self.run_cmd("set_behind", {"clip": "captions", "behind": not cur})

    def rally_from_menu(self):
        mid = self._selected_media()
        if self._need() and mid:
            self.rally_dialog(mid)
        elif self.sess:
            QMessageBox.information(self, "Chọn media", "Chọn 1 video ở danh sách media bên trái trước.")

    # ================================================================ inspector
    def on_select(self, cid: str):
        self.selected = cid or None
        if not cid or not self.proj:
            if getattr(self, "text_ov", None) is not None and not self.text_ov.editing():
                self.text_ov.select(None)
            self.insp.setCurrentIndex(0)
            return
        _, c = P.find_clip(self.proj, cid)
        ov = getattr(self, "text_ov", None)
        if ov is not None:
            ov.select(cid if c.get("kind") in ("text", "mg", "text3d", "stk") else None)
            if c.get("kind") in ("text", "mg", "text3d", "stk") and cid in ov.visible_ids() and not self._pv_playing():
                if self.mon_stack.currentIndex() != 0:      # chọn chữ trên timeline -> hiện khung điều khiển
                    self.mon_stack.setCurrentIndex(0)
                ov.show()
                ov.raise_()
        if c.get("kind") == "stk":                            # sticker: chỉnh trực tiếp trên khung (không bảng)
            self.insp.setCurrentIndex(0)
            return
        if c.get("kind") == "text3d":
            if self.t3d_props is not None:
                st = self.proj["settings"]
                self.t3d_props.load(c, int(st["width"]), int(st["height"]),
                                    float(self.timeline.playhead) - float(c["start"]))
                self.insp.setCurrentIndex(self._t3d_page)
            return
        if c.get("kind") in ("text", "mg"):
            self._tb_loading = True                          # đổ số liệu, không phát lệnh
            self.t_text.setText(c["text"])
            self.t_start.setValue(float(c["start"]))
            self.t_dur.setValue(float(c["duration"]))
            sty = c.get("style") or {}
            self.t_size.setValue(int(sty.get("size") or (c.get("mg") or {}).get("size") or 72))
            self.t_pos.setCurrentText(sty.get("position") or "bottom")
            self.t_anim.setCurrentText(c.get("anim", "none"))
            self._tb_loading = False
            if hasattr(self, "_tb_box"):
                self._tb_box.setVisible(c.get("kind") == "text" or (c.get("mg") or {}).get("template")
                                        not in ("flash",))
                self._tb_rows_for(c.get("kind"))
                self._tb_load(c)
            self.insp.setCurrentIndex(2)
        else:
            m = self.proj["media"].get(c["media"], {})
            self.i_name.setText(f"{cid} — {m.get('name', '?')}")
            self.i_speed.setValue(float(c.get("speed", 1.0)))
            # clip hình đã tách tiếng: Âm lượng / Tắt tiếng là của clip tiếng liên kết (clip_set tự chuyển sang đó)
            snd = c
            if c.get("audio_detached"):
                try:
                    snd = P.find_clip(self.proj, c["audio_detached"])[1]
                except (KeyError, RuntimeError, ValueError) as e:
                    print(f"[KLACUT] Không thấy clip tiếng liên kết {c['audio_detached']}: {e}")
            self.i_vol.setValue(float(snd.get("volume", 1.0)))
            self.i_fit.setCurrentText(c.get("fit") or "cover")
            self.i_fx.setValue(int(float(c.get("focus_x", 0.5)) * 100))
            self.i_fy.setValue(int(float(c.get("focus_y", 0.5)) * 100))
            self.i_zoom.setValue(float(c.get("zoom", 1.0)))
            self.i_fi.setValue(float(c.get("fade_in", 0.0)))
            self.i_fo.setValue(float(c.get("fade_out", 0.0)))
            self.i_mute.setChecked(bool(snd.get("mute")))
            self.i_role.setCurrentText(c.get("role") or "main")
            kb = c.get("kenburns") or {}
            self.i_kb.setCurrentText(kb.get("mode", "none"))
            self.i_kbs.setValue(float(kb.get("strength", 0.15)))
            self.insp.setCurrentIndex(1)

    def apply_inspector(self):
        if not self.selected:
            return
        args = {"clip": self.selected, "speed": self.i_speed.value(), "volume": self.i_vol.value(),
                "fit": self.i_fit.currentText(), "focus_x": self.i_fx.value() / 100,
                "focus_y": self.i_fy.value() / 100, "zoom": self.i_zoom.value(),
                "fade_in": self.i_fi.value(), "fade_out": self.i_fo.value(),
                "mute": self.i_mute.isChecked(), "role": self.i_role.currentText()}
        ops = [{"cmd": "clip_set", "args": args}]
        mode = self.i_kb.currentText() if hasattr(self, "i_kb") else None
        if isinstance(mode, str) and mode in ("none", "in", "out", "panL", "panR", "up", "down") and self.proj:
            cur = (P.find_clip(self.proj, self.selected)[1].get("kenburns") or {})
            st = float(self.i_kbs.value())
            if mode != cur.get("mode", "none") or (mode != "none" and abs(st - float(cur.get("strength", 0.15))) > 1e-3):
                ops.append({"cmd": "clip_motion", "args": {"clip": self.selected, "mode": mode, "strength": st}})
        if len(ops) == 1:
            self.run_cmd("clip_set", args)
        else:
            self.run_batch(ops)

    def apply_text(self):
        if self.selected and self.proj and P.find_clip(self.proj, self.selected)[1].get("kind") == "mg":
            self.run_cmd("mg_set", {"clip": self.selected, "text": self.t_text.text(), "start": self.t_start.value(),
                                    "duration": self.t_dur.value()})
            return
        if self.selected:
            self.run_cmd("text_set", {"clip": self.selected, "text": self.t_text.text(), "start": self.t_start.value(),
                                      "duration": self.t_dur.value(), "size": self.t_size.value(),
                                      "position": self.t_pos.currentText(), "anim": self.t_anim.currentText()})

    def add_text(self):
        text, ok = QInputDialog.getText(self, "Thêm chữ", "Nội dung:")
        if ok and text.strip():
            self.run_cmd("text_add", {"text": text.strip(), "start": round(self.timeline.playhead, 2), "duration": 3.0,
                                      "position": "top", "size": 80, "anim": "pop"})

    # ================================================================ phu de & giong
    def refresh_caption_text(self):
        if getattr(self, "sub_panel", None) is not None:
            self.sub_panel.refresh()
        if self.proj and not self.cap_edit.hasFocus():
            from ..caption_cards import to_markup
            self.cap_edit.setPlainText(to_srt([dict(it, text=to_markup(it)) for it in self.proj["captions"]["items"]]))
        self._sync_caption_controls()

    def captions_generate(self):
        if not self.sess:
            return
        self.status_lbl.setText("Đang nhận dạng giọng nói (Whisper)… lần đầu sẽ tải model")
        self.run_async(lambda: self.sess.execute("captions_generate", {}, actor="user"), self._captions_generated)

    def _captions_generated(self, r, e) -> None:
        self.reload()
        if e:
            QMessageBox.warning(self, "Lỗi", str(e))
            self.status_lbl.setText("Tạo phụ đề lỗi")
            return
        res = r.get("result", r) if isinstance(r, dict) else {}
        if isinstance(res, dict) and res.get("warning"):
            QMessageBox.information(self, "Phụ đề", res["warning"])
            self.status_lbl.setText("Chưa tạo được phụ đề")
            return
        if isinstance(res, dict) and "items" in res:
            self.status_lbl.setText(f"Đã tạo {res['items']} câu phụ đề ({res.get('words', 0)} từ, nguồn: "
                                    f"{res.get('source', 'video')})")
        self._ai_cards_bg()

    def captions_import(self):
        p, _ = QFileDialog.getOpenFileName(self, "Chọn file SRT", "", "SRT (*.srt)")
        if p:
            self.run_cmd("captions_import_srt", {"path": p})

    def captions_export(self):
        p, _ = QFileDialog.getSaveFileName(self, "Lưu SRT", "", "SRT (*.srt)")
        if p:
            self.run_cmd("captions_export_srt", {"out": p})

    def captions_apply_text(self):
        if not self.proj:
            return
        from ..caption_cards import parse_markup
        old = self.proj["captions"]["items"]
        items = []
        for it in parse_srt(self.cap_edit.toPlainText()):
            it["text"], spec = parse_markup(it["text"])      # " / " ngắt thẻ, *chữ chính* (chữ 2 tầng)
            keep = next((o for o in old if abs(o["start"] - it["start"]) < 0.01 and abs(o["end"] - it["end"]) < 0.01
                         and o["text"] == it["text"]), None)
            it["words"] = keep.get("words", []) if keep else []
            if spec:
                it["cards"] = spec
            items.append(it)
        self.run_cmd("captions_set", {"items": items})

    def captions_keyword_tiers(self):
        if not self.proj or not self.proj["captions"]["items"]:
            QMessageBox.information(self, "Phụ đề", "Chưa có phụ đề — tạo phụ đề trước.")
            return
        from .caption_keyword_dialog import CaptionKeywordDialog
        dlg = CaptionKeywordDialog(self)
        dlg.exec()

    def captions_edit_rows(self):
        if not self.proj or not self.proj["captions"]["items"]:
            QMessageBox.information(self, "Phụ đề", "Chưa có phụ đề — tạo phụ đề trước.")
            return
        from .caption_card_editor import CaptionCardEditor
        dlg = CaptionCardEditor(self)
        dlg.exec()

    def pick_highlight(self):
        self._pick_color_btn(self.c_hi, "Màu chữ chính / từ đang đọc")

    @staticmethod
    def _paint_color_btn(b) -> None:
        c = QColor(b.text())
        if c.isValid() and hasattr(b, "setStyleSheet"):
            fg = "#000000" if c.lightness() > 140 else "#FFFFFF"
            b.setStyleSheet(f"background:{c.name()}; color:{fg}; font-weight:600;")

    def _pick_color_btn(self, b, title: str) -> None:
        c = QColorDialog.getColor(QColor(b.text()), self, title)
        if c.isValid():
            b.setText(c.name().upper())
            self._paint_color_btn(b)

    def captions_apply_preset(self):
        key = self.c_preset.currentData()
        if key:
            self._apply_caption_preset(key)

    def _apply_caption_preset(self, key: str) -> None:
        self.run_cmd("captions_preset", {"name": key})
        self._ai_cards_bg()                       # mẫu chữ 2 tầng: AI chia thẻ các câu chưa chia (chạy nền)

    def captions_ai_cards(self):
        if not self.proj or not self.proj["captions"]["items"]:
            QMessageBox.information(self, "Phụ đề", "Chưa có phụ đề — tạo phụ đề trước.")
            return
        self._ai_cards_bg(force=True)

    def _ai_cards_bg(self, force: bool = False) -> None:
        """AI chia thẻ + chọn chữ chính theo nghĩa câu, chạy NỀN trên bản sao phụ đề (không khóa dự án khi chờ mạng).
        Xong mới ghi vào dự án (1 bước Hoàn tác); phụ đề bị sửa trong lúc chờ thì không ghi đè."""
        from ..caption_ai import compute, pending
        if not self.proj or getattr(self, "_ai_busy", False):
            return
        only = None if force else pending(self.proj)
        if not force and not only:
            return
        items = P.deep(self.proj["captions"]["items"])
        snap = [(i["start"], i["end"], i["text"]) for i in items]
        self._ai_busy = True
        self.status_lbl.setText("AI đang chia thẻ phụ đề + chọn chữ chính (chạy nền, có thể mất 20–90 giây)…")

        def done(r, e):
            self._ai_busy = False
            if e:
                msg = f"AI chia thẻ chưa chạy được — đang dùng cách chia tự động. Lỗi: {e}"
                self.status_lbl.setText(msg[:300])
                if force:
                    QMessageBox.warning(self, "AI chia thẻ", msg[:1200])
                return
            new, st = r
            if not self.proj or [(i["start"], i["end"], i["text"]) for i in self.proj["captions"]["items"]] != snap:
                self.status_lbl.setText("Phụ đề vừa thay đổi trong lúc AI chạy — bấm \"AI chia thẻ lại\" để chạy lại.")
                return
            if st.get("ok"):
                self.run_cmd("captions_set", {"items": new})
            self.status_lbl.setText(f"AI đã chia thẻ {st.get('ok', 0)}/{st.get('total', 0)} câu"
                                    f" ({st.get('provider')} {st.get('model')})"
                                    + (f", {st['rejected']} câu AI sửa chữ nên giữ cách tự động" if st.get("rejected") else ""))
        self.run_async(lambda: compute(items, only), done)

    def _sync_caption_controls(self) -> None:
        """Ô chỉnh kiểu phụ đề hiện đúng kiểu đang dùng của dự án (không gửi lệnh)."""
        if not self.proj or not hasattr(self, "c_posy"):
            return
        st = self.proj["captions"]["style"]
        widgets = (self.c_preset, self.c_size, self.c_words, self.c_posy, self.c_posx, self.c_anim, self.c_font,
                   self.c_mode, self.c_hi, self.c_sub, self.c_glow)
        if not all(isinstance(w, QWidget) for w in widgets):
            return                                   # (kiểm thử thay ô bằng đối tượng giả)
        for w in widgets:
            w.blockSignals(True)
        try:
            i = self.c_mode.findText(st.get("mode", "word"))
            if i >= 0:
                self.c_mode.setCurrentIndex(i)
            self.c_size.setValue(int(st.get("size", 66)))
            self.c_words.setValue(int(st.get("max_words", 4)))
            if st.get("pos_y") is not None:
                self.c_posy.setValue(int(round(float(st["pos_y"]) * 100)))
            self.c_posx.setValue(int(round(float(st.get("pos_x", 0.5)) * 100)))
            for combo, val in ((self.c_anim, st.get("anim")), (self.c_font, st.get("font"))):
                i = combo.findData(val)
                if i >= 0:
                    combo.setCurrentIndex(i)
            from ..subtitles import CAPTION_PRESETS
            for k, pr in CAPTION_PRESETS.items():
                if all(st.get(x) == pr.get(x) for x in ("effect", "anim", "highlight", "font")):
                    i = self.c_preset.findData(k)
                    if i >= 0:
                        self.c_preset.setCurrentIndex(i)
                    break
        finally:
            for w in widgets:
                w.blockSignals(False)
        for b, key, d in ((self.c_hi, "highlight", "#FFD400"), (self.c_sub, "color", "#FFFFFF"),
                          (self.c_glow, "glow_color", st.get("highlight") or "#3FD0FF")):
            b.setText(str(st.get(key) or d).upper())
            self._paint_color_btn(b)

    def captions_style(self):
        args = {"mode": self.c_mode.currentText(), "size": self.c_size.value(),
                "max_words": self.c_words.value(), "highlight": self.c_hi.text()}
        if hasattr(self, "c_posy"):
            args.update(pos_y=self.c_posy.value() / 100.0, pos_x=self.c_posx.value() / 100.0,
                        color=self.c_sub.text(), glow_color=self.c_glow.text())
            if self.c_anim.currentData():
                args["anim"] = self.c_anim.currentData()
            if self.c_font.currentData():
                args["font"] = self.c_font.currentData()
        else:
            args["margin_v"] = self.c_margin.value()
        self.run_cmd("captions_style", args)

    def add_tts(self):
        self._tts_run(self.tts_text.toPlainText().strip(), self.tts_voice.currentText())

    def _sub_background(self, t: float, done) -> None:
        """Ảnh nền xem trước của tab phụ đề: khung hình thật tại t, KHÔNG kèm phụ đề (chữ do Qt vẽ lại tức thời)."""
        if not self.proj or not self.sess or (QApplication.platformName() == "offscreen"
                                               and not os.environ.get("KLACUT_STILL_OFFSCREEN")):
            return done(None)
        import tempfile
        from .. import preview as PV
        proj = P.deep(self.proj)
        proj["captions"]["items"] = []
        out = Path(tempfile.gettempdir()) / f"klacut_subbg_{os.getpid()}.png"

        def cb(r, e):
            from PySide6.QtGui import QPixmap
            pm = QPixmap(r["path"]) if (r and not e) else None
            done(pm if pm is not None and not pm.isNull() else None)
        self.run_async(lambda: PV.render_still(proj, float(t), out), cb)

    def _tts_run(self, text: str, voice: str):
        text = (text or "").strip()
        if not text or not self.sess:
            return
        args = {"text": text, "voice": voice, "start": round(self.timeline.playhead, 2)}
        self.status_lbl.setText("Đang tạo giọng đọc…")
        self.run_async(lambda: self.sess.execute("tts_add", args, actor="user"),
                       lambda r, e: (QMessageBox.warning(self, "Lỗi", str(e)) if e else None, self.reload(),
                                     None if e else self._ai_cards_bg()))

    # ================================================================ xem truoc
    # ---------------------------------------------------------------- ảnh xem trước tại đầu phát
    def schedule_still(self):
        if getattr(self, "_still_timer", None) is not None and self.proj:
            self._still_timer.start()

    def _draft_showing(self) -> bool:
        """Màn hình đang hiện khung của bản xem trước KHỚP timeline hiện tại tại đầu phát -> không cần ảnh tĩnh."""
        if self._text_mode(self.timeline.playhead) and not self._pv_playing():
            return False                            # chỉnh chữ trực tiếp: dùng ảnh khung (có lớp chỉnh sửa phủ lên)
        return bool(self.player and self._pv_covers(self.timeline.playhead) and self.mon_stack.currentIndex() == 1)

    def update_still(self):
        """Khung hình tại đầu phát dựng bằng chính bộ dựng xuất video (đúng lớp, con mắt, alpha) — chạy nền."""
        if not self.proj or not self.sess or self._draft_showing():
            return
        if (QApplication.platformName() == "offscreen" and not os.environ.get("KLACUT_STILL_OFFSCREEN")) \
                or not self.isVisible():
            return                                  # không có màn hình (chạy kiểm thử) -> không dựng ảnh xem trước
        if self._still_busy:
            self._still_again = True
            return
        import tempfile
        from .. import preview as PV
        self._still_busy = True
        proj = P.deep(self.proj)
        ex = self.text_ov.live_ids() if getattr(self, "text_ov", None) is not None else set()
        if ex:                                      # chữ đang sửa trực tiếp do lớp phủ vẽ -> ảnh khung không có chữ đó
            for tr in proj["tracks"]:
                tr["clips"] = [c for c in tr["clips"] if c["id"] not in ex]
        self._still_excluded = set(ex)
        t = float(self.timeline.playhead)
        out = Path(tempfile.gettempdir()) / f"klacut_still_{os.getpid()}.png"
        self.run_async(lambda: PV.render_still(proj, t, out), self._still_done)

    def _still_done(self, r, e):
        self._still_busy = False
        if self._still_again:
            self._still_again = False
            self._still_timer.start()
        if e or not r or self._draft_showing():
            if e:
                print(f"[klacut] xem trước khung: {e}", file=sys.stderr)
            return
        from PySide6.QtGui import QPixmap
        pm = QPixmap(r["path"])
        if pm.isNull():
            return
        ph = self.mon_ph
        size = ph.size()
        ph.setPixmap(pm.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        ph.setToolTip(f"Khung tại {fmt_time(r['t'])} (dựng nhanh, đúng lớp/ẩn track). F5 = bản nháp đầy đủ có tiếng.")
        if getattr(self, "text_ov", None) is not None:
            self.text_ov.still_ready(set(self._still_excluded))
        if self.mon_stack.currentIndex() != 0:
            self.mon_stack.setCurrentIndex(0)

    def _build_align_button(self) -> QToolButton:
        """Nút Căn chỉnh trên khung Chương trình: Hít nam châm (Snap) + Safe Zone TikTok / Shorts / Reels.
        Chỉ hiện khi chỉnh — không bao giờ vào video xuất."""
        from . import text_geom as G
        b = QToolButton()
        b.setIcon(icon("magnet"))
        b.setToolTip("Căn chỉnh: hít nam châm, Safe Zone TikTok / YouTube Shorts / Reels")
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(b)
        ov = self.text_ov
        a = m.addAction("Hít nam châm (Snap) — giữ Ctrl khi kéo để tạm tắt")
        a.setCheckable(True)
        a.setChecked(ov.snap_on)
        a.toggled.connect(ov.set_snap)
        self.act_snap = a
        m.addSeparator()
        sz = m.addMenu("Safe Zone (vùng giao diện nền tảng che)")
        grp = QActionGroup(sz)
        self.act_safe = {}
        for key, lab in [(None, "Tắt")] + [(k, v[0]) for k, v in G.SAFE_ZONES.items()]:
            x = sz.addAction(lab)
            x.setCheckable(True)
            x.setChecked(ov.safe_zone == key)
            grp.addAction(x)
            x.triggered.connect(lambda _=False, key=key: self.set_safe_zone(key))
            self.act_safe[key] = x
        b.setMenu(m)
        return b

    def set_safe_zone(self, key):
        self.text_ov.set_safe_zone(key)
        if key and self.player is not None and not self._pv_playing():
            if self.mon_stack.currentIndex() != 0:            # Safe Zone vẽ trên ảnh khung (lớp chỉnh sửa)
                self.mon_stack.setCurrentIndex(0)
            self.schedule_still()
        self.statusBar().showMessage(f"Safe Zone: {'tắt' if not key else key} — chỉ để căn chỉnh, không vào video xuất",
                                     5000)

    # ================================================================ chữ trực tiếp trên khung Chương trình
    def _wire_text_overlay(self):
        ov = getattr(self, "text_ov", None)
        if ov is None:
            return
        ov.selectClip.connect(self._ov_select)
        ov.commitStyle.connect(lambda cid, st: self.run_cmd("text_set", {"clip": cid, **st}))
        ov.commitText.connect(lambda cid, txt: self.run_cmd("text_set", {"clip": cid, "text": txt}))
        ov.createText.connect(self._ov_create)
        ov.commitMg.connect(lambda cid, a: self.run_cmd("mg_set", {"clip": cid, **a}))
        ov.commitT3d.connect(lambda cid, a: self.run_cmd("text3d_set", {"clip": cid, **a, "at": self._t3d_at(cid)}))
        ov.needLayer.connect(self._ov_need_layer)
        ov.deleteClip.connect(lambda cid: self.run_cmd("clip_delete", {"clip": cid}))
        ov.duplicateClip.connect(self._ov_duplicate)
        ov.orderClip.connect(lambda cid, to: self.run_cmd("text_order", {"clip": cid, "to": to}))
        ov.live.connect(self._ov_live)
        ov.liveChanged.connect(self.schedule_still)
        if self.player is not None:
            self.player.playbackStateChanged.connect(lambda *_: self._ov_play_state())

    def _text_mode(self, t: float) -> bool:
        """Đang dừng và có chữ để chỉnh tại đầu phát (hoặc đang chờ đặt chữ mới) -> dùng ảnh khung + lớp chỉnh sửa."""
        ov = getattr(self, "text_ov", None)
        if ov is None or not self.proj:
            return False
        return bool(ov.place is not None or ov.editing() or ov.visible_ids() or ov.safe_zone)

    def _ov_play_state(self):
        ov = self.text_ov
        playing = self._pv_playing()
        ov.setVisible(not playing)                  # đang phát: ẩn khung điều khiển (giống CapCut)
        if not playing and self._text_mode(self.timeline.playhead):
            if self.mon_stack.currentIndex() != 0:
                self.mon_stack.setCurrentIndex(0)
            self.schedule_still()

    def _ov_select(self, cid: str):
        if cid:
            self.timeline.set_selection([cid], cid)
        else:
            self.timeline.set_selection([], None)
        self.on_select(cid)

    def _ov_live(self, cid: str, st: dict):
        """Đang kéo trên khung: bảng Thuộc tính cập nhật ngay (chưa ghi dự án)."""
        if cid and cid == self.selected and hasattr(self, "tb_fields"):
            self._tb_show(st)

    def text_preset(self, key: str) -> dict:
        from .. import textbox as TB
        base = {"size": 72, "color": "#FFFFFF", "outline": 5, "outline_color": "#000000"}
        return {**base, **TB.PRESETS.get(key, {})}

    def _ov_need_layer(self, cid: str):
        """Dựng nền ảnh RGBA của 1 mẫu đồ họa (libass, ~0,3 s) để kéo / xoay / phóng to theo thời gian thực."""
        from .. import mglayer
        if not self.proj:
            return
        proj, t = P.deep(self.proj), float(self.timeline.playhead)

        def done(r, e):
            if e:
                print(f"[KLACUT] Không dựng được ảnh mẫu {cid}: {e}", file=sys.stderr)
                self.text_ov._wanted.discard(cid)
                return
            self.text_ov.set_layer(cid, r)
        self.run_async(lambda: mglayer.render(proj, cid, t, 0.5), done)

    MG_SAMPLE = {"lower_third": {"text": "Tên của bạn", "text2": "Chức danh"}, "title_pop": {"text": "TIÊU ĐỀ"},
                 "callout": {"text": "Chi tiết"}, "price_tag": {"text": "299K", "text2": "399K"},
                 "rating": {"text": "Chất liệu", "value": 4.5}, "bullets": {"text": "Ưu điểm", "text2": "Ý 1|Ý 2|Ý 3"},
                 "badge": {"text": "HOT"}, "highlight_box": {"text": "Nhấn", "w": 0.4, "h": 0.2},
                 "arrow": {}, "kinetic": {"text": "Chữ động nảy"}, "glitch": {"text": "GLITCH"},
                 "typewriter": {"text": "Gõ chữ từng ký tự"}, "logo_reveal": {"text": "THƯƠNG HIỆU", "text2": "slogan"},
                 "chapter": {"text": "Tên chương", "text2": "01"}, "scribble": {"shape": "circle", "w": 0.4, "h": 0.2},
                 "counter": {"text": "0", "text2": "1.250"}, "editorial": {"text": "Tiêu đề | _chú thích_ | *nhấn*"},
                 "explainer": {"text": "Tiêu đề slide"}, "bignum": {"text": "-7%"},
                 "data_table": {"text": "Giá trị"}, "icon": {"icon": "money", "text": "VAT"}}
    MG_NO_PLACE = ("flash", "progress_bar", "hud_frame")     # mẫu phủ cả khung: thêm tại đầu phát như cũ

    def arm_mg_place(self, key: str):
        if not self._need():
            return
        if self.player and self._pv_playing():
            self.player.pause()
        self.text_ov.arm_place({"__mg": key})
        self.text_ov.show()
        self.text_ov.raise_()
        self.text_ov.setFocus()
        if self.mon_stack.currentIndex() != 0:
            self.mon_stack.setCurrentIndex(0)
        self.schedule_still()
        self.statusBar().showMessage("Nhấp vào khung Chương trình để đặt mẫu, hoặc giữ chuột kéo để đặt theo vùng "
                                     "(Esc: hủy)", 8000)

    def _ov_create_mg(self, key: str, args: dict):
        """Đặt mẫu tại điểm nhấp (tâm khối = điểm nhấp); kéo vùng -> mẫu vừa đúng bề rộng vùng (mẫu có vùng: đặt
        đúng vùng). 1 lệnh mg_add = 1 bước Hoàn tác; xong mở ô sửa chữ ngay."""
        from .. import mg_transform as MT
        from .. import mglayer
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        t = round(float(self.timeline.playhead), 3)
        spec = dict(self.MG_SAMPLE.get(key, {"text": "Nội dung"}))
        x, y = float(args["x"]) * W, float(args["y"]) * H
        if key in MT.EDGE_TEMPLATES:
            spec.update(x=args["x"], y=args["y"])
            if args.get("w"):
                spec.update(w=args["w"], h=max(0.02, args.get("h") or spec.get("h", 0.2)))
        else:
            from .. import motion
            dur = motion.TEMPLATES[key][1]
            q = P.deep(self.proj)
            tmp = {"id": "__tmp_mg", "kind": "mg", "text": spec.get("text") or key, "start": t, "duration": dur,
                   "mg": dict(spec, template=key)}
            next(tr for tr in q["tracks"] if tr["kind"] == "text")["clips"].append(tmp)
            try:
                L = mglayer.render(q, "__tmp_mg", t + 1.0, 0.5)
            except Exception as e:
                L = None
                print(f"[KLACUT] Không đo được mẫu {key}: {e}", file=sys.stderr)
            if L and L.get("bbox"):
                x0, y0, x1, y1 = L["bbox"]
                k = 1.0
                if args.get("w"):
                    k = max(0.2, min(5.0, float(args["w"]) * W / max(x1 - x0, 1.0)))
                tf = MT.solve_offset(W, H, ((x0 + x1) / 2, (y0 + y1) / 2), (x, y), k, 0.0)
                spec.update(tf_x=tf["x"], tf_y=tf["y"], tf_k=tf["k"])
        items = spec.pop("items", None)
        r = self.run_cmd("mg_add", {"template": key, "start": t, **spec, **({"items": items} if items else {})})
        if not r:
            return
        cid = r["id"]
        self.timeline.set_selection([cid], cid)
        self.on_select(cid)
        self.text_ov.set_time(self.timeline.playhead)
        self.text_ov.select(cid)
        if spec.get("text"):
            QTimer.singleShot(400, lambda: self.text_ov.start_edit(cid, select_all=True))

    def _ov_create(self, args: dict):
        from .text_overlay import PLACEHOLDER
        if not self._need():
            return
        if args.get("__mg"):
            key = args.pop("__mg")
            self._ov_create_mg(key, args)
            return
        if args.get("__t3d"):
            key = args.pop("__t3d")
            self._ov_create_t3d(key, args)
            return
        if args.get("__stk"):
            key = args.pop("__stk")
            self._ov_create_stk(key, args)
            return
        a = {k: v for k, v in args.items() if v is not None}
        a.setdefault("size", 72)
        r = self.run_cmd("text_add", {"text": PLACEHOLDER, "start": round(float(self.timeline.playhead), 3),
                                      "duration": 3.0, **a})
        if not r:
            return
        cid = r["id"]
        self.timeline.set_selection([cid], cid)
        self.on_select(cid)
        self.text_ov.set_time(self.timeline.playhead)
        self.text_ov.select(cid)
        self.text_ov.start_edit(cid, select_all=True)

    def _ov_create_stk(self, key: str, args: dict):
        """Đặt sticker tại điểm nhấp (hoặc vừa vùng kéo) ở đầu phát; xong chọn để kéo / co giãn ngay."""
        H = int(self.proj["settings"]["height"])
        W = int(self.proj["settings"]["width"])
        h = 0.16
        if args.get("w"):
            from PIL import Image
            from .. import stickers as SK
            with Image.open(SK.path(key)) as im:
                ar = im.width / max(1, im.height)
            h = max(0.02, min(float(args.get("h") or 1.0), float(args["w"]) * W / ar / H))
        r = self.run_cmd("sticker_place", {"sticker": key, "start": round(float(self.timeline.playhead), 3),
                                           "x": args.get("x", 0.5), "y": args.get("y", 0.5), "h": h})
        if not r:
            return
        cid = r["id"]
        self.timeline.set_selection([cid], cid)
        self.on_select(cid)
        self.text_ov.set_time(self.timeline.playhead)
        self.text_ov.select(cid)
        self.text_ov.setFocus()

    def arm_t3d_place(self, key: str, sticker: bool = False):
        """Chọn mẫu chữ 3D -> con trỏ đặt chữ trên khung Chương trình: nhấp = đặt tại điểm, kéo = vùng chữ (Esc hủy)."""
        if not self._need():
            return
        if self.player and self._pv_playing():
            self.player.pause()
        self.text_ov.arm_place({("__stk" if sticker else "__t3d"): key})
        self.text_ov.show()
        self.text_ov.raise_()
        self.text_ov.setFocus()
        if self.mon_stack.currentIndex() != 0:
            self.mon_stack.setCurrentIndex(0)
        self.schedule_still()
        self.statusBar().showMessage("Nhấp vào khung Chương trình để đặt chữ 3D, hoặc giữ chuột kéo vùng chữ (Esc: hủy)",
                                     8000)

    def _ov_create_t3d(self, key: str, args: dict):
        """Tạo chữ 3D tại điểm nhấp (hoặc vừa vùng kéo) ở đầu phát; xong chọn và mở ô sửa nội dung ngay."""
        from .. import text3d_clip as TC
        from .. import text3d_presets as PR
        from ..text3d import DEFAULTS, merge
        W, H = int(self.proj["settings"]["width"]), int(self.proj["settings"]["height"])
        preset = key[3:] if str(key).startswith("my:") else key
        text = "200K"
        h = 0.09
        if args.get("w"):
            try:
                mine = TC.load_my_presets()
                prm = merge(DEFAULTS, mine[preset]) if preset in mine else PR.resolve(preset)
                prm["text"] = text
                tmp = TC.new_clip("__t3d", prm, 0, 1, h=h)
                img = TC.base_image(tmp, W, H)
                k = min(float(args["w"]) * W / max(1, img.width), max(float(args.get("h") or 0), 0.02) * H / max(1, img.height))
                h = max(0.01, min(1.0, h * k))
            except Exception as e:  # noqa: BLE001
                print(f"[KLACUT] Không đo được chữ 3D: {e}", file=sys.stderr)
        r = self.run_cmd("text3d_add", {"text": text, "preset": preset, "start": round(float(self.timeline.playhead), 3),
                                        "duration": 3.0, "x": args.get("x", 0.5), "y": args.get("y", 0.5), "h": h})
        if not r:
            return
        cid = r["id"]
        self.timeline.set_selection([cid], cid)
        self.on_select(cid)
        self.text_ov.set_time(self.timeline.playhead)
        self.text_ov.select(cid)
        self.text_ov.start_edit(cid, select_all=True)

    def _t3d_at(self, cid: str | None = None) -> float | None:
        """Đầu phát tính từ đầu clip chữ 3D (để chỉnh thuộc tính đang có keyframe = đặt keyframe tại đây)."""
        cid = cid or self.selected
        if not cid or not self.proj:
            return None
        try:
            _t, c = P.find_clip(self.proj, cid)
        except (KeyError, RuntimeError, ValueError):
            return None
        return round(max(0.0, float(self.timeline.playhead) - float(c["start"])), 4)

    def _t3d_props_follow(self, t: float) -> None:
        """Bảng thuộc tính chữ 3D hiện giá trị TẠI ĐẦU PHÁT (chữ có keyframe)."""
        pr = getattr(self, "t3d_props", None)
        if pr is None or not self.selected or not self.proj or self.insp.currentIndex() != self._t3d_page:
            return
        try:
            _t, c = P.find_clip(self.proj, self.selected)
        except (KeyError, RuntimeError, ValueError):
            return
        if c.get("kind") == "text3d":
            st = self.proj["settings"]
            pr.load(c, int(st["width"]), int(st["height"]), float(t) - float(c["start"]))

    def _t3d_save_preset(self, name: str):
        if not self.selected:
            return
        r = self.run_cmd("text3d_save_preset", {"clip": self.selected, "name": name})
        lib = getattr(getattr(self, "library", None), "text3d", None)
        if r and lib is not None:
            lib.reload()
            self.status_lbl.setText(f"Đã lưu \"{name}\" vào Mẫu của tôi")

    def _ov_duplicate(self, cid: str):
        _t, c = P.find_clip(self.proj, cid)
        if c.get("kind") == "stk":
            tf = dict(c.get("tf") or {})
            r = self.run_cmd("sticker_place", {"sticker": c["stk"], "start": c["start"], "duration": c["duration"],
                                               **{k: (min(1.0, float(v) + 0.03) if k in ("x", "y") else v)
                                                  for k, v in tf.items() if k in ("x", "y", "h", "sx", "sy", "rot", "opacity")}})
            if r:
                self.timeline.set_selection([r["id"]], r["id"])
                self.on_select(r["id"])
            return
        if c.get("kind") == "text3d":
            tf = dict(c.get("tf") or {})
            tf["x"] = min(1.0, float(tf.get("x", 0.5)) + 0.03)
            tf["y"] = min(1.0, float(tf.get("y", 0.5)) + 0.03)
            r = self.run_cmd("text3d_add", {"text": c["t3d"]["text"], "preset": c["t3d"].get("preset") or "t01",
                                            "params": c["t3d"], "start": c["start"], "duration": c["duration"],
                                            **{k: v for k, v in tf.items() if k in ("x", "y", "h", "sx", "sy", "rot", "opacity")}})
            if r:
                self.timeline.set_selection([r["id"]], r["id"])
                self.on_select(r["id"])
            return
        if c.get("kind") == "mg":
            from .. import mg_transform as MT
            spec = {k: v for k, v in (c.get("mg") or {}).items() if k not in ("tf", "z", "template")}
            tf = MT.tf_of(c.get("mg"))
            r = self.run_cmd("mg_add", {"template": c["mg"]["template"], "start": c["start"], "duration": c["duration"],
                                        **spec, "tf_x": tf["x"] + 0.03, "tf_y": tf["y"] + 0.03, "tf_k": tf["k"],
                                        "tf_rot": tf["rot"]})
            if r:
                self.timeline.set_selection([r["id"]], r["id"])
                self.on_select(r["id"])
            return
        sty = {k: v for k, v in (c.get("style") or {}).items() if v is not None}
        if sty.get("x") is not None:
            sty["x"] = min(1.0, float(sty["x"]) + 0.03)
            sty["y"] = min(1.0, float(sty["y"]) + 0.03)
        r = self.run_cmd("text_add", {"text": c["text"], "start": c["start"], "duration": c["duration"],
                                      "anim": c.get("anim", "none"), **sty})
        if r:
            self.timeline.set_selection([r["id"]], r["id"])
            self.on_select(r["id"])

    def arm_text_place(self, key: str):
        """Chọn mẫu chữ trong Thư viện -> nhấp / kéo trên khung Chương trình để đặt (Esc: hủy)."""
        if not self._need():
            return
        if self.player and self._pv_playing():
            self.player.pause()
        self.text_ov.arm_place(self.text_preset(key))
        self.text_ov.show()
        self.text_ov.raise_()
        self.text_ov.setFocus()
        if self.mon_stack.currentIndex() != 0:
            self.mon_stack.setCurrentIndex(0)
        self.schedule_still()
        self.statusBar().showMessage("Nhấp vào khung Chương trình để đặt chữ, hoặc giữ chuột kéo để vẽ vùng chữ "
                                     "(Esc: hủy)", 8000)

    def on_playhead(self, t: float):
        self.tc_lbl.setText(fmt_time(t))
        if not self.seek.isSliderDown():
            self.seek.setValue(int(t * 1000))
        self.pv.focus(t)                              # đoạn quanh đầu phát được dựng trước
        self._t3d_props_follow(t)
        if getattr(self, "text_ov", None) is not None:
            self.text_ov.set_time(t)
            if self._text_mode(t) and not self._pv_playing():
                if self.mon_stack.currentIndex() != 0:     # có chữ tại đầu phát: hiện ảnh khung để chỉnh trực tiếp
                    self.mon_stack.setCurrentIndex(0)
                self.schedule_still()
                return
        if self.player and self._pv_covers(t):
            if self._pv_seek is not None:             # file đang nạp: đổi luôn vị trí sẽ tua tới
                self._pv_seek = t - float(self.pv_src["offset"])
                return
            if not self._pv_playing():                # tua khi đang dừng: hiện đúng khung của bản xem trước
                self.player.setPosition(int((t - self.pv_src["offset"]) * 1000))
                if self.mon_stack.currentIndex() != 1:
                    self.mon_stack.setCurrentIndex(1)
            else:
                self.player.setPosition(int((t - self.pv_src["offset"]) * 1000))
            return
        if self._pv_playing() or self._want_play_at is not None or self._pv_intent:
            # tua tới chỗ chưa dựng trong lúc đang phát: dừng hình, ưu tiên dựng chỗ mới rồi phát tiếp từ đó
            if self.player:
                self.player.pause()
            self._want_play_at = t
            self.pv.request_play(t)
            self._pv_label()
        self.schedule_still()

    def on_player_pos(self, ms: int):
        tgt = getattr(self, "_pv_target_ms", None)
        if tgt is not None:
            self._pv_target_ms = None
            if abs(ms - tgt) > 300:                  # trình phát bỏ qua lệnh tua lúc vừa nạp -> tua lại
                self.player.setPosition(tgt)
                return
        if not self.pv_src or not self._pv_playing() or self._pv_seek is not None:
            return                                   # đang nạp file mới: vị trí còn là của file cũ -> bỏ qua
        t = float(self.pv_src["offset"]) + ms / 1000.0
        self.timeline.set_playhead(t)             # không phát lại tín hiệu -> không tua ngược trình phát
        self.tc_lbl.setText(fmt_time(t))
        if not self.seek.isSliderDown():
            self.seek.setValue(int(t * 1000))
        src = self.pv_src
        end = float(src["offset"]) + float(src["duration"])
        if not src.get("full") and end - t < 2.5 and not self._pv_ext_pending:
            self._pv_ext_pending = True               # sắp hết đoạn đang có: xin đoạn dài hơn để nối tiếp
            self.pv.request_play(t)

    def on_seek(self, ms: int):
        self.jump(ms / 1000.0)

    # ---------------------------------------------------------------- phát xem trước
    def _pv_playing(self) -> bool:
        return bool(self.player and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    @staticmethod
    def _covers(res: dict | None, t: float) -> bool:
        return bool(res) and float(res["offset"]) - 1e-3 <= t < float(res["offset"]) + float(res["duration"]) - 0.02

    def _pv_covers(self, t: float) -> bool:
        s = self.pv_src
        if not s or not self.proj or s.get("rev") != self.proj.get("revision"):
            return False
        return self._covers(s, t)

    def _pv_unload(self):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())          # nhả file (Windows khóa file đang mở)
        self.pv_src = None
        self._pv_resume = None
        self._pv_play = False
        self._want_play_at = None
        self.mon_stack.setCurrentIndex(0)

    def _pv_load(self, res: dict, t: float, play: bool):
        self._pv_intent = play
        self.pv_src = res
        self._pv_seek = max(0.0, t - float(res["offset"]))
        self._pv_play = play
        self.mon_stack.setCurrentIndex(1)
        self.player.setSource(QUrl.fromLocalFile(res["path"]))
        self._pv_label()

    def _on_media_status(self, st):
        S = QMediaPlayer.MediaStatus
        if st in (S.LoadedMedia, S.BufferedMedia) and self._pv_seek is not None:
            ms = int(self._pv_seek * 1000)
            self._pv_seek = None
            self.player.pause()                      # vào trạng thái dừng rồi mới tua: tua chắc chắn được áp dụng
            self.player.setPosition(ms)
            if self._pv_play:
                self._pv_play = False
                self._pv_target_ms = ms              # kiểm lại ở lần báo vị trí đầu tiên
                QTimer.singleShot(30, self.player.play)
        elif st == S.EndOfMedia and self.pv_src and (not self.pv_src.get("full")
                                                     or self.pv_src.get("rev") != (self.proj or {}).get("revision")):
            # hết đoạn đang có mà phần sau chưa dựng xong -> chờ rồi phát tiếp đúng chỗ
            t_end = float(self.pv_src["offset"]) + float(self.pv_src["duration"])
            if t_end < P.timeline_duration(self.proj or {"tracks": [], "captions": {"items": []}}) - 0.05:
                self._want_play_at = t_end
                self.pv.request_play(t_end)
                self._pv_label()

    # ---------------------------------------------------------------- chụp khung hình (Export Frame)
    def snapshot_active(self):
        """Ctrl+Alt+E (Ctrl+Shift+E đã là Sticker): chụp ở khung đang dùng (Nguồn hoặc Chương trình)."""
        if self._source_active() and self.source is not None:
            self.source.request_snapshot()
        else:
            self.snapshot_program()

    def snapshot_program(self):
        if not self.proj or not self.sess:
            return
        from .. import snapshot as SN
        proj = P.deep(self.proj)
        t = float(self.timeline.playhead)
        self.statusBar().showMessage(f"Đang chụp khung {fmt_time(t)} (đủ độ phân giải như video xuất)…", 15000)
        self.run_async(lambda: SN.program_frame(proj, t, self.sess.dir), self._snapshot_done)

    def on_source_snapshot(self, d: dict):
        if not self.proj or not self.sess:
            return
        m = self.proj["media"].get(d.get("media") or "")
        if not m:
            return
        from .. import snapshot as SN
        mm, t = dict(m), float(d.get("t", 0.0))
        self.statusBar().showMessage(f"Đang chụp khung nguồn {fmt_time(t)}…", 15000)
        self.run_async(lambda: SN.source_frame(mm, t, self.sess.dir), self._snapshot_done)

    def _snapshot_done(self, r, e):
        if e or not r:
            self.statusBar().showMessage(f"Chụp khung không được: {e}", 10000)
            return
        res = self.run_cmd("media_import", {"path": r["path"]})
        name = Path(r["path"]).name
        added = " · đã thêm vào Media" if res else ""
        self.statusBar().showMessage(f"Đã chụp khung → {FOLDER_SNAP}\\{name}{added}", 10000)
        self.last_snapshot = r["path"]

    def toggle_play(self):
        """Space / nút phát: khung đang mở là Nguồn -> phát nguồn; không thì phát timeline như cũ."""
        if self._source_active():
            self.source.toggle_play()
            return
        if self.source is not None:
            self.source.pause()
        if getattr(self, "mon_split", None) is not None:
            self._mon_tab("program")
        self._toggle_program()

    def _toggle_program(self):
        if not self.player or not self.proj:
            return
        if self._pv_playing() or self._want_play_at is not None or self._pv_intent:
            self.player.pause()
            self._want_play_at = None
            self._pv_intent = False
            self._pv_play = False
            self.pv.cancel_play()
            self._pv_label()
            return
        t = self.timeline.playhead
        if t >= P.timeline_duration(self.proj) - 0.05:
            t = 0.0
            self.timeline.set_playhead(0.0)
        self._play_from = t
        self._pv_intent = True
        if self._pv_covers(t):
            if self.player.mediaStatus() in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
                                             QMediaPlayer.MediaStatus.EndOfMedia):
                self.mon_stack.setCurrentIndex(1)
                self.player.setPosition(int((t - self.pv_src["offset"]) * 1000))
                ensure_default(self.audio_out)
                self.player.play()
            else:
                self._pv_load(self.pv_src, t, True)
            return
        if self.pv.is_current():
            self._pv_load(self.pv.current, t, True)
            return
        self._want_play_at = t                      # phát ngay khi đoạn tại đầu phát sẵn sàng
        self.pv.request_play(t)
        self._pv_label()

    def stop_play(self):
        if self.player:
            self.player.pause()
        self.pv.cancel_play()
        self._want_play_at = None
        self._pv_intent = False
        self._pv_play = False
        self._pv_resume = None
        self.jump(self._play_from)
        self._pv_label()

    def _set_pv_quality(self, q: str):
        self._pv_unload()
        self.pv.set_quality(q)
        self._pv_label()

    def _pv_progress(self, done: int, total: int, play_now: bool):
        self._pv_counts = (done, total)
        self._pv_label()

    def _pv_label(self):
        """Trạng thái xem trước luôn hiện rõ: đang cập nhật / đang chuẩn bị phát / đang phát bản cũ / sẵn sàng."""
        if not self.proj:
            return
        done, total = getattr(self, "_pv_counts", (0, 0))
        stale_playing = (self._pv_playing() and self.pv_src is not None
                         and self.pv_src.get("rev") != self.proj.get("revision"))
        color = "#F5A524"
        if stale_playing:
            text = f"Đang phát bản TRƯỚC khi sửa — đang cập nhật xem trước {done}/{total}"
        elif self._want_play_at is not None:
            text = f"Đang chuẩn bị phát tại {fmt_time(self._want_play_at)}… ({done}/{total})"
        elif self.pv.is_current():
            text, color = f"Xem trước sẵn sàng · {PV_LABEL(self.pv.quality)}", T.C["dim"]
        elif any(t["clips"] for t in self.proj["tracks"]) and self.pv.enabled:
            text = f"Đang cập nhật xem trước {done}/{total}" if total else "Đang cập nhật xem trước…"
        else:
            text, color = "", T.C["dim"]
        self.draft_lbl.setText(text)
        self.draft_lbl.setStyleSheet(f"color: {color};")

    def _pv_ready(self, res: dict, play_now: bool):
        self._pv_ext_pending = False
        if not self.player or not self.proj or res.get("rev") != self.proj.get("revision"):
            self._pv_label()
            return
        playing = self._pv_playing() or self._pv_intent     # đang phát hoặc đang nạp để phát
        if self._want_play_at is not None:
            t = self._want_play_at
            if self._covers(res, t):
                self._want_play_at = None
                self._pv_load(res, t, True)
            else:
                self.pv.request_play(t)
            self._pv_label()
            return
        t = self.timeline.playhead
        cur = self.pv_src
        if playing:
            stale = cur is None or cur.get("rev") != res["rev"]
            longer = cur is None or (float(res["offset"]) + float(res["duration"])
                                     > float(cur["offset"]) + float(cur["duration"]) + 0.05)
            if self._covers(res, t) and (stale or longer or (res.get("full") and not cur.get("full"))):
                self._pv_load(res, t, True)            # nối tiếp / thay bản cũ ngay tại vị trí đang phát
            elif not self._covers(res, t):
                self.pv.request_play(t)
            elif not res.get("full"):
                QTimer.singleShot(600, lambda: self._pv_ext_pending or not self._pv_playing() or (
                    setattr(self, "_pv_ext_pending", True) or self.pv.request_play(self.timeline.playhead)))
        elif self._covers(res, t) and (cur is None or cur.get("rev") != res["rev"] or res.get("full")):
            self._pv_load(res, t, False)               # đang dừng: nạp sẵn, tua là hiện khung ngay
        self._pv_label()

    def _pv_failed(self, msg: str):
        self.draft_lbl.setText("Dựng xem trước lỗi — xem chi tiết")
        self.draft_lbl.setToolTip(msg[-1500:])
        if self._want_play_at is not None:
            self._want_play_at = None
            QMessageBox.warning(self, "Xem trước", f"Không dựng được bản xem trước:\n\n{msg[-1200:]}")

    def build_draft(self):
        """F5: dựng lại (dùng bộ đệm theo đoạn) và phát từ đầu phát."""
        if not self.sess or not self.proj:
            return
        if getattr(self, "mon_split", None) is not None:
            self._mon_tab("program")
        if not any(t["clips"] for t in self.proj["tracks"]):
            self.statusBar().showMessage("Timeline đang trống", 3000)
            return
        if self._pv_playing():
            self.player.pause()
        self._play_from = self.timeline.playhead
        self._want_play_at = self.timeline.playhead
        self.pv.rebuild_now(play=True, t=self.timeline.playhead)
        self._pv_label()

    def on_progress(self, x: float):
        self.pbar.setValue(int(x * 100))

    # ================================================================ xuat
    def export_dialog(self):
        """Mốc 6: hộp thoại Xuất mở rộng (đa tỷ lệ / hàng loạt / preflight QC) -> hàng đợi xuất, kiểm tra file sau xuất."""
        if not self.sess or not self.proj:
            return
        default = str(self.sess.dir / "exports" / f"{self.proj['name']}.mp4")
        d = ExportDialog(self, default, proj=P.deep(self.proj), sess=self.sess)
        ok = d.exec()
        d.wait_idle(5)
        if not ok:
            return
        from .. import export_pro as X
        q = self._export_queue()
        added = []
        for j in d.jobs():
            try:
                added.append(q.add(j["cfg"], j["out"], proj=P.deep(self.proj)))
            except X.ExportError as e:
                QMessageBox.warning(self, "Xuất video", str(e))
        if not added:
            return
        self._export_pending = {j["id"] for j in added}
        q.start()
        self.open_export_queue()
        self.status_lbl.setText(f"Đang xuất {len(added)} file…")

    def _export_queue(self):
        from .. import export_pro as X
        q = getattr(self, "export_queue", None)
        if q is None or q.sess.dir != self.sess.dir:
            if q is not None and q.busy():
                QMessageBox.information(self, "Xuất video", "Hàng đợi của dự án trước vẫn đang chạy — chờ xong.")
                return q
            self.export_queue = q = X.ExportQueue(self.sess, on_update=self._on_export_job)
        return q

    def _on_export_job(self, job):                     # luồng xuất -> giao diện (qua tín hiệu)
        w = getattr(self, "export_win", None)
        if w is not None:
            w.hook(job)
        if job["status"] in ("done", "failed", "cancelled"):
            self.bridge.progress.emit(1.0)
            QTimer.singleShot(0, lambda j=dict(job): self._export_job_finished(j))
        else:
            self.bridge.progress.emit(float(job.get("progress") or 0))

    def _export_job_finished(self, job):
        pend = getattr(self, "_export_pending", set())
        pend.discard(job["id"])
        q = getattr(self, "export_queue", None)
        if pend or q is None:
            return
        self.pbar.setVisible(False)
        mine = [j for j in q.items if j["status"] in ("done", "failed", "cancelled")][-20:]
        ok = [j for j in mine if j["status"] == "done"]
        bad = [j for j in mine if j["status"] == "failed"]
        self.status_lbl.setText(f"Xuất xong {len(ok)} file" + (f", {len(bad)} lỗi" if bad else ""))
        if bad:
            QMessageBox.warning(self, "Xuất lỗi", "\n\n".join(f"{Path(j['out']).name}: {j.get('error')}" for j in bad[-5:]))
        elif ok:
            j = ok[-1]
            pr = (j.get("verify") or {}).get("probe") or {}
            r = QMessageBox.question(self, "Xuất xong", f"{j['out']}\n{pr.get('w')}x{pr.get('h')} · {pr.get('duration', 0):.2f}s · "
                                     f"{pr.get('size_mb')} MB · {j.get('encoder')} · {j.get('seconds')}s · "
                                     f"kiểm tra file: ĐẠT\n\nMở thư mục?")
            if r == QMessageBox.StandardButton.Yes:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(j["out"]).parent)))
        self.reload()

    def open_export_queue(self):
        from .export_ui import ExportQueueWindow
        q = self._export_queue()
        w = getattr(self, "export_win", None)
        if w is None or w.q is not q:
            self.export_win = w = ExportQueueWindow(self, q)
        w.refresh()
        w.show()
        w.raise_()
        self.pbar.setVisible(True)
        self.pbar.setValue(0)

    # ================================================================ Mốc 6: QC / phiên bản / khôi phục / dữ liệu
    def open_qc(self, report=None):
        from .qc_panel import QCWindow
        if not self.sess:
            QMessageBox.information(self, "Auto QC", "Mở dự án trước.")
            return
        w = getattr(self, "qc_win", None)
        if w is None:
            def jump(t, clip=None):
                self.jump(t)
                ids = {c["id"] for t in (self.proj or {}).get("tracks", []) for c in t["clips"]}
                if clip and clip in ids:
                    self.timeline.set_selection([clip], clip)
            self.qc_win = w = QCWindow(self, sess_fn=lambda: self.sess, on_jump=jump, title="Auto QC – Timeline")
        w.show()
        w.raise_()
        if report:
            w.show_report(report)
        else:
            w.run("static")

    def open_versions(self):
        from .m6_windows import VersionsWindow
        if not self.sess:
            QMessageBox.information(self, "Phiên bản", "Mở dự án trước.")
            return
        w = getattr(self, "versions_win", None)
        if w is None:
            self.versions_win = w = VersionsWindow(self)
        w.refresh()
        w.show()
        w.raise_()

    def open_data(self):
        from .m6_windows import DataDialog
        if not self.sess:
            QMessageBox.information(self, "Dữ liệu dự án", "Mở dự án trước.")
            return
        self.data_win = DataDialog(self)
        self.data_win.show()

    def check_recovery(self, manual: bool = False):
        """Mở dự án: phát hiện phiên làm việc chưa hoàn tất (chạy nền, chỉ đọc)."""
        if not self.sess:
            return
        sess = self.sess

        def done(rep, err):
            if err is not None or sess is not self.sess:
                if manual and err is not None:
                    QMessageBox.warning(self, "Khôi phục", str(err))
                return
            if not rep.get("needs_attention"):
                if manual:
                    QMessageBox.information(self, "Khôi phục", "Không có việc nào bị gián đoạn trong dự án này.")
                return
            if QApplication.platformName() == "offscreen" and not manual:
                print("[KLACUT] Khôi phục: có việc dở (chạy không giao diện — không hỏi)", file=sys.stderr)
                return
            from .m6_windows import RecoveryDialog
            dlg = RecoveryDialog(self, rep)
            dlg.exec()
            if dlg.choice is None:
                return
            from .. import recovery as R
            q = self._export_queue() if dlg.choice == "continue" and rep["exports_interrupted"] else None
            try:
                r = R.resolve(sess, dlg.choice, queue=q)
            except Exception as e:
                QMessageBox.warning(self, "Khôi phục", str(e))
                return
            if r.get("requeued"):
                self._export_pending = set(r["requeued"])
                q.start()
                self.open_export_queue()
            if getattr(self, "qe_panel", None) is not None and rep["qe_tasks_interrupted"]:
                self.qe_panel.set_project(sess.dir)
            if r.get("errors"):
                QMessageBox.warning(self, "Khôi phục", "\n".join(r["errors"]))
        from .. import recovery as R
        self.run_async(lambda: R.scan(sess.dir), done)

    def _autosave_version(self):
        """Phiên bản TỰ ĐỘNG định kỳ (chỉ khi dự án đã đổi; chạy nền, không khóa giao diện)."""
        if not self.sess or not self.proj:
            return
        rev = self.proj.get("revision")
        key = (str(self.sess.dir), rev)
        if getattr(self, "_auto_ver_key", None) == key:
            return
        if getattr(self, "_auto_ver_key", None) is None or self._auto_ver_key[0] != key[0]:
            self._auto_ver_key = key                   # mới mở dự án: chưa có thay đổi gì -> chưa lưu
            return
        self._auto_ver_key = key
        sess = self.sess
        from .. import versions as V
        self.run_async(lambda: V.save(sess, "Tự động lưu định kỳ", kind="auto", thumb=False),
                       lambda r, e: self.statusBar().showMessage(
                           f"Đã tự lưu phiên bản {r['id']}" if r else f"Tự lưu phiên bản lỗi: {e}", 4000))

    # ================================================================ agent
    def send_agent(self):
        text = self.chat_in.text().strip()
        if not text or not self.sess:
            return
        if self.agent_busy:
            self.statusBar().showMessage("Agent đang làm việc…", 2000)
            return
        self.chat_in.clear()
        self.on_agent_log("user", text)
        self.agent_busy = True
        self.b_send.setEnabled(False)

        def work():
            try:
                if self.agent is None:
                    from ..agent import Agent
                    from ..llm import LLM
                    self.agent = Agent(self.sess, LLM.from_config(),
                                       on_event=lambda k, d: self.bridge.log.emit(k, json.dumps(d, ensure_ascii=False)),
                                       approve=self.ask_approval)
                self.agent.cancelled = False
                self.agent.run(text)
            except Exception as e:
                self.bridge.log.emit("error", json.dumps({"text": str(e)}, ensure_ascii=False))
            finally:
                self.bridge.agentDone.emit()
        threading.Thread(target=work, daemon=True).start()

    def ask_approval(self, plan: str) -> str:   # chay trong thread agent
        self._approval_evt.clear()
        self.bridge.approval.emit(plan)
        self._approval_evt.wait()
        return self._approval_answer

    def show_approval(self, plan: str):
        d = ApprovalDialog(self, plan)
        d.exec()
        self._approval_answer = d.answer
        self._approval_evt.set()

    def stop_agent(self):
        if self.agent:
            self.agent.cancelled = True

    def on_agent_done(self):
        self.agent_busy = False
        self.b_send.setEnabled(True)
        self.reload()

    def on_agent_log(self, kind: str, payload: str):
        if kind == "user":
            self.chat.append(f"<p style='color:#93c5fd'><b>Bạn:</b> {html.escape(payload)}</p>")
            return
        try:
            d = json.loads(payload)
        except Exception:
            d = {"text": payload}
        if kind == "text":
            self.chat.append(f"<p><b>Agent:</b> {html.escape(d['text']).replace(chr(10), '<br>')}</p>")
        elif kind == "tool":
            a = json.dumps(d["args"], ensure_ascii=False)
            self.chat.append(f"<p style='color:#9aa0a6'>⚙ {html.escape(d['name'])} {html.escape(a[:140])}</p>")
        elif kind == "result":
            col = "#9aa0a6" if d["ok"] else "#f87171"
            self.chat.append(f"<p style='color:{col}'>   ↳ {html.escape(d['content'][:200])}</p>")
        elif kind == "error":
            self.chat.append(f"<p style='color:#f87171'><b>Lỗi:</b> {html.escape(d['text'])}</p>")

    def setup_codex(self):
        if not self.sess:
            return
        from ..cli import setup_codex
        try:
            r = setup_codex(str(self.sess.dir))
        except Exception as e:
            QMessageBox.warning(self, "Lỗi", str(e))
            return
        text_dialog(self, "Đã cài cho Codex", r)

    # ================================================================ khac
    def keyPressEvent(self, e):
        """Phím tắt 1 chữ (Space) chỉ chạy khi KHÔNG gõ chữ — tránh tranh phím với bộ gõ Unikey/EVKey (Telex: s, z…)."""
        fw = QApplication.focusWidget()
        typing = fw is not None and fw.inherits("QLineEdit") or (fw is not None and (
            fw.inherits("QPlainTextEdit") or fw.inherits("QTextEdit") or fw.inherits("QAbstractSpinBox")))
        if e.key() == Qt.Key.Key_Space and not e.modifiers() and not typing:
            self.toggle_play()
            return
        super().keyPressEvent(e)

    # ------------------------------------------------------------ KLACUT Quick Edit
    def open_quick_edit(self):
        """Mở Workspace Quick Edit trong chính cửa sổ (module riêng: lỗi không làm hỏng phần mềm cũ)."""
        if not self.sess:
            QMessageBox.information(self, "DỰNG NHANH", "Mở hoặc tạo dự án trước (Tệp → Mở / Dự án mới).")
            return
        if self.qe_panel is None:
            try:
                from .quickedit_panel import QuickEditPanel
                self.qe_panel = QuickEditPanel(self)
                self.central_stack.addWidget(self.qe_panel)
            except Exception as e:
                print(f"[KLACUT] Không mở được Quick Edit: {e}", file=sys.stderr)
                QMessageBox.warning(self, "DỰNG NHANH", f"Không mở được Quick Edit:\n{e}")
                return
        if self.qe_panel.project_dir != self.sess.dir:
            self.qe_panel.set_project(self.sess.dir)
        self.central_stack.setCurrentWidget(self.qe_panel)

    def qe_back(self):
        """Về Workspace dựng chính; Quick Edit giữ nguyên tiến độ (đã lưu)."""
        if self.qe_panel is not None and self.central_stack.currentWidget() is self.qe_panel:
            if self.qe_panel._save_timer.isActive():
                self.qe_panel._save_timer.stop()
                self.qe_panel.save_now()
        self.central_stack.setCurrentIndex(0)

    def _build_category_toolbar(self):
        bar = QToolBar('Danh mục dựng video')
        bar.setObjectName("catBar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setIconSize(QSize(22, 22))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)
        self.cat_bar = bar
        group = QActionGroup(self)
        group.setExclusive(True)
        entries = [('film', 'Media', lambda: self.left_tabs.setCurrentIndex(0), 'Media của dự án'),
                   ('music', 'Âm thanh', lambda: self.editor_category('audio'), 'Âm thanh'),
                   ('text', 'Văn bản', lambda: self.editor_category('mg'), 'Văn bản'),
                   ('sticker', 'Sticker', lambda: self.editor_category('sticker'), 'Sticker'),
                   ('sparkle', 'Hiệu ứng', lambda: self.editor_category('fx'), 'Hiệu ứng'),
                   ('transition', 'Chuyển cảnh', self.editor_transition, 'Chuyển cảnh'),
                   ('captions', 'Phụ đề', lambda: self.editor_category('captions'), 'Phụ đề'),
                   ('filter', 'Bộ lọc', self.editor_filter, 'Bộ lọc'),
                   ('adjust', 'Điều chỉnh', self.editor_adjust, 'Điều chỉnh'),
                   ('template', 'Mẫu dựng', self.editor_templates, 'Mẫu dựng'),
                   ('avatar', 'Avatar', self.editor_avatar, 'Avatar ảnh + giọng đọc tiếng Việt (không nhép môi)'),
                   ('ai', 'AI Remake', lambda: self.show_right_tab('remake'), 'Mở tab AI Remake (bên phải)'),
                   ('search', 'Tìm tư liệu AI', lambda: self.show_right_tab('hunter'), 'Mở tab Tìm tư liệu AI (bên phải)'),
                   ('package', 'Sản phẩm', lambda: self.show_right_tab('product'), 'Mở tab Sản phẩm (bên phải)')]
        self.category_actions = []
        for key, label, callback, tip in entries:
            action = QAction(icon(key), label, self)
            action.setCheckable(True)
            action.setToolTip(tip)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            bar.addAction(action)
            self.category_actions.append(action)
        self.category_actions[0].setChecked(True)
        try:                                       # KLACUT Quick Edit: nút DỰNG NHANH đầu thanh công cụ (không thuộc nhóm danh mục)
            self.qe_action = QAction(icon("wand", "#4DA6FF"), "DỰNG NHANH", self)
            self.qe_action.setToolTip("KLACUT Quick Edit – Dựng nhanh AI: chọn tư liệu → chọn kiểu dựng → cấu hình → "
                                      "dựng nháp → duyệt (mở trong cửa sổ này, quay lại dựng chính không mất tiến độ)")
            self.qe_action.triggered.connect(lambda checked=False: self.open_quick_edit())
            bar.insertAction(self.category_actions[0], self.qe_action)
            bar.insertSeparator(self.category_actions[0])
            qb = bar.widgetForAction(self.qe_action)
            if qb is not None:
                qb.setStyleSheet("QToolButton { color: #4DA6FF; font-weight: 700; }")
            for a in self.category_actions:        # bấm danh mục khi đang ở Quick Edit -> về dựng chính
                a.triggered.connect(lambda checked=False: self.qe_back())
        except Exception as e:
            print(f"[KLACUT] Nút DỰNG NHANH không tạo được: {e}", file=sys.stderr)
        try:                                       # TTS chung: nút riêng cạnh "Âm thanh" (không thuộc nhóm danh mục)
            self.tts_action = QAction(icon("mic"), "TTS", self)
            self.tts_action.setToolTip("Tạo giọng đọc AI (Voice V2 / LoRA 120 / ElevenLabs) — nghe thử, đưa vào Timeline")
            self.tts_action.triggered.connect(lambda checked=False: self.open_tts())
            bar.insertAction(self.category_actions[2], self.tts_action)
        except Exception as e:
            print(f"[KLACUT] Nút TTS không tạo được: {e}", file=sys.stderr)
        try:                                       # Open Design: nút riêng ngay sau TTS (không thuộc nhóm danh mục)
            self.od_action = QAction(icon("sparkle"), "Open Design", self)
            self.od_action.setToolTip("Tạo motion graphics (MP4) / thumbnail (PNG) bằng Open Design; bộ nhận diện")
            self.od_action.triggered.connect(lambda checked=False: self.open_opendesign())
            bar.insertAction(self.category_actions[2], self.od_action)
        except Exception as e:
            print(f"[KLACUT] Nút Open Design không tạo được: {e}", file=sys.stderr)
        spacer = QWidget()
        spacer.setStyleSheet("background: transparent;")
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        b_exp = QPushButton("  Xuất video")
        b_exp.setIcon(icon("export", "#FFFFFF"))
        b_exp.setIconSize(QSize(20, 20))
        b_exp.setObjectName("export")
        b_exp.setToolTip("Xuất video MP4 (Ctrl+E)")
        b_exp.clicked.connect(self.export_dialog)
        bar.addWidget(b_exp)
        try:                                       # Xuất sang Premiere / CapCut (nút riêng, có menu)
            from .interchange_ui import install as _install_export_to
            b_to = _install_export_to(self, bar)
            b_to.setIcon(icon("upload_cloud", T.C["text"]))
            b_to.setIconSize(QSize(20, 20))
            b_to.ensurePolished()
            b_exp.ensurePolished()
            w = max(b_exp.sizeHint().width(), b_to.sizeHint().width())   # 2 nút xuất cùng cỡ
            h = max(b_exp.sizeHint().height(), b_to.sizeHint().height())
            for b in (b_exp, b_to):
                b.setFixedSize(w, h)
            self.export_button = b_exp
        except Exception as e:
            print(f"[KLACUT] Nút Xuất sang… không tạo được: {e}", file=sys.stderr)

    def editor_category(self, category):
        self.left_tabs.setCurrentIndex(1)
        self.library.show_category(category)

    def editor_trim(self, command):
        clip = self._selected_clip()
        if not clip:
            QMessageBox.information(self, 'Công cụ timeline', 'Chọn clip trước.')
            return
        offset, ok = QInputDialog.getDouble(self, 'Dịch chỗ nối' if command == 'clip_roll' else 'Trượt nguồn',
                                           'Dịch bao nhiêu giây (âm = về trước):', 0, -3600, 3600, 3)
        if ok:
            self.run_cmd(command, {'clip': clip['id'], 'offset': offset})

    def editor_speed(self):
        clip = self._selected_clip()
        if not clip or 'src_in' not in clip:
            QMessageBox.information(self, 'Tốc độ', 'Chọn clip video hoặc âm thanh trước.')
            return
        speed, ok = QInputDialog.getDouble(self, 'Tốc độ', 'Hệ số tốc độ (1 = bình thường):', clip.get('speed', 1), 0.1, 10, 2)
        if ok:
            self.run_cmd('clip_set', {'clip': clip['id'], 'speed': speed})

    def editor_fade(self):
        clip = self._selected_clip()
        if not clip or 'src_in' not in clip:
            QMessageBox.information(self, 'Fade âm thanh', 'Chọn clip video hoặc âm thanh trước.')
            return
        fade, ok = QInputDialog.getDouble(self, 'Fade âm thanh', 'Fade vào và ra (giây):', 0.3, 0, P.clip_duration(clip) / 2, 2)
        if ok:
            self.run_cmd('clip_set', {'clip': clip['id'], 'fade_in': fade, 'fade_out': fade})

    def editor_transition(self):
        self.editor_category('trans')            # thư viện: tab Chuyển cảnh (45 kiểu, nhấp đúp để áp)

    def _transition_target(self) -> dict | None:
        """Clip nhận chuyển cảnh: clip đang chọn trên V1, không thì clip V1 tại đầu phát."""
        if not self.proj:
            return None
        base = next((t for t in self.proj["tracks"] if t["kind"] == "video"), None)
        if not base:
            return None
        if self.timeline.selected:
            tr, c = P.find_clip(self.proj, self.timeline.selected)
            if tr and tr.get("id") == base.get("id"):
                return c
        t = float(self.timeline.playhead)
        return next((c for c in base["clips"] if float(c["start"]) - 1e-3 <= t < P.clip_end(c)), None)

    def apply_transition(self, kind: str, silent: bool = False) -> None:
        from .. import transitions as TR
        base = next((t for t in (self.proj or {}).get("tracks", []) if t["kind"] == "video"), None)
        many = [i for i in self.timeline.selection() if base and any(c["id"] == i for c in base["clips"])]
        if len(many) > 1:                          # đang chọn nhiều clip V1 -> chuyển cảnh cho cả nhóm
            self.run_batch([{"cmd": "transition_add", "args": {"clip": i, "kind": kind}} for i in many])
            self.status_lbl.setText(f"Chuyển cảnh \"{TR.label(kind)}\" cho {len(many)} clip — Ctrl+Z để bỏ")
            return
        clip = self._transition_target()
        if not clip:
            msg = 'Chọn 1 clip trên track video chính (V1), hoặc đưa đầu phát vào clip đó để áp chuyển cảnh.'
            if silent:
                self.status_lbl.setText(msg)
            else:
                QMessageBox.information(self, 'Chuyển cảnh', msg)
            return
        if (clip.get("trans_in") or {}).get("kind") == kind:
            self.status_lbl.setText(f"Clip {clip['id']} đang dùng chuyển cảnh \"{TR.label(kind)}\"")
            return
        self.run_cmd('transition_add', {'clip': clip['id'], 'kind': kind})
        self.status_lbl.setText(f"Chuyển cảnh \"{TR.label(kind)}\" vào đầu clip {clip['id']} — Ctrl+Z để bỏ")

    def editor_filter(self):
        self.editor_category('lut')              # thư viện: tab Bộ lọc (5 cơ bản + 50 LUT màu)

    def apply_lut(self, key: str, ask=None, silent: bool = False) -> None:
        """Áp bộ lọc: clip hình đang chọn, clip tại đầu phát (hoặc clip duy nhất trên V1); nhiều clip -> hỏi áp tất."""
        from .. import luts as LU
        from .library import OLD_FILTERS
        if not self._need():
            return
        lab = LU.label(key) if key in LU.LUTS else dict((k, l) for k, l, _i in OLD_FILTERS).get(key, key)
        many = []
        for i in self.timeline.selection():
            tr_c = next(((t, c) for t in self.proj["tracks"] for c in t["clips"] if c["id"] == i), None)
            if tr_c and tr_c[0]["kind"] == "video" and tr_c[1].get("media"):
                many.append(i)
        if len(many) > 1:                          # đang chọn nhiều clip -> áp cho cả nhóm (1 lần Hoàn tác)
            self.run_batch([{"cmd": "clip_color", "args": {"clip": i, "preset": key}} for i in many])
            self.status_lbl.setText(f"Bộ lọc \"{lab}\" cho {len(many)} clip — Ctrl+Z để bỏ")
            return
        sel = self.timeline.selected and P.find_clip(self.proj, self.timeline.selected)
        target = sel[1] if (sel and sel[0]["kind"] == "video" and sel[1].get("media")) else None
        if target is None:
            base = next((t for t in self.proj["tracks"] if t["kind"] == "video"), None)
            vclips = [c for c in (base["clips"] if base else []) if c.get("media")]
            t_cur = float(self.timeline.playhead)
            target = next((c for c in vclips if float(c["start"]) - 1e-3 <= t_cur < P.clip_end(c)), None)
            if target is None and len(vclips) == 1:
                target = vclips[0]
        if target is not None:
            if key in LU.LUTS and (target.get("lut") or {}).get("name") == key:
                self.status_lbl.setText(f"Bộ lọc \"{lab}\" đang áp dụng trên clip {target['id']}")
                return
            self.run_cmd('clip_color', {'clip': target['id'], 'preset': key})
            self.status_lbl.setText(f"Bộ lọc \"{lab}\" cho clip {target['id']} — chỉnh độ mạnh ở Điều chỉnh; Ctrl+Z để bỏ")
            return
        if silent:
            self.status_lbl.setText("Chọn 1 clip hình trên timeline (hoặc đưa đầu phát tới clip) để áp bộ lọc")
            return
        ok = ask() if ask else QMessageBox.question(
            self, 'Bộ lọc', f'Chưa chọn clip. Áp bộ lọc "{lab}" cho TẤT CẢ clip trên track video chính?') \
            == QMessageBox.StandardButton.Yes
        if ok:
            r = self.run_cmd('clip_color', {'all': True, 'preset': key})
            self.status_lbl.setText(f"Bộ lọc \"{lab}\" cho cả video — Ctrl+Z để bỏ")

    def editor_adjust(self):
        clip = self._selected_clip()
        if not clip:
            QMessageBox.information(self, 'Điều chỉnh', 'Chọn clip hình trước.')
            return
        values = clip.get('color_adjust') or {}
        args = {'clip': clip['id']}
        for key, label, default, lo, hi in [('brightness', 'Độ sáng', 0, -1, 1), ('contrast', 'Tương phản', 1, 0, 2),
                                            ('saturation', 'Bão hòa', 1, 0, 3)]:
            value, ok = QInputDialog.getDouble(self, 'Điều chỉnh màu', label, values.get(key, default), lo, hi, 2)
            if not ok:
                return
            args[key] = value
        if clip.get('lut'):                        # bộ lọc LUT: độ mạnh 0–100 %
            from .. import luts as LU
            v, ok = QInputDialog.getInt(self, 'Điều chỉnh màu', f"Độ mạnh bộ lọc \"{LU.label(clip['lut']['name'])}\" (%)",
                                        int(round(float(clip['lut'].get('strength', 1)) * 100)), 0, 100, 5)
            if not ok:
                return
            args['strength'] = v
        self.run_cmd('clip_color', args)

    def editor_templates(self):
        value, ok = QInputDialog.getItem(self, 'Mẫu dựng', 'Chọn công cụ:',
                                        ['Remotion', 'Bảng phong cách video tham chiếu', 'Đồ họa chuyển động'], 0, False)
        if ok:
            {'Remotion': self.remotion_dialog, 'Bảng phong cách video tham chiếu': self.open_reference,
             'Đồ họa chuyển động': lambda: self.editor_category('mg')}[value]()

    def editor_avatar(self):
        if not self._need():
            return
        image, _ = QFileDialog.getOpenFileName(self, 'Ảnh avatar (ảnh + giọng đọc, không nhép môi)', '', 'Ảnh (*.png *.jpg *.jpeg *.webp)')
        if not image:
            return
        text, ok = QInputDialog.getMultiLineText(self, 'Lời đọc cho avatar', 'Nội dung tiếng Việt:')
        if ok and text.strip():
            self._run_slow('avatar_add', {'path': image, 'text': text, 'start': self.timeline.playhead}, 'Đang tạo avatar ảnh và giọng đọc…')

    def remotion_dialog(self):
        if not self._need():
            return
        from ..remotion_bridge import status
        state = status()
        if not state['node'] or not state['installed']:
            QMessageBox.information(self, "Remotion", "Cài Node.js và chạy install_remotion.bat trước khi sử dụng.")
            return
        template, ok = QInputDialog.getItem(self, "Remotion", "Mẫu đồ họa", ["title", "price", "explainer"], 0, False)
        if not ok:
            return
        title, ok = QInputDialog.getText(self, "Remotion", "Tiêu đề / giá:")
        if not ok or not title.strip():
            return
        subtitle, ok = QInputDialog.getMultiLineText(self, "Remotion", "Nội dung phụ:")
        if not ok:
            return
        duration, ok = QInputDialog.getDouble(self, "Remotion", "Thời lượng (giây):", 3.0, 0.5, 60.0, 1)
        if ok:
            self._run_slow("remotion_render", {"template": template, "title": title, "subtitle": subtitle,
                                               "duration": duration, "start": self.timeline.playhead},
                           "Đang render Remotion… (lần đầu có thể tải trình duyệt)")

    # ================================================================ AI Remake (module tách rời, bật/tắt bằng flag)
    def _mount_remake(self):
        try:
            from ..remake import is_enabled
            if not is_enabled() or self.remake_panel is not None:
                return
            from .remake_panel import RemakePanel
            self.remake_panel = RemakePanel(self)
            # tab AI Remake = 2 tab con: Remake video (giữ nguyên) · AI MC – Đồng bộ khẩu hình (mới, độc lập)
            self.remake_tab = QTabWidget()
            self.remake_tab.setObjectName("remakeSub")
            self.remake_tab.setDocumentMode(True)
            self.remake_tab.addTab(self.remake_panel, "Remake video")
            self.aimc_panel = None
            try:
                from .aimc_panel import AimcPanel
                self.aimc_panel = AimcPanel(self)
                self.remake_tab.addTab(self.aimc_panel, "AI MC – Đồng bộ khẩu hình")
            except Exception as e:          # lỗi AI MC không được làm hỏng AI Remake
                print(f"[KLACUT] AI MC không mở được: {e}", file=sys.stderr)
            pt = getattr(self, "product_tab", None)
            at = self.tabs.indexOf(pt) if pt is not None else -1
            if at >= 0:                       # giữ thứ tự: … Tìm tư liệu AI · AI Remake · Sản phẩm
                self.tabs.insertTab(at, self.remake_tab, icon("ai"), "AI Remake")
            else:
                self.tabs.addTab(self.remake_tab, icon("ai"), "AI Remake")
        except Exception as e:              # lỗi module mới không được làm hỏng giao diện cũ
            self.remake_panel = None
            print(f"[KLACUT] AI Remake không mở được: {e}", file=sys.stderr)

    def toggle_remake(self):
        import os as _os
        from ..remake import is_enabled, set_enabled
        on = self.remake_panel is None
        set_enabled(on)
        if _os.environ.get("KLACUT_FEATURE_AI_REMAKE"):
            QMessageBox.information(self, "AI Remake", "Biến môi trường KLACUT_FEATURE_AI_REMAKE đang ép trạng thái; "
                                    "thay đổi trong menu sẽ có hiệu lực khi bỏ biến này.")
        if on and not is_enabled():
            on = False
        if on:
            self._mount_remake()
            if self.remake_panel is not None:
                self.tabs.setCurrentWidget(self.remake_tab)
                self.remake_tab.setCurrentWidget(self.remake_panel)
        elif self.remake_panel is not None:
            busy = getattr(self, "aimc_panel", None) is not None and self.aimc_panel.cancel_ev is not None
            if busy:
                QMessageBox.information(self, "AI Remake", "AI MC đang render — đợi xong hoặc bấm Hủy Render trước.")
                set_enabled(True)
                if getattr(self, "a_remake", None) is not None:
                    self.a_remake.setChecked(True)
                return
            i = self.tabs.indexOf(self.remake_tab)
            if i >= 0:
                self.tabs.removeTab(i)
            self.remake_panel.timer.stop()
            self.remake_tab.deleteLater()
            self.remake_panel = None
            self.aimc_panel = None
            self.remake_tab = None
        if getattr(self, "a_remake", None) is not None:
            self.a_remake.setChecked(is_enabled())
        self.statusBar().showMessage("AI Remake: " + ("BẬT" if is_enabled() else "TẮT"), 3000)

    def _telex_on(self) -> bool:
        f = getattr(QApplication.instance(), "_telex", None)
        return bool(f and f.enabled)

    def set_telex(self, on: bool, save: bool = True):
        f = getattr(QApplication.instance(), "_telex", None)
        if f is None:
            return
        f.enabled = bool(on)
        if getattr(self, "b_vi", None) is not None:
            self.b_vi.setText("VI" if on else "EN")
            self.b_vi.setObjectName("primary" if on else "")
            self.b_vi.setStyle(self.b_vi.style())
        if getattr(self, "a_telex", None) is not None:
            self.a_telex.setChecked(bool(on))
        if save:
            from ..util import save_config
            cfg = load_config()
            cfg["builtin_telex"] = bool(on)
            save_config(cfg)
        self.statusBar().showMessage("Bộ gõ Telex có sẵn: " + ("BẬT (VI)" if on else "TẮT (EN)"), 2500)

    def open_reference(self):
        if not self.sess:
            QMessageBox.information(self, "Video tham chiếu", "Mở hoặc tạo dự án và nhập video của bạn trước.")
            return
        from .reference_panel import ReferenceWindow
        w = getattr(self, "ref_win", None)
        if w is None:
            self.ref_win = w = ReferenceWindow(self)
        else:
            w.load_from_project()
        w.show()
        w.raise_()
        w.activateWindow()

    def open_ai_hub(self):
        from .ai_hub_panel import AIHubWindow
        w = getattr(self, "ai_hub_win", None)
        if w is None:
            self.ai_hub_win = w = AIHubWindow(self)
        else:
            w.refresh()
        w.show()
        w.raise_()
        w.activateWindow()

    def open_settings(self):
        if SettingsDialog(self).exec():
            self.agent = None

    def open_setup_wizard(self):
        """Trình 'Thiết lập thành phần' (không chặn cửa sổ chính)."""
        from .setup_wizard import SetupWizard
        w = getattr(self, "_setup_wiz", None)
        if w is None or not w.isVisible():
            w = self._setup_wiz = SetupWizard(self)
        w.show()
        w.raise_()
        w.activateWindow()
        return w

    def show_doctor(self):
        text_dialog(self, "Kiểm tra môi trường", run_doctor())

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_ws_applied", False):    # lần đầu hiện: chia panel theo tỉ lệ kích thước cửa sổ thật
            self._ws_applied = True
            from . import shell as S
            QTimer.singleShot(0, lambda: S.apply_workspace(self, self.ws_combo.currentText()))
            QTimer.singleShot(30, self.restore_ui_layout)          # bố cục người dùng (nếu còn vừa màn hình này)
            if getattr(self, "detacher", None) is not None:      # mở lại các panel đã tách lần trước
                QTimer.singleShot(50, self.detacher.restore)

    def closeEvent(self, e):
        q = getattr(self, "export_queue", None)
        if q is not None and q.busy():
            r = QMessageBox.question(self, "KLACUT", "Đang xuất video. Thoát sẽ DỪNG job đang chạy (file đích không bị "
                                     "ghi dở; lần mở sau sẽ báo job gián đoạn để Tiếp tục). Thoát?")
            if r != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
        if getattr(self, "qe_panel", None) is not None:
            self.qe_panel.shutdown()
        for nm in ("qc_win", "versions_win", "data_win"):           # Mốc 6: chờ luồng nền của các cửa sổ (tối đa 10 s)
            w = getattr(self, nm, None)
            if w is not None and hasattr(w, "wait_idle"):
                w.wait_idle(10)
        if getattr(self, "_still_timer", None) is not None:
            self._still_timer.stop()
        if getattr(self, "pv", None) is not None:
            self.pv.shutdown()
        if getattr(self, "top_split", None) is not None:
            self.save_ui_layout()                               # lưu kích thước / panel ẩn / kiểu Nguồn-Chương trình
        if getattr(self, "source", None) is not None:
            self.source.release()                               # nhả file video nguồn (Windows khóa file đang mở)
        ap = getattr(self, "aimc_panel", None)
        if ap is not None:
            if ap.cancel_ev is not None:
                q = QMessageBox.question(self, "KLACUT", "AI MC đang render. Thoát sẽ HỦY lần render này "
                                         "(video đã render trước đó vẫn giữ nguyên). Thoát?")
                if q != QMessageBox.StandardButton.Yes:
                    e.ignore()
                    return
                ap.shutdown()
            ap.release_media()
        self.stop_agent()
        if self.player:
            self.player.stop()
        if getattr(self, "detacher", None) is not None:          # nhớ panel nào đang tách cho lần mở sau
            self.detacher.shutdown()
        super().closeEvent(e)


LOGO = Path(__file__).resolve().parent / "assets" / "logo.png"


def dark_titlebar(win) -> None:
    """Windows 10/11: thanh tiêu đề tối cho đồng bộ giao diện."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(win.winId())
        val = ctypes.c_int(1)
        for attr in (20, 19):           # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11/Win10 20H1+, bản cũ)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


def _fix_std_streams() -> None:
    """Bản cài (EXE cửa sổ) không có console: sys.stdout/stderr = None -> mọi print/thanh tiến trình (tqdm của
    huggingface_hub…) báo 'NoneType' object has no attribute 'write'. Chuyển về file nhật ký ~/.klacut/logs/klacut.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    import os
    try:
        from ..util import home_dir
        d = home_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "klacut.log"
        if f.exists() and f.stat().st_size > 5 * 1024 * 1024:
            os.replace(f, d / "klacut.old.log")
        stream = open(f, "a", encoding="utf-8", buffering=1, errors="replace")
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _fix_std_streams()
    if sys.platform == "win32":
        try:                            # để taskbar dùng icon KLACUT thay vì icon Python
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KlaCut.KLACUT")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("KLACUT")
    if LOGO.exists():
        app.setWindowIcon(QIcon(str(LOGO)))
    apply_dark(app)
    from .. import fonts as FONTS
    try:                                # font chép vào ~/.klacut/fonts: cho ô chọn font + khung Chương trình thấy
        FONTS.register_qt()
    except (ImportError, OSError) as e:
        print(f"[KLACUT] Không nạp được font riêng: {e}", file=sys.stderr)
    import threading                    # đọc sẵn danh sách font trên máy (lần dựng đầu không phải chờ)
    threading.Thread(target=FONTS.system_index, name="font-index", daemon=True).start()
    from .telex_filter import TelexFilter
    app._telex = TelexFilter(bool(load_config().get("builtin_telex", True)))
    app.installEventFilter(app._telex)
    want_setup = "--thiet-lap" in argv                  # Setup.exe mở KLACUT sau khi cài: hiện trình thiết lập
    argv = [a for a in argv if a != "--thiet-lap"]
    try:
        from .. import setup_components as SC
        SC.activate_cuda()                               # thư viện CUDA do trình thiết lập tải (nếu có)
    except (ImportError, OSError) as e:
        print(f"[KLACUT] Không nạp được thư viện CUDA tải riêng: {e}", file=sys.stderr)
        SC = None
    win = MainWindow(argv[0] if argv else None)
    win.set_telex(app._telex.enabled, save=False)
    if LOGO.exists():
        win.setWindowIcon(QIcon(str(LOGO)))
    dark_titlebar(win)
    win.show()
    if SC is not None and (want_setup or (getattr(sys, "frozen", False) and SC.should_prompt())):
        QTimer.singleShot(800, win.open_setup_wizard)    # bản cài: lần mở đầu tiên (tới khi bấm 'Không hỏi lại')
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
