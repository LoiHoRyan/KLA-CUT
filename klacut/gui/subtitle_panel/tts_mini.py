"""TTSMiniPanel — khu giọng đọc gọn ở dưới cùng: ô nhập lời đọc + chọn giọng + nút tạo giọng."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout


class TTSMiniPanel(QFrame):
    createClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ttsMini")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)
        head = QLabel("Giọng đọc (TTS) tại đầu phát")
        head.setStyleSheet("font-weight:700; background:transparent;")
        lay.addWidget(head)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Nhập lời đọc…")
        self.text.setFixedHeight(58)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        self.voice = QComboBox()
        self.voice.setEditable(True)
        self.voice.addItems(["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"])
        self.b_create = QPushButton("Tạo giọng & thêm")
        self.b_create.setObjectName("primary")
        self.b_create.clicked.connect(self.createClicked)
        row.addWidget(self.voice, 1)
        row.addWidget(self.b_create)
        lay.addLayout(row)
