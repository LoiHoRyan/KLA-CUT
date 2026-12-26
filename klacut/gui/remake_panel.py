"""Tab AI REMAKE (Phase 1 nền móng + Phase 2 phân tích video bằng AI chạy trên máy).

7 khu: 1 Video nguồn · 2 Ảnh nhân vật + đồng ý · 3 Ảnh sản phẩm · 4 Lời thoại · 5 Việc xử lý (job) · 6 Xem & áp dụng
· 7 Phân tích AI trên máy (cảnh, lời nói, người/sản phẩm, chuyển động, độ khó). Chưa có thay người/sản phẩm/giọng.
Mọi thao tác gọi lệnh remake_* qua Session (giống CLI/Codex). Job chạy ở tiến trình worker riêng -> giao diện không đơ.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ..remake import consent as RC
from ..remake.store import CHAR_SLOTS, MODE_LABELS, MODES, PRODUCT_VIEWS
from .icons import icon
from .remake_analysis import AnalysisSection
from .remake_dub import DubSection

# ô chọn ảnh: trống = viền nét đứt; có ảnh đạt = viền xanh; có lưu ý = viền vàng
SLOT_CSS = {
    "empty": ("QToolButton{border:1px dashed #5A6070;border-radius:8px;background:#1B1E24;color:#AEB4C0;"
              "padding:4px;font-size:11px}QToolButton:hover{border-color:#3A8DFF;background:#202633}"),
    "ok": ("QToolButton{border:2px solid #2FBF71;border-radius:8px;background:#1B1E24;color:#E6E8EC;"
           "padding:3px;font-size:11px}QToolButton:hover{border-color:#3A8DFF}"),
    "warn": ("QToolButton{border:2px solid #E0A526;border-radius:8px;background:#1B1E24;color:#E6E8EC;"
             "padding:3px;font-size:11px}QToolButton:hover{border-color:#3A8DFF}"),
}

JOB_KINDS = [("analyze_basic", "Phân tích cảnh cơ bản (không AI)"),
             ("analyze_full", "Phân tích AI trên máy (Phase 2)"), ("dub_tts", "Tạo giọng lồng tiếng (Phase 3a)"),
             ("dub_mix", "Dựng bản lồng tiếng (Phase 3a)"), ("preview_copy", "Bản xem trước từ nguồn (không AI)"),
             ("mock_remake", "Chạy thử luồng (MOCK)"), ("character_replace", "Thay nhân vật (Phase 5)"),
             ("product_replace", "Thay sản phẩm (Phase 4)"), ("dub", "Lồng tiếng + khẩu hình (Phase 3)")]
VOICES = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]
PHASE_NOTE = ("Phase 3a — PHÂN TÍCH AI (khu 7) + LỒNG TIẾNG AI TIẾNG VIỆT TRÊN MÁY (khu 8). "
              "CHƯA khớp khẩu hình, CHƯA thay người/sản phẩm; kết quả 'MOCK' chỉ để chạy thử, không vào timeline.")


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class UploadGrid(QWidget):
    """Reflow upload frames inside the available panel width, without cropping images."""
    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 4, 0, 4)
        self.grid.setSpacing(8)
        self.buttons = []
        self.columns = 0
        self.setMinimumWidth(140)

    def arrange(self):
        columns = max(1, min(len(self.buttons), (self.width() + 8) // 148))
        if columns == self.columns:
            return
        self.columns = columns
        for b in self.buttons:
            self.grid.removeWidget(b)
        for i, b in enumerate(self.buttons):
            self.grid.addWidget(b, i // columns, i % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()


class ConsentDialog(QDialog):
    def __init__(self, panel, rid: str, default_subject: str = ""):
        super().__init__(panel)
        self.panel, self.rid = panel, rid
        self.setWindowTitle("Xác nhận quyền sử dụng hình ảnh / giọng nói")
        self.resize(640, 640)
        shell = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        v = QVBoxLayout(content)
        scroll.setWidget(content)
        shell.addWidget(scroll)
        warn = QLabel("Tải ảnh lên KHÔNG phải là bằng chứng đồng ý. Chỉ ghi nhận khi người trong ảnh / chủ giọng nói "
                      "thực sự đã đồng ý. Có thể đính kèm bằng chứng (ảnh giấy đồng ý, hợp đồng, tin nhắn).")
        warn.setWordWrap(True)
        warn.setObjectName("hint")
        v.addWidget(warn)
        f = QFormLayout()
        self.kind = QComboBox()
        for k, lab in RC.KINDS.items():
            self.kind.addItem(lab, k)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.subject = QLineEdit(default_subject)
        self.subject.setPlaceholderText("Họ tên người trong ảnh / chủ giọng nói")
        self.scope = QPlainTextEdit()
        self.scope.setPlaceholderText("Phạm vi: vd. video quảng cáo sản phẩm KLACUT trên TikTok, Facebook, Shopee; 12 tháng")
        self.scope.setFixedHeight(64)
        self.by = QLineEdit()
        self.by.setPlaceholderText("Người xác nhận (bạn)")
        self.expires = QLineEdit()
        self.expires.setPlaceholderText("Hết hạn YYYY-MM-DD (để trống = không hạn)")
        self.commercial = QCheckBox("Được dùng cho mục đích thương mại")
        self.commercial.setChecked(True)
        self.evidence: list[str] = []
        self.ev_lbl = QLabel("Chưa có bằng chứng (tùy chọn)")
        bev = _btn("Đính kèm bằng chứng…", self._pick_ev)
        f.addRow("Loại", self.kind)
        f.addRow("Người", self.subject)
        f.addRow("Phạm vi", self.scope)
        f.addRow("Người xác nhận", self.by)
        f.addRow("Hạn", self.expires)
        f.addRow("", self.commercial)
        f.addRow(bev, self.ev_lbl)
        v.addLayout(f)
        self.attest_text = QLabel("")
        self.attest_text.setWordWrap(True)
        v.addWidget(self.attest_text)
        self.attest = QCheckBox("Tôi xác nhận nội dung trên là đúng sự thật")
        v.addWidget(self.attest)
        r = QHBoxLayout()
        r.addStretch(1)
        r.addWidget(_btn("Ghi nhận đồng ý", self._save, primary=True))
        v.addLayout(r)
        v.addWidget(QLabel("Bản ghi đã có:"))
        self.lst = QListWidget()
        v.addWidget(self.lst, 1)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("Thu hồi bản ghi đang chọn", self._revoke))
        r2.addStretch(1)
        r2.addWidget(_btn("Đóng", self.accept))
        v.addLayout(r2)
        self._kind_changed()
        self._reload()

    def _kind_changed(self, *_):
        k = self.kind.currentData() or "face"
        self.attest_text.setText("“" + RC.ATTEST_TEXT.get(k, "") + "”")

    def _pick_ev(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn file bằng chứng", "",
                                             "Ảnh / PDF (*.jpg *.jpeg *.png *.pdf);;Tất cả (*.*)")
        if fs:
            self.evidence = fs
            self.ev_lbl.setText(f"{len(fs)} file: " + ", ".join(Path(x).name for x in fs)[:120])

    def _reload(self):
        self.lst.clear()
        try:
            recs = self.panel.ex("remake_consent_list", {"rid": self.rid})["consent"]
        except Exception:
            recs = []
        st = {"valid": "✔ còn hiệu lực", "revoked": "✖ đã thu hồi", "expired": "⌛ hết hạn"}
        for r in recs:
            it = QListWidgetItem(f"{RC.KINDS[r['kind']]} · {r['subject'] or '—'} · {st.get(r['status'], r['status'])} · "
                                 f"{r['granted_at']} · bằng chứng: {len(r.get('evidence', []))}")
            it.setData(Qt.ItemDataRole.UserRole, r["id"])
            self.lst.addItem(it)

    def _save(self):
        try:
            self.panel.ex("remake_consent_add", {
                "rid": self.rid, "kind": self.kind.currentData(), "subject": self.subject.text(),
                "scope": self.scope.toPlainText(), "granted_by": self.by.text(), "attest": self.attest.isChecked(),
                "evidence": self.evidence, "expires": self.expires.text().strip() or None,
                "commercial": self.commercial.isChecked()})
        except Exception as e:
            QMessageBox.warning(self, "Chưa ghi nhận", str(e))
            return
        self.attest.setChecked(False)
        self.evidence = []
        self.ev_lbl.setText("Chưa có bằng chứng (tùy chọn)")
        self._reload()
        self.panel.refresh()

    def _revoke(self):
        it = self.lst.currentItem()
        if not it:
            return
        reason, ok = QInputDialog.getText(self, "Thu hồi", "Lý do thu hồi:")
        if ok:
            try:
                self.panel.ex("remake_consent_revoke", {"rid": self.rid, "consent": it.data(Qt.ItemDataRole.UserRole),
                                                         "reason": reason})
            except Exception as e:
                QMessageBox.warning(self, "Lỗi", str(e))
            self._reload()
            self.panel.refresh()


class RemakePanel(QWidget):
    def __init__(self, main, compact: bool = True):
        super().__init__()
        self.main = main
        self.rid: str | None = None
        self._sig = None
        self.slot_btns: dict = {}
        self._loaded_key = None
        self._dialogue_dirty = False
        self._loading = False
        self._wide = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        project_bar = QHBoxLayout()
        for label, method in (("Tạo dự án…", "new_project"), ("Mở dự án…", "open_dialog")):
            button = _btn(label, lambda m=method: self.project_action(m))
            button.setEnabled(callable(getattr(main, method, None)))
            project_bar.addWidget(button)
        project_bar.addWidget(_btn("Lưu remake", self.save_remake, primary=True,
                                   tip="Lưu tên nhân vật và lời thoại. Ảnh, video, consent và job được lưu ngay khi thao tác."))
        outer.addLayout(project_bar)
        top = QHBoxLayout()
        self.sel = QComboBox()
        self.sel.setPlaceholderText("— Chưa có remake: bấm 'Mới' —")
        self.sel.currentIndexChanged.connect(self._select)
        top.addWidget(self.sel, 1)
        top.addWidget(_btn("Mới", self.new_remake, tip="Tạo remake mới trong dự án đang mở"))
        if compact:
            top.addWidget(_btn("⇱", self.pop_out, tip="Mở cửa sổ lớn"))
        outer.addLayout(top)
        note = QLabel(PHASE_NOTE)
        note.setWordWrap(True)
        note.setObjectName("hint")
        outer.addWidget(note)
        body = QWidget()
        self.body_grid = QGridLayout(body)
        self.body_grid.setContentsMargins(8, 8, 8, 8)
        self.body_grid.setSpacing(12)
        self.body_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.analysis = AnalysisSection(self)
        self.dub = DubSection(self)
        self.sections = [self._sec_source(), self._sec_character(), self._sec_product(),
                         self._sec_dialogue(), self._sec_jobs(), self._sec_preview(), self.analysis.group,
                         self.dub.group]
        self.section_titles = [g.title() for g in self.sections]
        self.step_labels = []
        for g in self.sections:
            g.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            g.layout().setAlignment(Qt.AlignmentFlag.AlignTop)
            for label in g.findChildren(QLabel):
                label.setWordWrap(True)
            for form in g.findChildren(QFormLayout):
                form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            status_label = QLabel("Chưa bắt đầu")
            status_label.setWordWrap(True)
            status_label.setStyleSheet("color:#8B9099;font-size:11px;padding:2px 0 6px")
            if isinstance(g.layout(), QFormLayout):
                g.layout().insertRow(0, status_label)
            else:
                g.layout().insertWidget(0, status_label)
            self.step_labels.append(status_label)
        sc = self.scroll = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sc.setWidget(body)
        outer.addWidget(sc, 1)
        self._arrange_sections()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setObjectName("hint")
        outer.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(1000)
        self.reload_list()

    def _arrange_sections(self):
        wide = self.width() >= 1000
        if wide == self._wide:
            return
        self._wide = wide
        for g in self.sections:
            self.body_grid.removeWidget(g)
        positions = [(0, 0, 1, 2), (1, 0, 1, 1), (1, 1, 1, 1),
                     (2, 0, 1, 2), (3, 0, 1, 1), (3, 1, 1, 1), (4, 0, 1, 2), (5, 0, 1, 2)] if wide else [
                         (i, 0, 1, 1) for i in range(len(self.sections))]
        for g, pos in zip(self.sections, positions):
            self.body_grid.addWidget(g, *pos)
        self.body_grid.setColumnStretch(0, 1)
        self.body_grid.setColumnStretch(1, 1 if wide else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sections"):
            self._arrange_sections()

    def project_action(self, method):
        getattr(self.main, method)()
        self.reload_list()

    def save_remake(self):
        if not self._need():
            return
        subject = self.subject.text()
        self.save_dialogue()
        self.set_field("subject", subject)

    def _mark_dialogue_dirty(self, *_):
        if not self._loading:
            self._dialogue_dirty = True
            self.status.setText("Lời thoại có thay đổi chưa lưu · bấm Lưu lời thoại hoặc Lưu remake.")

    # ------------------------------------------------------------ tiện ích
    def ex(self, name: str, args: dict):
        if not self.main.sess:
            raise RuntimeError("Chưa mở dự án")
        return self.main.sess.execute(name, args, actor="user")

    def _try(self, name: str, args: dict, ok_msg: str = ""):
        try:
            r = self.ex(name, args)
        except Exception as e:
            QMessageBox.warning(self, "AI Remake", str(e))
            return None
        if ok_msg:
            self.status.setText(ok_msg)
        self.refresh()
        return r

    def _need(self) -> bool:
        if not self.rid:
            QMessageBox.information(self, "AI Remake", "Bấm 'Mới' để tạo remake trước.")
            return False
        return True

    # ------------------------------------------------------------ khu 1: nguồn
    def _sec_source(self):
        g = QGroupBox("1 · Video nguồn")
        v = QVBoxLayout(g)
        r = QHBoxLayout()
        r.addWidget(_btn("Chọn file…", self.pick_source))
        r.addWidget(_btn("Từ Media đang chọn", self.source_from_media))
        r.addWidget(_btn("Xem", self.play_source))
        v.addLayout(r)
        self.src_info = QLabel("Chưa có video nguồn")
        self.src_info.setWordWrap(True)
        v.addWidget(self.src_info)
        v.addWidget(_btn("Phân tích cảnh (cơ bản, trên máy)", lambda: self.submit("analyze_basic", "local_analyze", run=True)))
        return g

    def pick_source(self):
        if not self._need():
            return
        f, _ = QFileDialog.getOpenFileName(self, "Chọn video bán hàng gốc", "",
                                           "Video (*.mp4 *.mov *.mkv *.webm *.m4v *.avi)")
        if f:
            r = self._try("remake_source", {"rid": self.rid, "path": f})
            if r and not r.get("ok"):
                QMessageBox.warning(self, "Video không hợp lệ", "\n".join(i["msg"] for i in r["check"]["issues"]))

    def source_from_media(self):
        if not self._need():
            return
        sel = self.main._selected_medias() if hasattr(self.main, "_selected_medias") else []
        if not sel:
            QMessageBox.information(self, "AI Remake", "Chọn 1 video trong tab Media trước.")
            return
        self._try("remake_source", {"rid": self.rid, "media": sel[0]}, "Đã đặt video nguồn")

    def play_source(self):
        d = self.data()
        if d and d.get("source"):
            self._play(d["source"]["path"])

    # ------------------------------------------------------------ khu 2: nhân vật
    def _slot_grid(self, group: str, slots: dict):
        w = UploadGrid()
        for i, (k, lab) in enumerate(slots.items()):
            b = QToolButton()
            b.setText(lab + "\n+ Chọn ảnh")
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(108, 100))
            b.setMinimumSize(140, 156)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setObjectName(f"upload_{group}_{k}")
            b.setAccessibleName(f"Chọn ảnh {lab}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setIcon(icon("plus", "#5A6070"))
            b.setStyleSheet(SLOT_CSS["empty"])
            b.clicked.connect(lambda checked=False, g=group, s=k: self.pick_image(g, s))
            self.slot_btns[(group, k)] = b
            w.buttons.append(b)
        w.arrange()
        return w

    def _sec_character(self):
        g = QGroupBox("2 · Nhân vật mới")
        v = QVBoxLayout(g)
        f = QFormLayout()
        self.char_mode = QComboBox()
        for m in MODES["character"]:
            self.char_mode.addItem(MODE_LABELS[m], m)
        self.char_mode.activated.connect(lambda *_: self.set_field("character", self.char_mode.currentData()))
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("Họ tên người trong ảnh")
        self.subject.editingFinished.connect(lambda: self.set_field("subject", self.subject.text()))
        f.addRow("Chế độ", self.char_mode)
        f.addRow("Người trong ảnh", self.subject)
        v.addLayout(f)
        v.addWidget(QLabel("Tối thiểu 4 ảnh: chính diện, nghiêng 45°, nghiêng 90°, toàn thân (bấm ô để chọn ảnh):"))
        v.addWidget(self._slot_grid("character", CHAR_SLOTS))
        r = QHBoxLayout()
        self.consent_lbl = QLabel("Đồng ý: chưa có")
        self.consent_lbl.setWordWrap(True)
        r.addWidget(self.consent_lbl, 1)
        r.addWidget(_btn("Xác nhận quyền…", self.open_consent, primary=True))
        v.addLayout(r)
        v.addWidget(_btn("Xóa ảnh nhân vật && bằng chứng (dữ liệu nhạy cảm)", self.purge))
        return g

    def pick_image(self, group: str, slot: str):
        if not self._need():
            return
        f, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh", "", "Ảnh (*.jpg *.jpeg *.png *.webp *.bmp)")
        if not f:
            return
        r = self._try("remake_add_image", {"rid": self.rid, "group": group, "slot": slot, "path": f})
        if r:
            msgs = [i["msg"] for i in r["check"]["issues"] if i["level"] in ("error", "warn")]
            if not r.get("ok"):
                QMessageBox.warning(self, "Ảnh chưa đạt", "\n".join(msgs))
            elif msgs:
                self.status.setText("Lưu ý ảnh: " + " · ".join(msgs))

    def open_consent(self):
        if self._need():
            ConsentDialog(self, self.rid, self.subject.text()).exec()
            self.refresh()

    def purge(self):
        if not self._need():
            return
        if QMessageBox.question(self, "Xóa dữ liệu nhạy cảm",
                                "Xóa các BẢN SAO ảnh nhân vật và file bằng chứng trong remake này?\n"
                                "(File gốc của bạn trên máy không bị đụng.)") == QMessageBox.StandardButton.Yes:
            self._try("remake_purge_sensitive", {"rid": self.rid, "confirm": True}, "Đã xóa dữ liệu nhạy cảm")

    # ------------------------------------------------------------ khu 3: sản phẩm
    def _sec_product(self):
        g = QGroupBox("3 · Sản phẩm mới")
        v = QVBoxLayout(g)
        f = QFormLayout()
        self.prod_mode = QComboBox()
        for m in MODES["product"]:
            self.prod_mode.addItem(MODE_LABELS[m], m)
        self.prod_mode.activated.connect(lambda *_: self.set_field("product", self.prod_mode.currentData()))
        f.addRow("Chế độ", self.prod_mode)
        v.addLayout(f)
        v.addWidget(QLabel("Ảnh mặt trước, sau, trái, phải + chi tiết logo/nhãn:"))
        v.addWidget(self._slot_grid("product", PRODUCT_VIEWS))
        return g

    # ------------------------------------------------------------ khu 4: lời thoại
    def _sec_dialogue(self):
        g = QGroupBox("4 · Lời thoại")
        f = QFormLayout(g)
        self.dlg_mode = QComboBox()
        for m in MODES["dialogue"]:
            self.dlg_mode.addItem(MODE_LABELS[m], m)
        self.dlg_mode.activated.connect(lambda *_: self.set_field("dialogue", self.dlg_mode.currentData()))
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Kịch bản lời thoại mới…")
        self.script.setFixedHeight(90)
        self.voice = QComboBox()
        self.voice.addItems(VOICES)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.7, 1.3)
        self.speed.setSingleStep(0.05)
        self.speed.setValue(1.0)
        self.lipsync = QCheckBox("Đồng bộ khẩu hình")
        self.keep_bg = QCheckBox("Giữ âm thanh nền")
        self.keep_bg.setChecked(True)
        for signal in (self.script.textChanged, self.voice.currentIndexChanged, self.speed.valueChanged,
                       self.lipsync.toggled, self.keep_bg.toggled):
            signal.connect(self._mark_dialogue_dirty)
        r = QHBoxLayout()
        r.addWidget(_btn("Lưu lời thoại", self.save_dialogue))
        b = _btn("Nghe thử", lambda: None, tip="Có ở Phase 3 (lồng tiếng)")
        b.setEnabled(False)
        r.addWidget(b)
        f.addRow("Chế độ", self.dlg_mode)
        f.addRow("Kịch bản", self.script)
        f.addRow("Giọng", self.voice)
        f.addRow("Tốc độ", self.speed)
        f.addRow("", self.lipsync)
        f.addRow("", self.keep_bg)
        f.addRow(r)
        return g

    def save_dialogue(self):
        if self._need():
            result = self._try("remake_set", {"rid": self.rid, "script": self.script.toPlainText(), "voice": self.voice.currentText(),
                                     "speed": self.speed.value(), "lipsync": self.lipsync.isChecked(),
                                     "keep_background": self.keep_bg.isChecked()}, "Đã lưu lời thoại")
            if result is not None:
                self._dialogue_dirty = False
                self.refresh()

    def set_field(self, key: str, val):
        if self.rid:
            self._try("remake_set", {"rid": self.rid, key: val})

    # ------------------------------------------------------------ khu 5: job
    def _sec_jobs(self):
        g = QGroupBox("5 · Việc xử lý (job)")
        v = QVBoxLayout(g)
        f = QFormLayout()
        self.kind = QComboBox()
        for k, lab in JOB_KINDS:
            self.kind.addItem(lab, k)
        self.provider = QComboBox()
        self.kind.currentIndexChanged.connect(self._fill_providers)
        f.addRow("Việc", self.kind)
        f.addRow("Nhà cung cấp", self.provider)
        v.addLayout(f)
        v.addWidget(_btn("Tạo && chạy job", lambda: self.submit(self.kind.currentData(), self.provider.currentData(),
                                                              run=True), primary=True))
        self.jobs = QTableWidget(0, 5)
        self.jobs.setHorizontalHeaderLabels(["Job", "Nhà cung cấp", "Trạng thái", "%", "Ghi chú"])
        self.jobs.horizontalHeader().setStretchLastSection(True)
        self.jobs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.jobs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.jobs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.jobs.setMinimumHeight(160)
        v.addWidget(self.jobs)
        r = QHBoxLayout()
        r.addWidget(_btn("Hủy", lambda: self.job_action("cancel")))
        r.addWidget(_btn("Thử lại", lambda: self.job_action("retry")))
        r.addWidget(_btn("Duyệt gửi cloud…", self.approve_cloud,
                         tip="Chỉ job dùng nhà cung cấp cloud; cần đồng ý 'Gửi dữ liệu lên dịch vụ AI bên ngoài'"))
        v.addLayout(r)
        return g

    def _fill_providers(self):
        from ..remake.providers import for_job
        allowed = {p.info.id for p in for_job(self.kind.currentData())}
        selected = self.provider.currentData()
        try:
            provs = self.ex("remake_providers", {})["providers"]
        except Exception:
            provs = []
        self.provider.clear()
        for p in provs:
            if p["id"] not in allowed:
                continue
            tag = "MOCK" if p["is_mock"] else ("cloud · chưa kích hoạt" if p["kind"] == "cloud" else "trên máy")
            if p["kind"] == "cloud" and p.get("detect", {}).get("available"):
                tag = "cloud"
            self.provider.addItem(f"{p['name']}  [{tag}]", p["id"])
        index = self.provider.findData(selected)
        if index >= 0:
            self.provider.setCurrentIndex(index)

    def submit(self, kind: str, provider: str, run: bool = True):
        if not self._need():
            return
        r = self._try("remake_job_submit", {"rid": self.rid, "kind": kind, "provider": provider, "run": run})
        if r:
            self.status.setText(f"Job {r['id']}: {r['state_label']} — {r.get('message') or ''}")

    def _sel_job(self) -> str | None:
        row = self.jobs.currentRow()
        it = self.jobs.item(row, 0) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def job_action(self, action: str):
        jid = self._sel_job()
        if jid:
            self._try("remake_job_control", {"rid": self.rid, "job": jid, "action": action})

    def approve_cloud(self):
        jid = self._sel_job()
        if not jid:
            return
        if QMessageBox.question(self, "Gửi dữ liệu lên cloud",
                                "Cho phép job này gửi video/ảnh/âm thanh của remake lên dịch vụ AI bên ngoài?\n"
                                "Có thể phát sinh chi phí. (Phase 1: provider cloud chưa kích hoạt — sẽ không gửi gì.)"
                                ) == QMessageBox.StandardButton.Yes:
            self._try("remake_job_control", {"rid": self.rid, "job": jid, "action": "approve_cloud"})

    # ------------------------------------------------------------ khu 6: xem & áp dụng
    def _sec_preview(self):
        g = QGroupBox("6 · Xem trước && áp dụng")
        v = QVBoxLayout(g)
        self.need_lbl = QLabel("")
        self.need_lbl.setWordWrap(True)
        v.addWidget(self.need_lbl)
        self.versions = QListWidget()
        self.versions.setMinimumHeight(110)
        v.addWidget(self.versions)
        r = QHBoxLayout()
        r.addWidget(_btn("Xem", self.play_version))
        r.addWidget(_btn("Duyệt", lambda: self.review("approve")))
        r.addWidget(_btn("Từ chối", lambda: self.review("reject")))
        v.addLayout(r)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("Đưa vào timeline", self.apply, primary=True,
                          tip="Thêm track video mới phía trên; video gốc giữ nguyên; Ctrl+Z để hoàn tác"))
        r2.addWidget(_btn("↶ Hoàn tác remake", lambda: self._try("remake_undo", {"rid": self.rid}) if self.rid else None))
        r2.addWidget(_btn("↷ Làm lại", lambda: self._try("remake_redo", {"rid": self.rid}) if self.rid else None))
        v.addLayout(r2)
        return g

    def _sel_version(self) -> dict | None:
        it = self.versions.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def play_version(self):
        v = self._sel_version()
        if v and v.get("path"):
            self._play(v["path"])
        elif v:
            out = next((o["path"] for o in v.get("outputs", [])), None)
            if out:
                QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    def review(self, decision: str):
        v = self._sel_version()
        if v:
            self._try("remake_version_review", {"rid": self.rid, "version": v["id"], "decision": decision})

    def apply(self):
        v = self._sel_version()
        if not v:
            return
        if self._try("remake_apply", {"rid": self.rid, "version": v["id"]}, "Đã đưa vào timeline (Ctrl+Z để hoàn tác)"):
            if hasattr(self.main, "reload"):
                self.main.reload()

    def _play(self, path: str):
        player = getattr(self.main, "player", None)
        if player is not None and hasattr(self.main, "mon_stack"):
            self.main.mon_stack.setCurrentIndex(1)
            player.setSource(QUrl.fromLocalFile(path))
            player.play()
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ------------------------------------------------------------ dữ liệu
    def data(self) -> dict | None:
        if not self.rid or not self.main.sess:
            return None
        try:
            from ..remake.store import RemakeProject
            return RemakeProject.open(self.main.sess.dir, self.rid).load()
        except Exception:
            return None

    def reload_list(self):
        self.sel.blockSignals(True)
        self.sel.clear()
        items = []
        if self.main.sess:
            try:
                items = self.ex("remake_list", {})["remakes"]
                from ..remake.jobs import JobManager
                from ..remake.store import RemakeProject
                for it in items:
                    JobManager(RemakeProject.open(self.main.sess.dir, it["id"])).recover()
            except Exception as e:
                self.status.setText(str(e))
        for it in items:
            self.sel.addItem(f"{it['name']}  ·  {it['id'][-9:]}", it["id"])
        self.sel.blockSignals(False)
        if items:
            self.sel.setCurrentIndex(len(items) - 1)
            self.rid = items[-1]["id"]
        else:
            self.rid = None
        self._fill_providers()
        self.refresh()

    def _select(self, i: int):
        self.rid = self.sel.itemData(i) if i >= 0 else None
        self.refresh()

    def new_remake(self):
        if not self.main.sess:
            QMessageBox.information(self, "AI Remake", "Mở hoặc tạo dự án trước.")
            return
        name, ok = QInputDialog.getText(self, "Remake mới", "Tên:", text="Remake video bán hàng")
        if ok:
            r = self._try("remake_new", {"name": name or "Remake"})
            if r:
                self.reload_list()

    def pop_out(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("AI Remake")
        dlg.resize(1100, 860)
        lay = QVBoxLayout(dlg)
        p = RemakePanel(self.main, compact=False)
        if self.rid:
            i = p.sel.findData(self.rid)
            if i >= 0:
                p.sel.setCurrentIndex(i)
        lay.addWidget(p)
        dlg.finished.connect(lambda *_: self.refresh())
        dlg.show()

    def poll(self):
        if not self.rid or not self.main.sess:
            return
        try:
            from ..remake.jobs import JobManager
            from ..remake.store import RemakeProject
            rp = RemakeProject.open(self.main.sess.dir, self.rid)
            jm = JobManager(rp)
            jm.pump()
            for j in jm.list():
                jm.kill_if_stuck(j["id"])
            sig = tuple((p.stat().st_mtime if p.exists() else 0) for p in (rp.file, jm.file, rp.dir / "consent.json"))
        except Exception:
            return
        if sig != self._sig:
            self.refresh()

    def refresh(self):
        d = self.data()
        selected_job = self._sel_job()
        selected_version = (self._sel_version() or {}).get("id")
        for (grp, slot), b in self.slot_btns.items():
            b.setIcon(icon("plus", "#5A6070"))
            b.setStyleSheet(SLOT_CSS["empty"])
            lab = (CHAR_SLOTS if grp == "character" else PRODUCT_VIEWS)[slot]
            b.setText(lab + "\n+ Chọn ảnh")
        if not d:
            self._loaded_key = None
            self._dialogue_dirty = False
            self._loading = True
            self.subject.clear()
            self.script.clear()
            self._loading = False
            for label in self.step_labels:
                label.setText("Chưa bắt đầu")
            self.src_info.setText("Chưa có remake. Bấm 'Mới'.")
            self.jobs.setRowCount(0)
            self.versions.clear()
            self.need_lbl.setText("")
            self.analysis.refresh(None, [])
            self.dub.refresh(None, [])
            return
        from ..remake.jobs import JobManager
        from ..remake.store import RemakeProject
        rp = RemakeProject.open(self.main.sess.dir, self.rid)
        loaded_key = (str(self.main.sess.dir), self.rid)
        if loaded_key != self._loaded_key:
            self._dialogue_dirty = False
            self._loaded_key = loaded_key
        jm = JobManager(rp)
        try:
            self._sig = tuple((p.stat().st_mtime if p.exists() else 0) for p in (rp.file, jm.file, rp.dir / "consent.json"))
        except Exception:
            self._sig = None
        s = d.get("source")
        if s:
            i = s["check"]["info"]
            iss = [x["msg"] for x in s["check"]["issues"] if x["level"] != "info"]
            self.src_info.setText(f"{Path(s['orig_path']).name} · {i.get('width')}x{i.get('height')} · {i.get('fps')} fps · "
                                  f"{i.get('duration')}s · {i.get('size_mb')} MB" + (" · ⚠ " + "; ".join(iss) if iss else ""))
        else:
            self.src_info.setText("Chưa có video nguồn")
        for combo, key in ((self.char_mode, "character"), (self.prod_mode, "product"), (self.dlg_mode, "dialogue")):
            j = combo.findData(d["modes"][key])
            if j >= 0:
                combo.setCurrentIndex(j)
        if not self.subject.hasFocus():
            self.subject.setText(d.get("subject") or "")
        dl = d["dialogue"]
        self._loading = True
        if not self._dialogue_dirty:
            self.script.setPlainText(dl.get("script") or "")
            k = self.voice.findText(dl.get("voice") or "")
            if k >= 0:
                self.voice.setCurrentIndex(k)
            self.speed.setValue(float(dl.get("speed") or 1.0))
            self.lipsync.setChecked(bool(dl.get("lipsync")))
            self.keep_bg.setChecked(bool(dl.get("keep_background", True)))
        self._loading = False
        for group, key, slots in (("character", "characters", CHAR_SLOTS), ("product", "products", PRODUCT_VIEWS)):
            for slot, lab in slots.items():
                b = self.slot_btns.get((group, slot))
                if b is None:
                    continue
                item = next((c for c in d[key] if c["slot"] == slot), None)
                if item:
                    pm = QPixmap(item["path"])
                    if not pm.isNull():
                        b.setIcon(QIcon(pm.scaled(108, 100, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)))
                    warn = any(x["level"] == "warn" for x in item["check"]["issues"])
                    b.setText(lab + ("\n⚠ Đã lưu · xem lưu ý" if warn else "\n✔ Đã lưu ảnh"))
                    b.setStyleSheet(SLOT_CSS["warn" if warn else "ok"])
                    b.setToolTip("Bấm để thay ảnh.\n" + "\n".join(x["msg"] for x in item["check"]["issues"]))
                else:
                    b.setText(lab + "\n+ Chọn ảnh")
                    b.setToolTip("Bấm để chọn ảnh")
        recs = RC.load(rp)
        valid = [r for r in recs if RC.status(r) == "valid"]
        self.consent_lbl.setText("Đồng ý còn hiệu lực: " + (", ".join(f"{RC.KINDS[r['kind']]}"
                                                                      + (f" ({r['subject']})" if r["subject"] else "")
                                                                      for r in valid) or "chưa có"))
        jobs = jm.list()
        self.jobs.setRowCount(len(jobs))
        from ..remake.jobs import STATE_LABELS
        for row, j in enumerate(reversed(jobs)):
            vals = [j["kind"], j["provider"] + (" · MOCK" if j["provider_is_mock"] else ""), STATE_LABELS[j["state"]],
                    f"{int(float(j.get('progress') or 0) * 100)}", (j.get("error") or {}).get("msg") or j.get("message") or ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                it.setData(Qt.ItemDataRole.UserRole, j["id"])
                self.jobs.setItem(row, c, it)
            if j["id"] == selected_job:
                self.jobs.setCurrentCell(row, 0)
        self.versions.clear()
        st = {"preview_ready": "chờ duyệt", "approved": "đã duyệt", "rejected": "đã từ chối", "applied": "đã vào timeline"}
        for v in reversed(d.get("versions", [])):
            tag = "MOCK — KHÔNG PHẢI AI" if v["is_mock"] else ("AI" if v.get("is_ai") else "không AI")
            if v.get("kind") in ("analyze_basic", "analyze_full"):
                tag += " · kết quả phân tích (không có video)"
            elif v.get("kind") == "dub_tts":
                tag += " · bản giọng từng câu (không có video)"
            elif v.get("kind") == "dub_mix":
                tag += " · bản LỒNG TIẾNG xem trước (giọng AI)"
            it = QListWidgetItem(f"{v['id'][-11:]} · {v['provider_name']} · {st.get(v['status'], v['status'])} · {tag}")
            it.setData(Qt.ItemDataRole.UserRole, v)
            self.versions.addItem(it)
            if v["id"] == selected_version:
                self.versions.setCurrentItem(it)
        def images_state(mode, key, required):
            if mode == "keep":
                return "Giữ nguyên"
            count = len({a["slot"] for a in d[key] if a.get("check", {}).get("ok") and a["slot"] in required})
            return "Đủ ảnh · kiểm tra quyền" if count == len(required) else f"Cần ảnh · {count}/{len(required)}"
        states = ["Đã lưu video" if s and s.get("check", {}).get("ok") else "Cần video hợp lệ",
                  images_state(d["modes"]["character"], "characters", {"front", "side45", "side90", "full"}),
                  images_state(d["modes"]["product"], "products", {"front", "back", "left", "right"}),
                  "Chưa lưu" if self._dialogue_dirty else ("Giữ nguyên" if d["modes"]["dialogue"] == "keep" else
                      ("Đã lưu kịch bản · chưa tạo giọng" if dl.get("script", "").strip() else "Cần kịch bản")),
                  f"{sum(j['state'] in ('preview_ready', 'approved', 'applied') for j in jobs)} thành công / {len(jobs)} job",
                  f"{len(d.get('versions', []))} phiên bản · xem nhãn AI/MOCK",
                  self.analysis.refresh(d, jobs),
                  self.dub.refresh(d, jobs)]
        for label, state in zip(self.step_labels, states):
            label.setText(state)
        try:
            comp = self.ex("remake_show", {"rid": self.rid})["completeness"]
            txt = ("✔ Đủ tài nguyên cho chế độ đã chọn" if comp["ready"] else "Còn thiếu: " + "; ".join(comp["missing"]))
            if comp["warnings"]:
                txt += "\nLưu ý: " + "; ".join(comp["warnings"][:4])
            self.need_lbl.setText(txt)
        except Exception:
            pass
