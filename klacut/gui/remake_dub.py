"""Khu 8 của tab AI Remake — Lồng tiếng AI tiếng Việt chạy trên máy (Phase 3a).

Sửa lời Whisper theo cảnh, từ điển thương hiệu/mã hàng, chọn giọng VieNeu-TTS, tốc độ, nghe thử từng câu,
tạo giọng, căn thời lượng, giảm/tắt giọng gốc, dựng bản xem trước. Mọi thao tác qua lệnh remake_* (Session) nên
hoàn tác / làm lại được. Nhãn trung thực: "Giọng AI trên máy" / "chưa cài" / "WORKER GIẢ (kiểm thử)".
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

DUB_KINDS = ("dub_tts", "dub_mix")
FINAL = ("preview_ready", "failed", "cancelled", "approved", "applied")


def _fmt(t) -> str:
    m, s = divmod(max(0.0, float(t or 0)), 60)
    return f"{int(m):02d}:{s:05.2f}"


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class GlossaryDialog(QDialog):
    """Từ điển thương hiệu / tên sản phẩm / mã hàng (dùng chung mọi dự án)."""

    def __init__(self, section):
        super().__init__(section.panel)
        self.section, self.panel = section, section.panel
        self.setWindowTitle("Từ điển thương hiệu, sản phẩm, mã hàng")
        self.resize(820, 520)
        v = QVBoxLayout(self)
        hint = QLabel("Cách viết đúng + các cách Whisper hay nghe sai (cách nhau bằng dấu phẩy). 'Cách đọc' dùng khi tạo "
                      "giọng (vd. mã 'CF-01' đọc là 'xê ép không một'). Từ điển dùng chung cho mọi dự án.")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Cách viết đúng", "Biến thể nghe sai", "Cách đọc (TTS)", "Loại"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(self._pick)
        v.addWidget(self.table, 1)
        f = QFormLayout()
        self.term, self.variants, self.pron = QLineEdit(), QLineEdit(), QLineEdit()
        self.variants.setPlaceholderText("vd: cơm pho, com pho")
        self.kind = QComboBox()
        for k, lab in (("brand", "Thương hiệu"), ("product", "Tên sản phẩm"), ("sku", "Mã hàng"), ("other", "Khác")):
            self.kind.addItem(lab, k)
        f.addRow("Cách viết đúng", self.term)
        f.addRow("Biến thể nghe sai", self.variants)
        f.addRow("Cách đọc (tùy chọn)", self.pron)
        f.addRow("Loại", self.kind)
        v.addLayout(f)
        r = QHBoxLayout()
        r.addWidget(_btn("Lưu mục", self.save, primary=True))
        r.addWidget(_btn("Xóa mục", self.remove))
        r.addWidget(_btn("Áp dụng vào lời lồng tiếng", self.apply,
                         tip="Sửa lại các câu theo từ điển (hoàn tác được bằng ↶ Hoàn tác remake)"))
        r.addStretch(1)
        r.addWidget(_btn("Đóng", self.accept))
        v.addLayout(r)
        self._eid = None
        self.reload()

    def reload(self):
        self.entries = self.panel.ex("remake_glossary", {"action": "list"})["entries"]
        self.table.setRowCount(len(self.entries))
        kinds = {"brand": "Thương hiệu", "product": "Sản phẩm", "sku": "Mã hàng", "other": "Khác"}
        for i, e in enumerate(self.entries):
            for c, val in enumerate((e["term"], ", ".join(e.get("variants", [])), e.get("pronounce", ""),
                                     kinds.get(e.get("kind"), e.get("kind")))):
                it = QTableWidgetItem(val)
                it.setData(Qt.ItemDataRole.UserRole, e["id"])
                self.table.setItem(i, c, it)

    def _pick(self, row, *_):
        if 0 <= row < len(self.entries):
            e = self.entries[row]
            self._eid = e["id"]
            self.term.setText(e["term"])
            self.variants.setText(", ".join(e.get("variants", [])))
            self.pron.setText(e.get("pronounce", ""))
            self.kind.setCurrentIndex(max(0, self.kind.findData(e.get("kind", "brand"))))

    def save(self):
        try:
            self.panel.ex("remake_glossary", {"action": "add", "term": self.term.text(), "variants": self.variants.text()
                                              .split(","), "pronounce": self.pron.text(), "kind": self.kind.currentData(),
                                              **({"id": self._eid} if self._eid else {})})
        except Exception as e:
            QMessageBox.warning(self, "Từ điển", str(e))
            return
        self._eid = None
        for w in (self.term, self.variants, self.pron):
            w.clear()
        self.reload()

    def remove(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.entries):
            self.panel.ex("remake_glossary", {"action": "remove", "id": self.entries[row]["id"]})
            self._eid = None
            self.reload()

    def apply(self):
        if not self.panel.rid:
            return
        try:
            r = self.panel.ex("remake_glossary", {"action": "apply", "rid": self.panel.rid})
        except Exception as e:
            QMessageBox.warning(self, "Từ điển", str(e))
            return
        self.panel.status.setText(f"Đã sửa {r['replaced']} chỗ theo từ điển (↶ Hoàn tác remake để bỏ).")
        self.panel.refresh()


class DubSection:
    """Dựng + cập nhật khu 8 (gắn vào RemakePanel)."""

    def __init__(self, panel):
        self.panel = panel
        self._sig = None
        self._rows: list[dict] = []
        self._loading = False
        self.pending_play = None          # (job_id, line_id) — phát câu khi tạo xong
        self.last_played = None
        g = self.group = QGroupBox("8 · Lồng tiếng AI tiếng Việt (trên máy)")
        v = QVBoxLayout(g)
        self.env = QLabel("")
        self.env.setWordWrap(True)
        self.env.setObjectName("hint")
        v.addWidget(self.env)
        r = QHBoxLayout()
        r.addWidget(_btn("Lấy lời từ phân tích", self.init_script,
                         tip="Tạo kịch bản theo cảnh từ lời Whisper của lần phân tích AI gần nhất"))
        r.addWidget(_btn("Từ điển…", self.open_glossary, tip="Thương hiệu, tên sản phẩm, mã hàng"))
        r.addWidget(_btn("Nhận dạng lại với từ điển", self.reasr,
                         tip="Chạy lại Whisper có gợi ý các từ trong từ điển (hình dùng lại kết quả đã lưu)"))
        r.addWidget(_btn("Mẫu giọng (clone)…", self.add_voice_ref,
                         tip="Clone giọng CHỈ khi chủ giọng đã đồng ý riêng (khu 2 → Xác nhận quyền → Giọng nói)"))
        r.addWidget(_btn("Giọng của tôi (Studio)…", self.open_voice_studio,
                         tip="Thu bộ dữ liệu giọng của chính bạn (mã hóa, chỉ trên máy) để sau này huấn luyện giọng riêng"))
        v.addLayout(r)
        rm = QHBoxLayout()
        self.my_voice_info = QLabel("")
        self.my_voice_info.setWordWrap(True)
        self.my_voice_info.setObjectName("hint")
        rm.addWidget(self.my_voice_info, 1)
        rm.addWidget(_btn("Nghe thử giọng của tôi…", self.preview_my_voice,
                          tip="Nghe câu đang chọn bằng giọng cũ / clone tức thì / LoRA đã nghiệm thu (cân âm lượng, A/B) — "
                              "CHỈ nghe thử, không đưa vào video"))
        rm.addWidget(_btn("Giọng của tôi: bật / tắt…", self.my_voice_settings,
                          tip="Duyệt dùng giọng của tôi trong lồng tiếng/video, hoặc quay lại giọng cũ"))
        v.addLayout(rm)
        f = QFormLayout()
        self.voice = QComboBox()
        self.voice.currentIndexChanged.connect(lambda *_: self._set("voice", self.voice.currentData()))
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.8, 1.25)
        self.speed.setSingleStep(0.05)
        self.speed.setValue(1.0)
        self.speed.editingFinished.connect(lambda: self._set("speed", self.speed.value()))
        self.background = QComboBox()
        for k, lab in (("duck", "Giảm cả tiếng gốc (giọng + nhạc) ở đoạn có lời — chưa tách giọng"),
                       ("mute", "Tắt cả tiếng gốc (giọng + nhạc) ở đoạn có lời"), ("keep", "Giữ nguyên tiếng gốc")):
            self.background.addItem(lab, k)
        self.background.setToolTip("Phase 3a CHƯA tách riêng giọng khỏi nhạc nền: 'Giảm' hạ toàn bộ tiếng gốc (giọng lẫn "
                                   "nhạc) xuống mức dB đã chọn chỉ ở đoạn có lời; ngoài các đoạn đó tiếng gốc giữ nguyên.")
        self.background.currentIndexChanged.connect(lambda *_: self._set("background", self.background.currentData()))
        self.duck = QDoubleSpinBox()
        self.duck.setRange(-40, -6)
        self.duck.setSuffix(" dB")
        self.duck.setValue(-20)
        self.duck.editingFinished.connect(lambda: self._set("duck_db", self.duck.value()))
        f.addRow("Giọng mặc định", self.voice)
        f.addRow("Tốc độ", self.speed)
        f.addRow("Tiếng gốc", self.background)
        f.addRow("Mức giảm", self.duck)
        v.addLayout(f)
        t = self.table = QTableWidget(0, 6)
        t.setHorizontalHeaderLabels(["Câu", "Thời gian", "Lời gốc (Whisper)", "Lời lồng tiếng", "Giọng", "Trạng thái"])
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        t.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate((60, 120, 200, 240, 110)):
            t.setColumnWidth(i, w)
        t.setWordWrap(True)
        t.setMinimumHeight(220)
        t.currentCellChanged.connect(lambda *_: self._load_line())
        v.addWidget(t)
        ed = QGroupBox("Câu đang chọn")
        ef = QFormLayout(ed)
        self.line_text = QPlainTextEdit()
        self.line_text.setFixedHeight(64)
        self.line_voice = QComboBox()
        self.line_speed = QDoubleSpinBox()
        self.line_speed.setRange(0.0, 1.25)
        self.line_speed.setSingleStep(0.05)
        self.line_speed.setSpecialValueText("mặc định")
        self.line_keep = QCheckBox("Giữ lời gốc (không lồng tiếng câu này)")
        self.line_text.setToolTip("Gõ đúng cách bạn muốn AI đọc (vd. 'da ta' thay cho KLACUT). Lời bạn gõ được giữ nguyên, "
                                  "không tự thay từ.")
        self.line_take = QComboBox()
        self.line_take.setToolTip("Các bản giọng đã tạo cho câu này (bản cũ không bị xóa) — chọn lại bản đọc tốt hơn")
        self.line_state = QLabel("")
        self.line_state.setWordWrap(True)
        ef.addRow("Lời mới", self.line_text)
        ef.addRow("Giọng", self.line_voice)
        ef.addRow("Tốc độ", self.line_speed)
        ef.addRow("", self.line_keep)
        ef.addRow("Bản giọng", self.line_take)
        ef.addRow("", self.line_state)
        er = QHBoxLayout()
        er.addWidget(_btn("Lưu câu", self.save_line, primary=True))
        er.addWidget(_btn("Nghe thử câu", self.preview_line, tip="Tạo giọng câu này (nếu cần) rồi phát"))
        er.addWidget(_btn("Tạo lại câu này", self.regen_line,
                          tip="Đọc chưa đúng? Tạo bản mới CHỈ cho câu này (bản cũ vẫn giữ để chọn lại); câu khác không đổi"))
        er.addWidget(_btn("Dùng bản này", self.use_take, tip="Dùng bản giọng đang chọn ở ô 'Bản giọng'"))
        er.addWidget(_btn("✓ Chốt câu này", self.confirm_line, primary=True,
                          tip="Nghe ổn rồi -> chốt. Xuất video chỉ dùng các bản giọng đã chốt"))
        er.addWidget(_btn("Bỏ chốt", lambda: self.confirm_line(False)))
        ef.addRow(er)
        lr = QHBoxLayout()
        self.long_info = QLabel("")
        self.long_info.setWordWrap(True)
        lr.addWidget(self.long_info, 1)
        self.btn_long_speed = _btn("Tăng tốc câu cho vừa", self.long_speed,
                                   tip="Đặt tốc độ riêng vừa đủ (tối đa 1,25) — không cắt chữ, không cần tạo lại giọng")
        self.btn_long_ok = _btn("Cho phép tràn (giữ đủ lời)", self.long_allow,
                                tip="Giữ nguyên câu, lời được đọc tràn sang khoảng sau — không cắt chữ")
        lr.addWidget(self.btn_long_speed)
        lr.addWidget(self.btn_long_ok)
        ef.addRow(lr)
        v.addWidget(ed)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("Tạo giọng tất cả", self.tts_all, primary=True,
                          tip="Chỉ tạo các câu chưa có / đã sửa; câu đã có giọng (kể cả đã chốt) giữ nguyên"))
        r2.addWidget(_btn("Chốt tất cả câu đã có giọng", self.confirm_all,
                          tip="Chỉ dùng khi đã nghe hết từng câu"))
        r2.addWidget(_btn("Dựng bản xem trước", self.mix, primary=True,
                          tip="Trộn giọng mới + tiếng gốc đã giảm/tắt ở đoạn có lời; hình chép nguyên, video gốc không đổi"))
        r2.addWidget(_btn("Xem bản lồng tiếng", self.play_latest))
        r2.addWidget(_btn("Xuất video MP4…", self.export, primary=True,
                          tip="Lưu video lồng tiếng — chỉ khi mọi câu đã chốt và bản dựng dùng đúng các bản đã chốt"))
        r2.addWidget(_btn("Hủy lồng tiếng", self.cancel))
        v.addLayout(r2)
        r3 = QHBoxLayout()
        self.tl_info = QLabel("")
        self.tl_info.setWordWrap(True)
        self.tl_info.setObjectName("hint")
        r3.addWidget(self.tl_info, 1)
        r3.addWidget(_btn("Đưa vào timeline / cập nhật", self.to_timeline, primary=True,
                          tip="Các câu ĐÃ CHỐT thành clip trên track 'Lồng tiếng AI', gắn với cảnh quay (dịch / cắt cảnh "
                              "câu tự theo). Bấm lại sau khi sửa / tạo lại câu: chỉ câu đã đổi được thay"))
        r3.addWidget(_btn("Gỡ khỏi timeline", self.remove_timeline, tip="Gỡ các clip lồng tiếng, trả lại tiếng gốc"))
        v.addLayout(r3)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFormat("—")
        v.addWidget(self.bar)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        self._collapse(v)

    def _collapse(self, v):
        """Thu gọn khu Lồng tiếng: mặc định chỉ còn 1 dòng (Mở TTS / Hiện bảng chi tiết). KHÔNG xóa gì — toàn bộ nút,
        bảng, dữ liệu, engine cũ vẫn nguyên, chỉ ẩn trong khung 'detail'."""
        from PySide6.QtWidgets import QWidget
        detail = self.detail = QWidget()
        dv = QVBoxLayout(detail)
        dv.setContentsMargins(0, 0, 0, 0)
        while v.count():
            it = v.takeAt(0)
            if it.widget() is not None:
                dv.addWidget(it.widget())
            elif it.layout() is not None:
                dv.addLayout(it.layout())
        head = QHBoxLayout()
        hint = QLabel("Tạo giọng đọc nhanh: dùng công cụ TTS chung (Voice V2 / LoRA 120 / ElevenLabs). "
                      "Bảng lồng tiếng theo cảnh của video gốc vẫn còn đủ ở phần chi tiết.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        head.addWidget(hint, 1)
        head.addWidget(_btn("Mở TTS…", self.open_tts, primary=True, tip="Công cụ tạo giọng chung (TTS)"))
        self.toggle = QCheckBox("Hiện bảng lồng tiếng chi tiết")
        self.toggle.toggled.connect(detail.setVisible)
        head.addWidget(self.toggle)
        v.addLayout(head)
        v.addWidget(detail)
        detail.setVisible(False)

    def open_tts(self):
        w = self.panel.window() if hasattr(self.panel, "window") else None
        fn = getattr(w, "open_tts", None)
        if fn is None:
            QMessageBox.information(self.panel, "TTS", "Mở công cụ TTS từ nút 'TTS' trên thanh công cụ chính.")
            return
        fn()

    # ---------------------------------------------------------------- tiện ích
    def open_voice_studio(self):
        """Cửa sổ riêng, không cần remake đang mở; mở lại thì đưa cửa sổ cũ lên."""
        dlg = getattr(self, "_voice_studio", None)
        if dlg is None or not dlg.isVisible():
            try:
                from .voice_studio import VoiceStudioDialog
                dlg = self._voice_studio = VoiceStudioDialog(self.panel)
            except Exception as e:
                QMessageBox.warning(self.panel, "Giọng của tôi", f"Không mở được Voice Studio: {e}")
                return
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _ok(self) -> bool:
        return self.panel._need()

    def _set(self, key, val):
        if self._loading or not self.panel.rid or val is None:
            return
        d = self.panel.data() or {}
        if not d.get("dub") or d["dub"].get(key) == val:
            return
        self.panel._try("remake_dub_set", {"rid": self.panel.rid, key: val})

    def _jobs(self) -> list[dict]:
        from ..remake.jobs import JobManager
        from ..remake.store import RemakeProject
        p = self.panel
        try:
            return JobManager(RemakeProject.open(p.main.sess.dir, p.rid)).list()
        except Exception:
            return []

    def selected_line(self) -> str | None:
        row = self.table.currentRow()
        it = self.table.item(row, 0) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _submit(self, kind, provider, params=None):
        r = self.panel._try("remake_job_submit", {"rid": self.panel.rid, "kind": kind, "provider": provider,
                                                  "params": params or {}, "run": True})
        if r:
            msg = f"{r['state_label']} — {r.get('message') or ''}"
            if r["state"] == "awaiting_consent":
                QMessageBox.information(self.panel, "Cần xác nhận quyền", msg + "\n\nMở khu 2 → 'Xác nhận quyền…' để ghi "
                                        "nhận, job sẽ tự kiểm tra lại.")
            self.panel.status.setText(msg)
        return r

    # ---------------------------------------------------------------- hành động
    def init_script(self):
        if not self._ok():
            return
        d = self.panel.data() or {}
        force = False
        if (d.get("dub") or {}).get("lines"):
            if QMessageBox.question(self.panel, "Tạo lại kịch bản", "Đã có kịch bản. Tạo lại từ lời Whisper? "
                                    "(có thể ↶ Hoàn tác remake)") != QMessageBox.StandardButton.Yes:
                return
            force = True
        self.panel._try("remake_dub_init", {"rid": self.panel.rid, "force": force}, "Đã tạo kịch bản lồng tiếng")

    def open_glossary(self):
        dlg = GlossaryDialog(self)
        self.last_dialog = dlg
        dlg.show()

    def reasr(self):
        if not self._ok():
            return
        from ..remake.dubbing import glossary as G
        prompt = G.whisper_prompt()
        if not prompt:
            QMessageBox.information(self.panel, "Từ điển trống", "Thêm thương hiệu / sản phẩm vào Từ điển trước.")
            return
        self._submit("analyze_full", "local_vision", {"asr_prompt": prompt})

    def add_voice_ref(self):
        if not self._ok():
            return
        f, _ = QFileDialog.getOpenFileName(self.panel, "Chọn mẫu giọng 3–8 giây", "", "Âm thanh (*.wav *.mp3 *.m4a *.flac)")
        if not f:
            return
        subj, ok = QInputDialog.getText(self.panel, "Chủ giọng", "Tên người có giọng này (phải có đồng ý giọng nói riêng):")
        if ok and subj.strip():
            self.panel._try("remake_voice_ref", {"rid": self.panel.rid, "action": "add", "path": f, "subject": subj},
                            "Đã thêm mẫu giọng — cần đồng ý 'Giọng nói' đúng tên trước khi tạo giọng")

    def save_line(self):
        lid = self.selected_line()
        if not lid:
            return
        r = self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "text": self.line_text.toPlainText(),
                                                "voice": self.line_voice.currentData() or "",
                                                "speed": self.line_speed.value(),
                                                "mode": "keep" if self.line_keep.isChecked() else "dub"},
                            f"Đã lưu câu {lid}")
        return r

    def preview_line(self):
        lid = self.selected_line()
        if not lid:
            return
        row = next((r for r in self._rows if r["id"] == lid), None)
        if row and (row["text"] or "") != self.line_text.toPlainText().strip():
            self.save_line()
            row = next((r for r in self.panel.ex("remake_dub_show", {"rid": self.panel.rid})["lines"]
                        if r["id"] == lid), row)
        if row and not row["stale"]:
            self._play_line(lid)
            return
        r = self._submit("dub_tts", "local_tts_vieneu", {"ids": [lid]})
        if r:
            self.pending_play = (r["id"], lid)

    def regen_line(self):
        lid = self.selected_line()
        if not lid or not self._ok():
            return
        self._save_if_edited(lid)
        r = self._submit("dub_tts", "local_tts_vieneu", {"ids": [lid], "force": True})
        if r:
            self.pending_play = (r["id"], lid)

    def use_take(self):
        lid, path = self.selected_line(), self.line_take.currentData()
        if lid and path:
            self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "take": path},
                            f"Câu {lid}: dùng bản giọng đã chọn")
            self._play_line(lid)

    def _save_if_edited(self, lid):
        row = next((r for r in self._rows if r["id"] == lid), None)
        if row and (row["text"] or "") != self.line_text.toPlainText().strip():
            self.save_line()

    def confirm_line(self, on=True):
        lid = self.selected_line()
        if lid:
            if on:
                self._save_if_edited(lid)
            self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "confirm": bool(on)},
                            f"{'Đã chốt' if on else 'Đã bỏ chốt'} câu {lid}")

    def confirm_all(self):
        if not self._ok():
            return
        if QMessageBox.question(self.panel, "Chốt tất cả", "Chốt mọi câu đã có giọng khớp lời hiện tại?\n"
                                "Chỉ nên làm khi đã nghe hết từng câu.") != QMessageBox.StandardButton.Yes:
            return
        r = self.panel._try("remake_dub_confirm", {"rid": self.panel.rid, "confirm": True})
        if r:
            self.panel.status.setText(f"Đã chốt {len(r['done'])} câu" + (f" · {len(r['skipped'])} câu chưa có giọng "
                                      f"khớp: {', '.join(r['skipped'][:6])}" if r["skipped"] else ""))

    def long_speed(self):
        lid = self.selected_line()
        if not lid:
            return
        self._save_if_edited(lid)
        if self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "fix_long": "speed"},
                           f"Câu {lid}: đã đặt tốc độ riêng cho vừa (không cần tạo lại giọng, chữ giữ nguyên)"):
            self.panel.refresh()
            self._load_line()

    def long_allow(self):
        lid = self.selected_line()
        if lid:
            self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "long_ok": True},
                            f"Câu {lid}: cho phép tràn, giữ đủ lời")

    def export(self):
        if not self._ok():
            return
        try:
            chk = self.panel.ex("remake_dub_export", {"rid": self.panel.rid, "check": True})
        except Exception as e:
            QMessageBox.warning(self.panel, "Chưa xuất được", str(e))
            return
        d = self.panel.data() or {}
        src = Path((d.get("source") or {}).get("path") or "video.mp4")
        sug = str(src.with_name(f"{src.stem}_long_tieng{Path(chk['path']).suffix}"))
        f, _ = QFileDialog.getSaveFileName(self.panel, "Xuất video lồng tiếng", sug, "Video (*.mp4 *.mkv)")
        if not f:
            return
        r = self.panel._try("remake_dub_export", {"rid": self.panel.rid, "out": f, "overwrite": True})   # hộp lưu đã hỏi ghi đè
        if r:
            self.last_export = r["path"]
            QMessageBox.information(self.panel, "Đã xuất", f"Đã lưu video lồng tiếng:\n{r['path']}")

    def to_timeline(self):
        if not self._ok():
            return
        r = self.panel._try("remake_dub_timeline", {"rid": self.panel.rid, "action": "apply"})
        if r:
            cnt = r["status"]["count"]
            msg = (f"Timeline: {len(r['placed'])} câu mới, {len(r['updated'])} câu cập nhật, {len(r['unchanged'])} giữ nguyên"
                   + (f", gỡ {r['removed']}" if r.get("removed") else "") + f" · track {r['track']}"
                   + (" · đã đặt video gốc lên V1" if r.get("added_source_clip") else ""))
            if cnt.get("mất cảnh"):
                msg += f" · ⚠ {cnt['mất cảnh']} câu mất cảnh (đã tắt tiếng, không xóa)"
            self.panel.status.setText(msg)
            self._refresh_timeline_info()

    def remove_timeline(self):
        if not self._ok():
            return
        if QMessageBox.question(self.panel, "Gỡ lồng tiếng", "Gỡ các clip lồng tiếng của remake này khỏi timeline và trả "
                                "lại tiếng gốc? (Hoàn tác được)") != QMessageBox.StandardButton.Yes:
            return
        self.panel._try("remake_dub_timeline", {"rid": self.panel.rid, "action": "remove"}, "Đã gỡ lồng tiếng khỏi timeline")
        self._refresh_timeline_info()

    def _refresh_timeline_info(self):
        if not self.panel.rid:
            self.tl_info.setText("")
            return
        try:
            st = self.panel.ex("remake_dub_timeline", {"rid": self.panel.rid, "action": "status"})
        except Exception as e:
            self.tl_info.setText(f"Timeline: không đọc được ({e})")
            return
        if not st["on_timeline"]:
            self.tl_info.setText("Timeline: chưa đưa lồng tiếng vào (chốt đủ câu rồi bấm 'Đưa vào timeline')")
            return
        c = st["count"]
        parts = [f"{n} {k}" for k, n in c.items()]
        bad = [r["id"] for r in st["rows"] if r["state"] != "khớp"]
        self.tl_info.setText(f"Timeline ({', '.join(st['tracks'])}): " + " · ".join(parts)
                             + (f" — cần xử lý: {', '.join(bad[:8])}" if bad else " — khớp khu 8"))

    def _play_line(self, lid):
        d = self.panel.data() or {}
        ln = next((x for x in (d.get("dub") or {}).get("lines", []) if x["id"] == lid), None) or {}
        path = (ln.get("take") or {}).get("path")
        if path and Path(path).exists():
            self.last_played = path
            self._play(path)

    def _play(self, path):
        if getattr(self.panel.main, "player", None) is not None:
            self.panel._play(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def tts_all(self):
        if self._ok():
            self._submit("dub_tts", "local_tts_vieneu")

    def mix(self):
        if not self._ok():
            return
        show = self.panel.ex("remake_dub_show", {"rid": self.panel.rid})
        longs = [r for r in show["lines"] if r["id"] in show["summary"]["long_unresolved"]]
        if longs:
            choice = self._ask_long(longs)
            if choice == "speed":
                ok = [r["id"] for r in longs if r.get("long_fix_speed")]
                for lid in ok:
                    self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": lid, "fix_long": "speed"})
                rest = [r["id"] for r in longs if not r.get("long_fix_speed")]
                self.panel.refresh()
                if rest:
                    self.panel.status.setText(f"Đã tăng tốc {len(ok)} câu · còn phải tự sửa: {', '.join(rest)} "
                                              "(sửa lời / cho tràn / giữ lời gốc) rồi dựng lại")
                    return
            elif choice == "allow":
                for r in longs:
                    self.panel._try("remake_dub_line", {"rid": self.panel.rid, "id": r["id"], "long_ok": True})
            else:
                return
        self._submit("dub_mix", "local_dub_mix")

    def _ask_long(self, longs: list[dict]) -> str | None:
        """Hộp chọn cách xử lý câu dài hơn cảnh -> 'speed' | 'allow' | None (để tôi sửa). Không bao giờ tự cắt chữ."""
        txt = "\n".join(f"• {r['id']} ({_fmt(r['start'])}): thừa {(r['fit'] or {}).get('overflow', 0):.2f}s — "
                        + (f"tăng tốc {r['long_fix_speed']} sẽ vừa" if r.get("long_fix_speed")
                           else "tăng tốc tối đa vẫn không vừa") for r in longs)
        box = QMessageBox(self.panel)
        box.setWindowTitle("Câu dài hơn cảnh")
        box.setText(f"{len(longs)} câu dài hơn cảnh. Phần mềm KHÔNG tự cắt chữ — chọn cách xử lý:\n\n{txt}\n\n"
                    "Hoặc bấm 'Để tôi sửa' rồi sửa lời / tốc độ / giữ lời gốc cho từng câu.")
        b_speed = box.addButton("Tăng tốc các câu này (nếu được)", QMessageBox.ButtonRole.ActionRole)
        b_allow = box.addButton("Cho tràn, giữ đủ lời", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Để tôi sửa", QMessageBox.ButtonRole.RejectRole)
        self.last_dialog = box
        box.exec()
        return {id(b_speed): "speed", id(b_allow): "allow"}.get(id(box.clickedButton()))

    def play_latest(self):
        d = self.panel.data() or {}
        v = next((x for x in reversed(d.get("versions", [])) if x.get("kind") == "dub_mix" and x.get("path")), None)
        if v and Path(v["path"]).exists():
            self.last_played = v["path"]
            self._play(v["path"])
        else:
            QMessageBox.information(self.panel, "Lồng tiếng", "Chưa có bản xem trước. Bấm 'Dựng bản xem trước'.")

    def cancel(self):
        for j in reversed(self._jobs()):
            if j["kind"] in DUB_KINDS and j["state"] not in FINAL:
                self.panel._try("remake_job_control", {"rid": self.panel.rid, "job": j["id"], "action": "cancel"},
                                "Đã yêu cầu hủy lồng tiếng")
                return

    # ---------------------------------------------------------------- giọng của tôi (Phase 3A)
    def _refresh_my_voice(self):
        from ..remake.dubbing import my_voice as MV
        try:
            st = MV.status()
        except Exception as e:
            self.my_voice_info.setText(f"Giọng của tôi: không đọc được trạng thái ({e})")
            return
        lo, s = st["lora"], st["settings"]
        if lo.get("available"):
            head = f"Giọng của tôi: LoRA {lo['checkpoint']} đã nghiệm thu · từ điển v{lo.get('lexicon_version') or 0:04d}"
        else:
            head = f"Giọng của tôi (LoRA): {lo.get('reason')}"
        flags = ", ".join(lab for k, lab in (("lora_video", "LoRA"), ("myclone_video", "clone tức thì"),
                                             ("lexicon_all_voices", "từ điển cho mọi giọng")) if s[k])
        txt = head + (f" · ĐÃ DUYỆT cho video: {flags}" if flags else " · CHƯA duyệt cho lồng tiếng/video (chỉ nghe thử)")
        if st["test_override"]:
            txt += f" · ⚠ CÔNG TẮC KIỂM THỬ: {', '.join(st['test_override'])}"
        self.my_voice_info.setText(txt)

    def preview_my_voice(self):
        """Mở khu nghe thử của Voice Studio với lời câu đang chọn (giọng thật / clone / clone+từ điển / LoRA, A/B cân âm
        lượng). Chỉ nghe — không gắn vào kịch bản hay video."""
        from ..voicestudio import store as VS
        from .voice_eval_dialog import VoiceEvalDialog
        profs = VS.list_profiles()
        if not profs:
            QMessageBox.information(self.panel, "Giọng của tôi", "Chưa có hồ sơ giọng (Voice Studio).")
            return
        lid = self.selected_line()
        row = next((r for r in self._rows if r["id"] == lid), None)
        dlg = VoiceEvalDialog(VS.VoiceProfile.open(profs[0]["id"]), self.panel)
        if row and (row.get("text") or "").strip():
            dlg.text.setPlainText(row["text"])
        self.last_dialog = dlg
        dlg.show()

    def my_voice_settings(self):
        dlg = MyVoiceDialog(self)
        self.last_dialog = dlg
        dlg.exec()
        self._refresh_my_voice()
        if self.panel.rid:
            self.panel.refresh()

    # ---------------------------------------------------------------- hiển thị
    def _fill_voice_combo(self, combo, voices, refs, current, allow_default):
        combo.blockSignals(True)
        combo.clear()
        if allow_default:
            combo.addItem("(giọng mặc định)", "")
        for v in voices:
            combo.addItem(f"{v['id']} · {v.get('description', '')}", v["id"])
        for r in refs:
            combo.addItem(f"Clone: {r['subject']} (cần đồng ý giọng nói)", f"clone:{r['id']}")
        from ..remake.dubbing import my_voice as MV
        try:
            mine = MV.options()
        except Exception:
            mine = []
        for o in mine:
            combo.addItem(o["label"], o["id"])
        if current and MV.is_mine(current) and combo.findData(current) < 0:
            combo.addItem("Giọng của tôi — CHƯA DUYỆT / ĐÃ TẮT (chọn lại giọng khác)", current)   # trung thực, không giấu
        i = combo.findData(current or "")
        combo.setCurrentIndex(i if i >= 0 else 0)
        combo.blockSignals(False)

    def _load_line(self, status_only: bool = False):
        """status_only: chỉ cập nhật bản giọng / trạng thái / câu dài — KHÔNG đụng ô lời bạn đang gõ dở."""
        lid = self.selected_line()
        row = next((r for r in self._rows if r["id"] == lid), None)
        if not row:
            return
        self._loading = True
        if not status_only:
            self.line_text.setPlainText(row["text"] or "")
            self._fill_voice_combo(self.line_voice, self._voices, self._refs, row.get("voice"), True)
            self.line_speed.setValue(float(row.get("speed") or 0))
            self.line_keep.setChecked(row["mode"] == "keep")
        self.line_take.clear()
        if row.get("take_path"):
            self.line_take.addItem(f"Đang dùng · {row.get('take_duration')}s · {row.get('take_created') or ''}",
                                   row["take_path"])
        for i, h in enumerate(row.get("take_history") or []):
            if h.get("usable") and h.get("path") and Path(h["path"]).exists():
                self.line_take.addItem(f"Bản trước {i + 1} · {h.get('duration')}s · {h.get('created') or ''}", h["path"])
        if row["mode"] == "keep":
            st = "Giữ lời gốc"
        elif row["stale"]:
            st = "Cần tạo giọng (lời / giọng đã đổi)"
        else:
            st = "✓ ĐÃ CHỐT — sẽ dùng khi xuất video" if row.get("confirmed") else "Chưa chốt — nghe thử rồi bấm '✓ Chốt câu này'"
        self.line_state.setText(st)
        ft = row.get("fit") or {}
        is_long = ft.get("status") == "long" and row["mode"] == "dub"
        self.long_info.setText(("⚠ " + (ft.get("note") or "") + (" · ĐÃ CHO TRÀN (giữ đủ lời)" if row.get("long_ok") else ""))
                               if is_long else "")
        self.btn_long_speed.setEnabled(bool(is_long and row.get("long_fix_speed")))
        self.btn_long_ok.setEnabled(bool(is_long and not row.get("long_ok")))
        self._loading = False

    def refresh(self, d: dict | None, jobs: list[dict]) -> str:
        from ..remake.dubbing import tts_env
        st = tts_env.status()
        self._voices = tts_env.voices()
        if st.get("test_double"):
            self.env.setText("⚠ WORKER GIẢ (kiểm thử) — không phải giọng AI thật")
        elif st["ready"]:
            sm = st.get("smoke") or {}
            self.env.setText(f"Giọng AI trên máy: {tts_env.ENGINE['name']} · {tts_env.ENGINE['license']} · "
                             f"{len(self._voices)} giọng · chạy thử RTF {sm.get('rtf')} · không dùng mạng/GPU")
        else:
            self.env.setText(f"✖ {st['reason']}")
        self._refresh_my_voice()
        if not d:
            self.table.setRowCount(0)
            self._rows = []
            self.summary.setText("")
            self.bar.setValue(0)
            self.bar.setFormat("—")
            return "Chưa bắt đầu"
        dj = [j for j in jobs if j["kind"] in DUB_KINDS]
        last = dj[-1] if dj else None
        if last:
            from ..remake.jobs import STATE_LABELS
            self.bar.setValue(int(float(last.get("progress") or 0) * 1000))
            msg = (last.get("error") or {}).get("msg") or last.get("message") or ""
            self.bar.setFormat(f"{'Tạo giọng' if last['kind'] == 'dub_tts' else 'Dựng bản'} · "
                               f"{STATE_LABELS[last['state']]} · %p% · {msg[:90]}")
        if self.pending_play:
            jid, lid = self.pending_play
            j = next((x for x in jobs if x["id"] == jid), None)
            if j and j["state"] in FINAL:
                self.pending_play = None
                if j["state"] == "preview_ready":
                    self._play_line(lid)
        dub = d.get("dub")
        if not dub:
            self.table.setRowCount(0)
            self._rows = []
            self._refs = []
            self.summary.setText("Chưa có kịch bản. Chạy phân tích AI (khu 7) rồi bấm 'Lấy lời từ phân tích'.")
            return "Cần kịch bản" if d.get("analysis") else "Cần phân tích AI trước"
        show = self.panel.ex("remake_dub_show", {"rid": self.panel.rid})
        self._rows, self._refs = show["lines"], show["voice_refs"]
        s = show["settings"]
        self._loading = True
        self._fill_voice_combo(self.voice, self._voices, self._refs, s.get("voice"), False)
        self.speed.setValue(float(s.get("speed") or 1.0))
        self.background.setCurrentIndex(max(0, self.background.findData(s.get("background") or "duck")))
        self.duck.setValue(float(s.get("duck_db") or -20))
        self._loading = False
        sig = tuple((r["id"], r["text"], r["mode"], r["stale"], r.get("voice"), (r["fit"] or {}).get("status"),
                     r.get("confirmed"), r.get("take_path"), r.get("long_ok"), r.get("speed")) for r in self._rows)
        if sig != self._sig:
            self._sig = sig
            sel = self.selected_line()
            t = self.table
            t.setRowCount(len(self._rows))
            for i, r in enumerate(self._rows):
                if r["mode"] == "keep":
                    state = "giữ lời gốc"
                elif not (r["text"] or "").strip():
                    state = "lời trống"
                elif r["stale"]:
                    state = "cần tạo giọng"
                else:
                    ft = r["fit"] or {}
                    state = {"ok": "✔ vừa", "short": "✔ ngắn hơn", "long": "⚠ dài"}.get(ft.get("status"), "?")
                    state += f" · {ft.get('out_duration')}s/{ft.get('slot')}s"
                    if ft.get("status") == "long":
                        state += " · đã cho tràn" if r.get("long_ok") else " · CẦN CHỌN CÁCH XỬ LÝ"
                    state = ("✓ ĐÃ CHỐT · " if r.get("confirmed") else "chưa chốt · ") + state
                    if ft.get("note"):
                        state += f"\n{ft['note']}"
                cells = [r["id"] + f"\n{r['scene']}", f"{_fmt(r['start'])}→{_fmt(r['end'])}", r["orig"] or "",
                         r["text"] or "", (r["voice_effective"] or "").replace("clone:", "clone "), state]
                for c, val in enumerate(cells):
                    it = QTableWidgetItem(val)
                    it.setData(Qt.ItemDataRole.UserRole, r["id"])
                    it.setToolTip(val)
                    t.setItem(i, c, it)
                if r["id"] == sel:
                    t.setCurrentCell(i, 0)
            t.resizeRowsToContents()
            self._load_line(status_only=True)
        self._refresh_timeline_info()
        sm = show["summary"]
        self.summary.setText(f"{sm['to_dub']}/{sm['lines']} câu lồng tiếng · {sm['need_tts']} cần tạo giọng · "
                             f"đã chốt {sm['confirmed']}/{sm['to_dub']} · {sm['too_long']} câu dài hơn cảnh"
                             + (f" · đã xuất {len(show['exports'])} lần" if show.get("exports") else "")
                             + ("" if st["ready"] else " · chưa cài VieNeu-TTS: tools\\cai_giong_vieneu.bat"))
        if last and last["state"] in ("processing", "validating", "ready") and last.get("pid"):
            return f"Đang {'tạo giọng' if last['kind'] == 'dub_tts' else 'dựng'} · {int(float(last.get('progress') or 0) * 100)}%"
        if not st["ready"]:
            return "Chưa cài giọng đọc VieNeu"
        if sm["need_tts"]:
            return f"{sm['need_tts']} câu cần tạo giọng"
        mixes = [v for v in d.get("versions", []) if v.get("kind") == "dub_mix"]
        return f"Đủ giọng · {len(mixes)} bản xem trước" + (f" · {sm['too_long']} câu dài" if sm["too_long"] else "")


class MyVoiceDialog(QDialog):
    """Duyệt / tắt "giọng của tôi" cho lồng tiếng + video. Bật cần gõ TOI DUYET; tắt = quay lại giọng cũ (không cần gõ).
    Không đổi giọng mặc định của dự án nào — vẫn phải chọn giọng trong từng dự án."""

    def __init__(self, section: "DubSection"):
        super().__init__(section.panel)
        from ..remake.dubbing import my_voice as MV
        self.MV, self.section = MV, section
        self.setWindowTitle("Giọng của tôi trong lồng tiếng / video")
        v = QVBoxLayout(self)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        self.boxes = {}
        for k in MV.FLAGS:
            b = QCheckBox(MV.FLAG_LABELS[k])
            self.boxes[k] = b
            v.addWidget(b)
        f = QFormLayout()
        self.lora_speed = QDoubleSpinBox()
        self.lora_speed.setRange(0.8, 1.25)
        self.lora_speed.setSingleStep(0.05)
        self.lora_speed.setToolTip("Chỉ áp cho câu không đặt tốc độ riêng. 0,9 là giá trị THỬ NGHIỆM (LoRA đo nhanh hơn "
                                   "giọng thật ~16%) — nghe và kiểm khớp cảnh trước khi dùng")
        f.addRow("Tốc độ mặc định giọng LoRA (thử nghiệm)", self.lora_speed)
        v.addLayout(f)
        r = QHBoxLayout()
        r.addWidget(_btn("Lưu", self.save, primary=True))
        r.addWidget(_btn("Quay lại giọng cũ (tắt hết)", self.rollback))
        r.addWidget(_btn("Đóng", self.reject))
        v.addLayout(r)
        self.load()
        self.resize(620, 300)

    def load(self):
        st = self.MV.status()
        lo, mc = st["lora"], st["myclone"]
        lines = [f"<b>LoRA:</b> {('✔ ' + lo['checkpoint'] + ' (nghiệm thu ' + str(lo.get('since')) + ')') if lo.get('available') else '✖ ' + str(lo.get('reason'))}",
                 f"<b>Clone tức thì của tôi:</b> {'✔ dùng được' if mc.get('available') else '✖ ' + str(mc.get('reason'))}",
                 f"<b>Từ điển phát âm:</b> v{(lo.get('lexicon_version') or mc.get('lexicon_version') or 0):04d}",
                 "Bật = cho phép CHỌN giọng này trong lồng tiếng (giọng mặc định của dự án không tự đổi). "
                 "Giọng LoRA tự cắt khoảng lặng thừa đầu/cuối câu."]
        if st["test_override"]:
            lines.append(f"⚠ Đang có công tắc KIỂM THỬ: {', '.join(st['test_override'])}")
        self.info.setText("<br>".join(lines))
        for k, b in self.boxes.items():
            b.setChecked(bool(st["settings"][k]))
        self.lora_speed.setValue(float(st.get("lora_speed") or 0.9))

    def save(self):
        cur = self.MV.settings()
        ch = {k: b.isChecked() for k, b in self.boxes.items() if b.isChecked() != cur[k]}
        if abs(self.lora_speed.value() - cur["lora_speed"]) > 1e-6:
            self.MV.set_lora_speed(self.lora_speed.value(), "chủ giọng đổi trong khu Lồng tiếng")
        if not ch:
            self.accept()
            return
        confirm = ""
        if any(ch.values()):
            confirm, ok = QInputDialog.getText(self, "Duyệt giọng của tôi cho video",
                                               "Chỉ bật khi BẠN đã nghe và đồng ý dùng giọng này trong video.\n"
                                               f"Gõ: {self.MV.APPROVE_PHRASE}")
            if not ok:
                return
        try:
            self.MV.set_flags(ch, "chủ giọng đổi trong khu Lồng tiếng", confirm)
        except Exception as e:
            QMessageBox.warning(self, "Chưa lưu", str(e))
            self.load()
            return
        self.accept()

    def rollback(self):
        self.MV.rollback("quay lại giọng cũ (khu Lồng tiếng)")
        self.load()
        QMessageBox.information(self, "Quay lại giọng cũ", "Đã tắt giọng của tôi cho lồng tiếng/video. Dự án đang chọn "
                                "giọng của tôi sẽ báo cần chọn lại giọng cũ; bản giọng cũ đã tạo vẫn được dùng lại.")
