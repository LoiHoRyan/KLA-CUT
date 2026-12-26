"""Hộp thoại Tìm & thay thế chữ trong phụ đề."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)


class FindReplaceDialog(QDialog):
    def __init__(self, parent=None, has_selection: bool = False, find: str = ""):
        super().__init__(parent)
        self.setObjectName("findReplaceDialog")
        self.setWindowTitle("Tìm & thay thế")
        self.setMinimumWidth(420)
        v = QVBoxLayout(self)
        f = QFormLayout()
        self.find = QLineEdit(find)
        self.repl = QLineEdit()
        f.addRow("Tìm", self.find)
        f.addRow("Thay bằng", self.repl)
        v.addLayout(f)
        self.cb_case = QCheckBox("Phân biệt chữ hoa / thường")
        self.cb_word = QCheckBox("Chỉ khớp nguyên từ")
        self.cb_sel = QCheckBox("Chỉ trong các dòng đang chọn")
        self.cb_sel.setEnabled(has_selection)
        self.cb_sel.setChecked(has_selection)
        for c in (self.cb_case, self.cb_word, self.cb_sel):
            v.addWidget(c)
        hint = QLabel("Thay chữ giữ nguyên giờ và cách phân tầng nếu số chữ của câu không đổi; nếu đổi số chữ, "
                      "phân tầng và mốc từng từ của câu đó được tính lại.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        r = QHBoxLayout()
        r.addStretch(1)
        b_ok = QPushButton("Thay tất cả")
        b_ok.setObjectName("primary")
        b_cancel = QPushButton("Đóng")
        b_ok.clicked.connect(self._ok)
        b_cancel.clicked.connect(self.reject)
        r.addWidget(b_cancel)
        r.addWidget(b_ok)
        v.addLayout(r)
        self.find.setFocus()

    def _ok(self) -> None:
        if self.find.text():
            self.accept()

    def values(self) -> dict:
        return {"find": self.find.text(), "repl": self.repl.text(), "case_sensitive": self.cb_case.isChecked(),
                "whole_word": self.cb_word.isChecked(), "only_selected": self.cb_sel.isChecked()}
