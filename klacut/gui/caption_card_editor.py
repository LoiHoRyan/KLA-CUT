"""Sửa phụ đề chữ 2 tầng theo BẢNG: mỗi thẻ 1 hàng — Dòng trên (chữ nhỏ) | Dòng dưới (chữ TO).
Dùng khi AI chia sai dòng: gõ thẳng vào ô, hoặc bấm nút chuyển từ lên/xuống, gộp/tách thẻ. Áp dụng = 1 bước Hoàn tác."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import caption_cards as CC

COLS = ["#", "Bắt đầu", "Kết thúc", "Dòng trên (chữ nhỏ)", "Dòng dưới (chữ TO)", "Dòng nhỏ dưới (tùy chọn)"]
C_TOP, C_MAIN, C_BELOW = 3, 4, 5


class CaptionCardEditor(QDialog):
    def __init__(self, main, parent=None):
        super().__init__(parent or (main if isinstance(main, QWidget) else None))
        self.main = main
        self.setWindowTitle("Sửa phụ đề 2 dòng (bảng)")
        self.resize(1000, 620)
        p = main.proj
        self.items = [dict(i) for i in p["captions"]["items"]]
        self.cs = dict(p["captions"]["style"])
        self.rows = CC.card_rows(self.items, self.cs)
        v = QVBoxLayout(self)
        hint = QLabel("Mỗi hàng = 1 thẻ chữ trên video. Gõ thẳng vào ô để sửa chữ. Nếu AI đặt sai chữ nhỏ / chữ TO, "
                      "chọn hàng rồi bấm ↓ / ↑ để chuyển từ giữa 2 dòng. Dòng dưới (chữ TO) không được trống.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        v.addWidget(hint)
        self.tbl = QTableWidget(0, len(COLS))
        self.tbl.setHorizontalHeaderLabels(COLS)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.tbl.horizontalHeader()
        for c in (0, 1, 2):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        for c in (C_TOP, C_MAIN, C_BELOW):
            hh.setSectionResizeMode(c, QHeaderView.Stretch)
        self.tbl.verticalHeader().setVisible(False)
        v.addWidget(self.tbl, 1)
        r1 = QHBoxLayout()
        for txt, tip, fn in (
                ("↓ Từ cuối dòng trên xuống dòng TO", "Chuyển từ cuối của dòng nhỏ xuống đầu dòng chữ TO",
                 lambda: self._move("down")),
                ("↑ Từ đầu dòng TO lên dòng trên", "Chuyển từ đầu của dòng chữ TO lên cuối dòng nhỏ",
                 lambda: self._move("up")),
                ("Từ cuối dòng TO → dòng nhỏ dưới", "Chuyển từ cuối dòng TO xuống dòng nhỏ phía dưới",
                 lambda: self._move("main_below")),
                ("Dòng nhỏ dưới → dòng TO", "Chuyển từ đầu dòng nhỏ dưới lên cuối dòng TO",
                 lambda: self._move("below_up"))):
            b = QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            r1.addWidget(b)
        v.addLayout(r1)
        r2 = QHBoxLayout()
        for txt, fn in (("Gộp với thẻ sau", self._merge), ("Tách thẻ làm đôi", self._split),
                        ("Tới thời điểm", self._jump)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            r2.addWidget(b)
        r2.addStretch(1)
        self.btn_ok = QPushButton("Áp dụng")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.clicked.connect(self.apply)
        bc = QPushButton("Hủy")
        bc.clicked.connect(self.reject)
        r2.addWidget(self.btn_ok)
        r2.addWidget(bc)
        v.addLayout(r2)
        self._fill()

    # ------------------------------------------------------------------ bảng <-> rows
    def _fill(self, select: int | None = None) -> None:
        self.tbl.blockSignals(True)
        self.tbl.setRowCount(len(self.rows))
        f_top, f_main = QFont(), QFont()
        f_top.setPointSizeF(max(7.0, f_top.pointSizeF() * 0.85))
        f_main.setBold(True)
        f_main.setPointSizeF(f_main.pointSizeF() * 1.15)
        for i, r in enumerate(self.rows):
            vals = [str(i + 1), f"{r['start']:.2f}", f"{r['end']:.2f}", r["top"], r["main"], r.get("below") or ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c < 3:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if c in (C_TOP, C_BELOW):
                    it.setFont(f_top)
                    it.setForeground(QColor("#9AA4B2"))
                if c == C_MAIN:
                    it.setFont(f_main)
                self.tbl.setItem(i, c, it)
        self.tbl.blockSignals(False)
        if select is not None and 0 <= select < len(self.rows):
            self.tbl.selectRow(select)

    def _read(self) -> None:
        for i, r in enumerate(self.rows):
            for c, k in ((C_TOP, "top"), (C_MAIN, "main"), (C_BELOW, "below")):
                it = self.tbl.item(i, c)
                r[k] = " ".join((it.text() if it else "").split())

    def _cur(self) -> int:
        rs = self.tbl.selectionModel().selectedRows() if self.tbl.selectionModel() else []
        return rs[0].row() if rs else self.tbl.currentRow()

    # ------------------------------------------------------------------ thao tác
    def _move(self, direction: str) -> None:
        i = self._cur()
        if i < 0:
            return
        self._read()
        self.rows[i] = CC.move_word(self.rows[i], direction)
        self._fill(i)

    def _merge(self) -> None:
        i = self._cur()
        if i < 0:
            return
        self._read()
        try:
            self.rows = CC.merge_rows(self.rows, i)
        except ValueError as e:
            QMessageBox.information(self, "Gộp thẻ", str(e))
            return
        self._fill(i)

    def _split(self) -> None:
        i = self._cur()
        if i < 0:
            return
        self._read()
        try:
            self.rows = CC.split_row(self.rows, i)
        except ValueError as e:
            QMessageBox.information(self, "Tách thẻ", str(e))
            return
        self._fill(i)

    def _jump(self) -> None:
        i = self._cur()
        if 0 <= i < len(self.rows) and hasattr(self.main, "jump"):
            self.main.jump(float(self.rows[i]["start"]) + 0.05)

    def result_items(self) -> list[dict]:
        self._read()
        return CC.apply_rows(self.items, self.rows)

    def apply(self) -> None:
        try:
            items = self.result_items()
        except ValueError as e:
            QMessageBox.warning(self, "Sửa phụ đề 2 dòng", str(e))
            return
        self.main.run_cmd("captions_set", {"items": items})
        self.accept()
