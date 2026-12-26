"""Cửa sổ "Phân tầng theo từ khóa" (tab Phụ đề & giọng): nhập danh sách từ / cụm từ làm chữ to (tầng 2),
xem trước từng thẻ rồi áp dụng toàn bộ = 1 bước Hoàn tác. Chạy local, không AI, không chạy lại Whisper."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import caption_keywords as CK

MAX_ROWS = 1500                                   # xem trước tối đa (video dài hàng nghìn thẻ vẫn mở nhanh)


class CaptionKeywordDialog(QDialog):
    def __init__(self, main, parent=None):
        super().__init__(parent or (main if isinstance(main, QWidget) else None))
        self.main = main
        self.setObjectName("captionKeywordDialog")
        self.setWindowTitle("Phân tầng theo từ khóa")
        self.setMinimumSize(560, 520)
        self.resize(1100, 760)
        self.setSizeGripEnabled(True)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)          # cửa sổ kéo dãn / phóng to được
        saved = CK.load_saved()
        outer = QVBoxLayout(self)
        self.split = QSplitter(Qt.Vertical)
        self.split.setObjectName("kwSplitter")
        self.split.setChildrenCollapsible(False)
        top = QWidget()
        v = QVBoxLayout(top)
        v.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("Từ / cụm từ trong danh sách → chữ TO (tầng 2). Mọi chữ khác → chữ nhỏ (tầng 1). Thẻ không có "
                      "từ khóa chỉ hiện tầng 1. Không đổi chữ, thời gian, số thẻ, mẫu phụ đề. Phân cách bằng dấu "
                      "phẩy hoặc xuống dòng.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        v.addWidget(hint)
        self.kw_edit = QPlainTextEdit()
        self.kw_edit.setObjectName("kwEdit")
        self.kw_edit.setPlaceholderText("vd.  miễn phí, key, KLACUT, AI, 2000 anh em, lấy tiền, free")
        self.kw_edit.setPlainText(", ".join(saved["keywords"]))
        self.kw_edit.setMinimumHeight(70)
        self.kw_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)   # kéo dãn theo thanh chia
        v.addWidget(self.kw_edit)

        opts = QGridLayout()
        opts.setHorizontalSpacing(18)
        self.cb_case = QCheckBox("Không phân biệt chữ hoa / thường")
        self.cb_case.setChecked(saved["case_insensitive"])
        self.cb_accent = QCheckBox("Khớp cả khi khác dấu (gõ \"mien phi\" vẫn khớp \"miễn phí\")")
        self.cb_accent.setChecked(saved["accent_insensitive"])
        st = (getattr(main, "proj", None) or {}).get("captions", {}).get("style", {})
        self._upper0 = bool(st.get("main_upper", True))
        self.cb_upper = QCheckBox("Viết hoa chữ tầng 2")
        self.cb_upper.setChecked(self._upper0)
        self.cb_upper.setToolTip("Đang theo mẫu phụ đề hiện tại. Đổi ô này mới thay đổi kiểu viết hoa của mẫu.")
        self.rb_replace = QRadioButton("Thay thế phân tầng cũ")
        self.rb_keep = QRadioButton("Giữ phân tầng cũ, chỉ thêm từ khóa")
        self.rb_replace.setToolTip("Chỉ từ khóa là chữ to; thẻ không có từ khóa chỉ hiện tầng 1")
        self.rb_keep.setToolTip("Giữ chữ to cũ (AI / sửa tay), thêm từ khóa thành chữ to; câu không có từ khóa giữ nguyên")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_replace)
        grp.addButton(self.rb_keep)
        (self.rb_keep if saved["mode"] == "keep" else self.rb_replace).setChecked(True)
        for w in (self.cb_case, self.cb_accent, self.cb_upper, self.rb_replace, self.rb_keep):
            w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        opts.addWidget(self.cb_case, 0, 0)
        opts.addWidget(self.cb_upper, 0, 1)
        opts.addWidget(self.cb_accent, 1, 0, 1, 2)
        opts.addWidget(self.rb_replace, 2, 0)
        opts.addWidget(self.rb_keep, 2, 1)
        v.addLayout(opts)

        bl = QGridLayout()
        self.b_preview = QPushButton("Xem trước")
        self.b_apply = QPushButton("Áp dụng toàn bộ")
        self.b_apply.setObjectName("primary")
        self.b_save = QPushButton("Lưu danh sách từ khóa")
        self.b_clear = QPushButton("Xóa danh sách")
        self.b_preview.clicked.connect(self.preview)
        self.b_apply.clicked.connect(self.apply)
        self.b_save.clicked.connect(self.save)
        self.b_clear.clicked.connect(self.clear)
        for i, b in enumerate((self.b_preview, self.b_apply, self.b_save, self.b_clear)):
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            bl.addWidget(b, i // 2 if self.width() < 700 else 0, i % 2 if self.width() < 700 else i)
        self._btn_grid = bl
        v.addLayout(bl)
        self.split.addWidget(top)
        bottom = QWidget()
        bv = QVBoxLayout(bottom)
        bv.setContentsMargins(0, 0, 0, 0)

        self.summary = QLabel("Bấm \"Xem trước\" để xem từng thẻ sẽ hiện thế nào.")
        self.summary.setWordWrap(True)
        self.summary.setObjectName("kwSummary")
        bv.addWidget(self.summary)
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Bắt đầu", "Tầng 1 (chữ nhỏ)", "Tầng 2 (chữ TO)", "Ghi chú"])
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setWordWrap(True)                                       # nội dung dài tự xuống dòng
        self.tbl.setTextElideMode(Qt.ElideNone)
        f = self.tbl.font()
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() + 1.5)                        # chữ bảng to hơn cho dễ nhìn
            self.tbl.setFont(f)
        hh = self.tbl.horizontalHeader()
        for c in range(4):
            hh.setSectionResizeMode(c, QHeaderView.Interactive)          # kéo cạnh tiêu đề để chỉnh độ rộng cột
        hh.setStretchLastSection(True)
        hh.setMinimumSectionSize(50)
        self._auto_cols = False
        self._user_cols = False                                          # người dùng đã tự kéo cột -> không tự chia lại
        hh.sectionResized.connect(self._on_section_resized)
        self._row_timer = QTimer(self)
        self._row_timer.setSingleShot(True)
        self._row_timer.setInterval(120)
        self._row_timer.timeout.connect(self.tbl.resizeRowsToContents)
        self.tbl.cellDoubleClicked.connect(self._jump)
        bv.addWidget(self.tbl, 1)
        self.split.addWidget(bottom)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([250, 450])
        outer.addWidget(self.split, 1)
        rb = QHBoxLayout()
        rb.addStretch(1)
        bc = QPushButton("Đóng")
        bc.clicked.connect(self.reject)
        rb.addWidget(bc)
        outer.addLayout(rb)
        self._starts: list[float] = []
        self.last = None

    # ------------------------------------------------------------------ bố cục: nút 2x2 khi cửa sổ hẹp
    def _fit_columns(self) -> None:
        if self._user_cols or not hasattr(self, "tbl"):
            return
        w = self.tbl.viewport().width()
        if w < 200:
            return
        c0 = 70
        c3 = max(130, int(w * 0.17))
        rest = max(200, w - c0 - c3)
        self._auto_cols = True
        try:
            for c, cw in enumerate((c0, rest // 2, rest - rest // 2)):
                self.tbl.setColumnWidth(c, cw)
        finally:
            self._auto_cols = False
        self._row_timer.start()

    def _on_section_resized(self, *_a) -> None:
        if not self._auto_cols:
            self._user_cols = True
        self._row_timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._fit_columns)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_columns()
        narrow = self.width() < 700
        btns = (self.b_preview, self.b_apply, self.b_save, self.b_clear)
        for b in btns:
            self._btn_grid.removeWidget(b)
        for i, b in enumerate(btns):
            self._btn_grid.addWidget(b, i // 2 if narrow else 0, i % 2 if narrow else i)

    # ------------------------------------------------------------------ dữ liệu
    def _args(self) -> dict:
        return {"keywords": CK.parse_keywords(self.kw_edit.toPlainText()),
                "case_insensitive": self.cb_case.isChecked(), "accent_insensitive": self.cb_accent.isChecked(),
                "mode": "keep" if self.rb_keep.isChecked() else "replace"}

    def _items(self):
        p = getattr(self.main, "proj", None)
        return (p or {}).get("captions", {}).get("items") or [], (p or {}).get("captions", {}).get("style") or {}

    def preview(self) -> dict | None:
        a = self._args()
        items, cs = self._items()
        if not items:
            QMessageBox.information(self, "Phân tầng theo từ khóa", "Chưa có phụ đề — tạo phụ đề trước.")
            return None
        if not a["keywords"]:
            QMessageBox.information(self, "Phân tầng theo từ khóa", "Danh sách từ khóa đang trống.")
            return None
        r = CK.plan(items, cs, **a)
        p = self.main.proj
        W, H = int(p["settings"].get("width", 1080)), int(p["settings"].get("height", 1920))
        st = dict(cs, main_upper=self.cb_upper.isChecked())
        warn = {round(w["start"], 3): "; ".join(w["reasons"]) for w in CK.safe_zone(r["items"], st, W, H)}
        cross = {c["start"]: f"\"{c['keyword']}\" vắt qua 2 thẻ" for c in r["cross"]}
        self.last = r
        rows = r["rows"]
        show = [x for x in rows if x["has_kw"]] + [x for x in rows if not x["has_kw"]]
        show = sorted(show[:MAX_ROWS], key=lambda x: x["start"])
        self.tbl.setRowCount(len(show))
        self._starts = []
        for i, x in enumerate(show):
            note = warn.get(round(x["start"], 3), "")
            for cs_ in cross:
                if x["start"] <= cs_ <= x["end"]:
                    note = (note + "; " if note else "") + cross[cs_]
            vals = [f"{x['start']:.2f}", x["tier1"], x["tier2"] or "— (chỉ tầng 1)", note]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 2 and x["tier2"]:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if note and c == 3:
                    it.setForeground(QColor("#E0A020"))
                self.tbl.setItem(i, c, it)
            self._starts.append(x["start"])
        self._fit_columns()
        self.tbl.resizeRowsToContents()
        miss = [k for k, n in r["hits"].items() if n == 0]
        txt = (f"{r['cards_kw']}/{r['cards']} thẻ có từ khóa · {sum(r['hits'].values())} lần khớp · "
               f"{r['changed']} câu sẽ đổi phân tầng")
        if miss:
            txt += f" · không tìm thấy: {', '.join(miss[:12])}" + ("…" if len(miss) > 12 else "")
        if r["cross"]:
            txt += f" · {len(r['cross'])} cụm vắt qua 2 thẻ (giữ nguyên thời gian, chưa tô — sửa tay bằng / trong ô SRT)"
        if warn:
            txt += f" · {len(warn)} thẻ cần lưu ý vùng an toàn (phần mềm tự thu nhỏ / xuống dòng)"
        if len(rows) > MAX_ROWS:
            txt += f" · bảng hiện {MAX_ROWS}/{len(rows)} thẻ (ưu tiên thẻ có từ khóa)"
        self.summary.setText(txt)
        return r

    def apply(self) -> None:
        a = self._args()
        if not a["keywords"]:
            QMessageBox.information(self, "Phân tầng theo từ khóa", "Danh sách từ khóa đang trống.")
            return
        items, _cs = self._items()
        if not items:
            QMessageBox.information(self, "Phân tầng theo từ khóa", "Chưa có phụ đề — tạo phụ đề trước.")
            return
        if self._srt_dirty() and QMessageBox.question(
                self, "Phân tầng theo từ khóa",
                "Ô SRT đang có chỉnh sửa CHƯA bấm \"Áp dụng văn bản phụ đề\". Áp dụng phân tầng sẽ hiện lại phụ đề "
                "theo dự án (bỏ phần sửa chưa áp dụng). Tiếp tục?") != QMessageBox.Yes:
            return
        args = dict(a)
        if self.cb_upper.isChecked() != self._upper0:
            args["main_upper"] = self.cb_upper.isChecked()
        r = self.main.run_cmd("captions_keyword_tiers", args)
        res = r.get("result", r) if isinstance(r, dict) else None
        if isinstance(res, dict):
            self._upper0 = self.cb_upper.isChecked()
            msg = (f"Đã phân tầng: {res.get('cards_with_keyword', 0)}/{res.get('cards', 0)} thẻ có từ khóa, "
                   f"{res.get('items_changed', 0)} câu đổi. Hoàn tác: Ctrl+Z.")
            if res.get("cross_count"):
                msg += f" {res['cross_count']} cụm vắt qua 2 thẻ chưa tô."
            if hasattr(self.main, "status_lbl"):
                self.main.status_lbl.setText(msg)
            self.summary.setText(msg)
            self.preview()

    def _srt_dirty(self) -> bool:
        ed = getattr(self.main, "cap_edit", None)
        p = getattr(self.main, "proj", None)
        if ed is None or not p or not hasattr(ed, "toPlainText"):
            return False
        from ..caption_cards import to_markup
        from ..subtitles import to_srt
        cur = to_srt([dict(it, text=to_markup(it)) for it in p["captions"]["items"]])
        return " ".join(ed.toPlainText().split()) != " ".join(cur.split())

    def save(self) -> None:
        a = self._args()
        try:
            path = CK.save_saved(a["keywords"], a["case_insensitive"], a["accent_insensitive"], a["mode"])
        except OSError as e:
            QMessageBox.warning(self, "Phân tầng theo từ khóa", f"Không lưu được danh sách: {e}")
            return
        self.summary.setText(f"Đã lưu {len(a['keywords'])} từ khóa (dùng lại cho các dự án sau): {path}")

    def clear(self) -> None:
        if QMessageBox.question(self, "Phân tầng theo từ khóa",
                                "Xóa ô danh sách và danh sách từ khóa đã lưu? (Phụ đề trong dự án không bị đổi.)"
                                ) != QMessageBox.Yes:
            return
        self.kw_edit.clear()
        try:
            CK.save_saved([], self.cb_case.isChecked(), self.cb_accent.isChecked(),
                          "keep" if self.rb_keep.isChecked() else "replace")
        except OSError as e:
            QMessageBox.warning(self, "Phân tầng theo từ khóa", f"Không xóa được danh sách đã lưu: {e}")
            return
        self.tbl.setRowCount(0)
        self.summary.setText("Đã xóa danh sách từ khóa.")

    def _jump(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._starts) and hasattr(self.main, "jump"):
            self.main.jump(float(self._starts[row]) + 0.05)
