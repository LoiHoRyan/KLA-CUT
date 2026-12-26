"""Cửa sổ VIDEO THAM CHIẾU & BẢNG PROMPT.

1. Chọn video mẫu trên máy hoặc dán link TikTok / YouTube / Facebook -> tải + đo nhịp.
2. "Phân tích bằng AI" (Gemini xem cả hình lẫn tiếng) -> điền bảng prompt theo mục.
3. Sửa từng ô -> "Dựng theo prompt" (dựng lại từ video gốc, xuất bản nháp) hoặc "Copy cho Codex".
   Lưu bảng thành mẫu để dùng lại cho video khác.
4. (Mốc 4) Tab "Thư viện phong cách": học Style Preset (AI LOCAL mặc định), quản lý, kết hợp, áp vào Dựng nhanh.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import style as ST
from .icons import icon


class ReferenceWindow(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Video tham chiếu & Bảng prompt")
        self.setWindowIcon(icon("reference"))
        self.resize(1180, 820)
        self.setModal(False)
        self.fields: dict = {}            # (mục, khóa) -> (kiểu, widget)
        self._msg = ""
        self._busy = False
        self._build()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(300)
        self.load_from_project()

    # ------------------------------------------------------------------ giao diện
    def _build(self):
        from PySide6.QtWidgets import QTabWidget
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        page = QWidget()
        self.tabs.addTab(page, "Bảng prompt (video tham chiếu)")
        from .style_library import StyleLibraryWidget
        self.lib = StyleLibraryWidget(self.main, self)
        self.tabs.addTab(self.lib, "Thư viện phong cách (Style Preset)")
        v = QVBoxLayout(page)
        v.setContentsMargins(4, 4, 4, 4)
        r1 = QHBoxLayout()
        self.b_file = QPushButton("  Chọn video…")
        self.b_file.setIcon(icon("film"))
        self.b_file.clicked.connect(self.pick_file)
        self.link = QLineEdit()
        self.link.setPlaceholderText("Dán link video tham chiếu: TikTok / YouTube / Facebook…")
        self.link.returnPressed.connect(self.fetch_link)
        self.b_link = QPushButton("Tải link")
        self.b_link.clicked.connect(self.fetch_link)
        r1.addWidget(self.b_file)
        r1.addWidget(self.link, 1)
        r1.addWidget(self.b_link)
        v.addLayout(r1)
        r2 = QHBoxLayout()
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Ghi chú cho AI (tùy chọn): video của bạn nói về gì, muốn học điểm nào của video mẫu…")
        self.b_ai = QPushButton("  Phân tích bằng AI")
        self.b_ai.setIcon(icon("sparkle", "#FFFFFF"))
        self.b_ai.setObjectName("primary")
        self.b_ai.clicked.connect(lambda: self.analyze(False))
        self.b_off = QPushButton("Chỉ đo nhịp (không AI)")
        self.b_off.clicked.connect(lambda: self.analyze(True))
        r2.addWidget(self.notes, 1)
        r2.addWidget(self.b_off)
        r2.addWidget(self.b_ai)
        v.addLayout(r2)

        sp = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        self.sheet = QLabel("Chưa có video tham chiếu")
        self.sheet.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sheet.setMinimumSize(260, 300)
        self.sheet.setObjectName("hint")
        self.facts = QLabel("")
        self.facts.setWordWrap(True)
        self.facts.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lv.addWidget(self.sheet, 1)
        lv.addWidget(self.facts)
        sp.addWidget(left)

        form_host = QWidget()
        fv = QVBoxLayout(form_host)
        fv.setContentsMargins(0, 0, 0, 0)
        for sec, label, fields in ST.SECTIONS:
            box = QGroupBox(label)
            fl = QFormLayout(box)
            for key, lab, typ, opts, hint in fields:
                w = self._make_field(sec, key, typ, opts, hint)
                fl.addRow(lab, w if not isinstance(w, tuple) else w[0])
            fv.addWidget(box)
        box = QGroupBox("Cấu trúc cảnh của video mẫu (AI áp theo tỷ lệ vào video của bạn)")
        bv = QVBoxLayout(box)
        self.table = QTableWidget(0, len(ST.SCENE_COLS))
        self.table.setHorizontalHeaderLabels([c[1] for c in ST.SCENE_COLS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(220)
        for i, wd in enumerate((54, 54, 110, 170, 190)):
            self.table.setColumnWidth(i, wd)
        bv.addWidget(self.table)
        rb = QHBoxLayout()
        b_add, b_del = QPushButton("+ Thêm cảnh"), QPushButton("− Xóa cảnh")
        b_add.clicked.connect(lambda: self._add_row({}))
        b_del.clicked.connect(self._del_rows)
        rb.addWidget(b_add)
        rb.addWidget(b_del)
        rb.addStretch(1)
        bv.addLayout(rb)
        fv.addWidget(box)
        box = QGroupBox("Ghi chú thêm (yêu cầu riêng của bạn, AI sẽ làm theo)")
        gv = QVBoxLayout(box)
        self.extra = QPlainTextEdit()
        self.extra.setPlaceholderText("vd. đổi màu nhấn sang hồng, thêm logo KLACUT ở cuối, không dùng sticker…")
        self.extra.setFixedHeight(80)
        gv.addWidget(self.extra)
        fv.addWidget(box)
        fv.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(form_host)
        sp.addWidget(sc)
        sp.setSizes([300, 880])
        v.addWidget(sp, 1)

        r3 = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        b_open, b_save = QPushButton("Mở mẫu…"), QPushButton("Lưu thành mẫu…")
        b_open.clicked.connect(self.open_style)
        b_save.clicked.connect(self.save_style)
        b_codex = QPushButton("Copy cho Codex")
        b_codex.clicked.connect(self.copy_codex)
        self.ck_ai = QCheckBox("AI thêm chữ & đồ họa")
        self.ck_ai.setChecked(True)
        self.ck_ai.setToolTip("Bỏ chọn = chỉ dựng phần cơ bản (cắt, phụ đề, nhạc, chuyển cảnh, SFX), không tốn lượt AI")
        self.b_apply = QPushButton("  Dựng theo prompt")
        self.b_apply.setIcon(icon("render", "#FFFFFF"))
        self.b_apply.setObjectName("primary")
        self.b_apply.clicked.connect(self.apply)
        r3.addWidget(self.status, 1)
        for b in (b_open, b_save, b_codex, self.ck_ai, self.b_apply):
            r3.addWidget(b)
        v.addLayout(r3)

    def _make_field(self, sec, key, typ, opts, hint):
        opts = ST.options(sec, key) or opts
        if typ == "text":
            w = QLineEdit()
            w.setPlaceholderText(hint or "")
        elif typ == "long":
            w = QPlainTextEdit()
            w.setPlaceholderText(hint or "")
            w.setFixedHeight(64)
        elif typ == "enum":
            w = QComboBox()
            w.addItems(list(opts or []))
        elif typ == "bool":
            w = QCheckBox()
        elif typ == "num":
            w = QDoubleSpinBox()
            w.setRange(0, 9999)
            w.setDecimals(2)
            w.setSingleStep(0.05 if key in ("zoom_xen_ke", "nhac_am_luong") else 0.5)
        elif typ == "color":
            host = QWidget()
            h = QHBoxLayout(host)
            h.setContentsMargins(0, 0, 0, 0)
            e = QLineEdit()
            e.setMaximumWidth(110)
            sw = QPushButton("")
            sw.setFixedSize(28, 22)

            def pick(_=False, e=e):
                c = QColorDialog.getColor(QColor(e.text() or "#FFFFFF"), self, "Chọn màu")
                if c.isValid():
                    e.setText(c.name().upper())

            def paint(txt, sw=sw):
                sw.setStyleSheet(f"background:{txt}; border:1px solid #555; border-radius:4px;")
            sw.clicked.connect(pick)
            e.textChanged.connect(paint)
            h.addWidget(e)
            h.addWidget(sw)
            h.addStretch(1)
            self.fields[(sec, key)] = (typ, e)
            return (host,)
        else:                                       # multi
            w = QLineEdit()
            w.setPlaceholderText("cách nhau dấu phẩy")
            w.setToolTip("Chọn trong: " + ", ".join(opts or []))
        self.fields[(sec, key)] = (typ, w)
        return w

    # ------------------------------------------------------------------ đổ dữ liệu
    def set_board(self, board: dict):
        b = ST.normalize(board)
        for (sec, key), (typ, w) in self.fields.items():
            val = b[sec][key]
            if typ in ("text", "color"):
                w.setText(str(val))
            elif typ == "long":
                w.setPlainText(str(val))
            elif typ == "enum":
                i = w.findText(str(val))
                w.setCurrentIndex(max(0, i))
            elif typ == "bool":
                w.setChecked(bool(val))
            elif typ == "num":
                w.setValue(float(val or 0))
            else:
                w.setText(", ".join(val))
        self.table.setRowCount(0)
        for r in b["cau_truc"]:
            self._add_row(r)
        self.extra.setPlainText(b.get("ghi_chu_them") or "")

    def board(self) -> dict:
        b: dict = {s: {} for s, _, _ in ST.SECTIONS}
        for (sec, key), (typ, w) in self.fields.items():
            if typ in ("text", "color"):
                b[sec][key] = w.text()
            elif typ == "long":
                b[sec][key] = w.toPlainText()
            elif typ == "enum":
                b[sec][key] = w.currentText()
            elif typ == "bool":
                b[sec][key] = w.isChecked()
            elif typ == "num":
                b[sec][key] = w.value()
            else:
                b[sec][key] = [x.strip() for x in w.text().split(",") if x.strip()]
        rows = []
        for i in range(self.table.rowCount()):
            row = {}
            for j, (k, _) in enumerate(ST.SCENE_COLS):
                it = self.table.item(i, j)
                row[k] = it.text() if it else ""
            if any(str(x).strip() for x in row.values()):
                rows.append(row)
        b["cau_truc"] = rows
        b["ghi_chu_them"] = self.extra.toPlainText()
        old = (self.main.proj or {}).get("style") or {}
        if "_nguon" in old:
            b["_nguon"] = old["_nguon"]
        return ST.normalize(b)

    def _add_row(self, r: dict):
        i = self.table.rowCount()
        self.table.insertRow(i)
        for j, (k, _) in enumerate(ST.SCENE_COLS):
            v = r.get(k, "")
            if k in ("tu", "den") and v != "":
                v = f"{float(v):.1f}"
            self.table.setItem(i, j, QTableWidgetItem(str(v)))

    def _del_rows(self):
        rows = sorted({ix.row() for ix in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)

    def load_from_project(self):
        p = self.main.proj or {}
        ref = p.get("reference") or {}
        self.show_reference(ref)
        self.set_board(p.get("style") or {})
        src = (p.get("style") or {}).get("_nguon") or {}
        if src.get("model"):
            self.status.setText(f"Bảng prompt từ: {src.get('title') or ''} ({src.get('model')})")

    def show_reference(self, ref: dict):
        f = ref.get("facts") or {}
        sheet = f.get("sheet")
        if sheet and Path(sheet).exists():
            pm = QPixmap(sheet)
            self.sheet.setPixmap(pm.scaledToWidth(min(300, max(200, pm.width())),
                                                  Qt.TransformationMode.SmoothTransformation))
        elif not ref:
            self.sheet.setText("Chưa có video tham chiếu\n\nChọn file hoặc dán link ở trên")
        if f:
            lines = [f"<b>{ref.get('title') or Path(ref.get('path', '')).name}</b>",
                     f"Dài {f.get('duration')}s · {f.get('aspect')} · {f.get('shots')} cảnh",
                     f"Cảnh TB {f.get('shot_avg')}s · {f.get('cuts_per_min')} cắt/phút"]
            if f.get("bpm"):
                lines.append(f"Nhạc ~{f['bpm']} BPM" + (f" · {int(f.get('cuts_on_beat', 0) * 100)}% cắt trúng beat"
                                                       if f.get("cuts_on_beat") is not None else ""))
            self.facts.setText("<br>".join(lines))

    # ------------------------------------------------------------------ việc nền
    def _say(self, s: str):
        self._msg = s

    def _poll(self):
        if self._msg:
            self.status.setText(self._msg)
            self._msg = ""

    def _run(self, title: str, fn, done):
        if self._busy:
            QMessageBox.information(self, "Đang bận", "Đợi việc trước chạy xong đã.")
            return
        if not self.main.sess:
            QMessageBox.information(self, title, "Mở hoặc tạo dự án trước (Tệp → Dự án mới).")
            return
        self._busy = True
        for b in (self.b_ai, self.b_off, self.b_apply, self.b_link, self.b_file):
            b.setEnabled(False)
        self.status.setText(title + "…")

        def finish(res, err):
            self._busy = False
            for b in (self.b_ai, self.b_off, self.b_apply, self.b_link, self.b_file):
                b.setEnabled(True)
            self.main.reload()
            if err:
                self.status.setText("Lỗi: " + str(err)[:200])
                QMessageBox.warning(self, title, str(err))
                return
            done(res)
        self.main.run_async(fn, finish)

    def pick_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Chọn video tham chiếu", "",
                                           "Video (*.mp4 *.mov *.mkv *.webm *.avi *.m4v);;Tất cả (*.*)")
        if f:
            self._add(f)

    def fetch_link(self):
        u = self.link.text().strip()
        if u:
            self._add(u)

    def _add(self, source: str):
        from .. import reference as R
        sess = self.main.sess

        def work():
            meta = R.add(source, on_progress=self._say)
            sess.execute("reference_set", {"reference": meta}, actor="user")
            return meta

        def done(meta):
            self.show_reference(meta)
            self.status.setText("Đã có video tham chiếu. Bấm 'Phân tích bằng AI' để điền bảng prompt.")
        self._run("Đang lấy video tham chiếu", work, done)

    def analyze(self, offline: bool):
        if not ((self.main.proj or {}).get("reference") or {}).get("path"):
            QMessageBox.information(self, "Phân tích", "Chọn video hoặc dán link tham chiếu trước.")
            return
        sess, notes = self.main.sess, self.notes.text().strip()

        def work():
            from ..commands import REGISTRY, Ctx
            ctx = Ctx(sess, sess.load(), "user")
            ctx.progress = self._say
            return REGISTRY["reference_analyze"].func(ctx, notes=notes, offline=offline)

        def done(r):
            self.set_board((self.main.proj or {}).get("style") or {})
            self.status.setText(f"Xong ({r.get('model')}): {r.get('scenes', 0)} cảnh. Sửa bảng rồi bấm 'Dựng theo prompt'.")
        self._run("AI đang phân tích video tham chiếu", work, done)

    def _save_board_to_project(self) -> dict:
        b = self.board()
        self.main.sess.execute("reference_set", {"style": b}, actor="user")
        return b

    def apply(self):
        if not self.main.sess:
            return
        full = self.ck_ai.isChecked()
        try:
            self._save_board_to_project()
        except Exception as e:
            QMessageBox.warning(self, "Bảng prompt", str(e))
            return
        sess = self.main.sess

        def work():
            from ..commands import REGISTRY, Ctx
            ctx = Ctx(sess, sess.load(), "user")
            ctx.progress = self._say
            return REGISTRY["style_apply"].func(ctx, mode="full" if full else "base", export=True, draft=True)

        def done(r):
            msg = " · ".join(r.get("steps", [])[:6])
            self.status.setText(("Đã dựng phần cơ bản; bước AI thêm chữ/đồ họa gặp lỗi. "
                                 if r.get('agent_error') else "Dựng xong. ") + msg[:200])
            out = r.get("out")
            if out and getattr(self.main, "player", None):
                from PySide6.QtCore import QUrl
                self.main.draft_path, self.main.draft_rev = out, self.main.proj["revision"]
                self.main.mon_stack.setCurrentIndex(1)
                self.main.player.setSource(QUrl.fromLocalFile(out))
                self.main.player.play()
            if r.get('agent_error'):
                box = QMessageBox(self)
                box.setWindowTitle('Chưa hoàn tất bước AI')
                box.setIcon(QMessageBox.Icon.Warning)
                box.setText('Bước AI chưa hoàn tất. Phần dựng cơ bản vẫn được giữ.\nBấm “Show Details…” để xem lỗi từng API.')
                box.setDetailedText(str(r['agent_error']))
                box.exec()
            elif r.get("agent"):
                QMessageBox.information(self, "Kết quả bước AI", str(r["agent"])[:1500])
        self._run("Đang dựng theo bảng prompt", work, done)

    def copy_codex(self):
        from ..commands_ref import codex_prompt
        txt = codex_prompt(self.board())
        if self.main.sess:
            try:
                self._save_board_to_project()
            except Exception:
                pass
        QGuiApplication.clipboard().setText(txt)
        self.status.setText("Đã copy. Mở Codex trong thư mục dự án và dán (Ctrl+V).")

    def save_style(self):
        b = self.board()
        name, ok = QInputDialog.getText(self, "Lưu thành mẫu", "Tên mẫu:", text=b["tong_quan"]["ten"])
        if ok and name.strip():
            f = ST.save(b, name.strip())
            self.status.setText(f"Đã lưu mẫu: {f.name}")

    def open_style(self):
        items = ST.list_styles()
        if not items:
            QMessageBox.information(self, "Mở mẫu", "Chưa có mẫu nào. Phân tích 1 video rồi bấm 'Lưu thành mẫu…'.")
            return
        labels = [f"{x['name']}  —  {x['the_loai']}" for x in items]
        sel, ok = QInputDialog.getItem(self, "Mở mẫu", "Chọn mẫu:", labels, 0, False)
        if ok:
            b = ST.load(items[labels.index(sel)]["file"])
            self.set_board(b)
            if self.main.sess:
                self.main.sess.execute("reference_set", {"style": b}, actor="user")
            self.status.setText(f"Đã nạp mẫu: {b['tong_quan']['ten']}")

    def closeEvent(self, e):
        try:
            if self.main.sess and not self._busy:
                self._save_board_to_project()
        except Exception:
            pass
        super().closeEvent(e)
