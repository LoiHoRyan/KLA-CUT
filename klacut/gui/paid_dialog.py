"""Hộp thoại DUYỆT CHI PHÍ cho mọi tác vụ cloud có thể tính phí (Mốc 5). Gọi được từ luồng nền: hộp thoại luôn chạy
trên luồng giao diện, luồng nền chờ câu trả lời. Mặc định nút Hủy (Enter không vô tình đồng ý)."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout


TIMEOUT_S = 300


class PaidDialog(QDialog):
    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Xác nhận dùng AI cloud (có thể tính phí)")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        head = QLabel("<b>Tác vụ này sẽ gửi dữ liệu lên dịch vụ AI cloud và có thể phát sinh phí.</b><br>"
                      "KLACUT không tự gọi cloud — chỉ gửi khi bạn bấm <b>Đồng ý</b>. Nếu cloud lỗi, KLACUT chỉ báo lỗi, "
                      "không tự chuyển sang dịch vụ khác.")
        head.setWordWrap(True)
        v.addWidget(head)
        box = QPlainTextEdit(task.summary())
        box.setReadOnly(True)
        box.setMinimumHeight(190)
        v.addWidget(box)
        bb = QDialogButtonBox()
        self.b_ok = bb.addButton("Đồng ý gửi", QDialogButtonBox.ButtonRole.AcceptRole)
        self.b_no = bb.addButton("Hủy", QDialogButtonBox.ButtonRole.RejectRole)
        self.b_ok.setAutoDefault(False)
        self.b_no.setDefault(True)
        self.b_no.setFocus()
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.left = TIMEOUT_S
        self.count = QLabel("")
        self.count.setStyleSheet("color:#98A3B3")
        v.addWidget(self.count)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._tick()

    def _tick(self):
        """Không trả lời trong TIMEOUT_S giây -> tự HỦY (không gửi gì)."""
        if self.left <= 0:
            self.timer.stop()
            self.reject()
            return
        self.count.setText(f"Tự động HỦY sau {self.left} giây nếu không chọn.")
        self.left -= 1


class _Asker(QObject):
    ask = Signal(object)

    def __init__(self, parent):
        super().__init__()
        self.parent_w = parent
        self.result = False
        self.ask.connect(self._show, Qt.ConnectionType.BlockingQueuedConnection)

    @Slot(object)
    def _show(self, task):
        dlg = PaidDialog(task, self.parent_w)
        self.result = dlg.exec() == QDialog.DialogCode.Accepted     # đóng cửa sổ / Esc / hết giờ = Hủy


class Approver:
    """Đăng ký với ai_hub.cost.set_approver(Approver(main_window))."""

    def __init__(self, parent=None):
        self.asker = _Asker(parent)
        self.asker.moveToThread(QApplication.instance().thread())
        self.lock = threading.Lock()

    def __call__(self, task) -> bool:
        with self.lock:                          # mỗi lần chỉ 1 hộp thoại duyệt
            if threading.current_thread() is threading.main_thread():
                self.asker._show(task)
            else:
                self.asker.ask.emit(task)
            return bool(self.asker.result)


def install(parent=None):
    """Cài hộp thoại duyệt cho cửa sổ chính. Đã có bộ duyệt khác (terminal CLI / bộ kiểm thử) thì giữ nguyên."""
    import os
    from ..ai_hub import cost
    if cost._APPROVER["fn"] is not None:
        return cost._APPROVER["fn"]
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":    # chạy ẩn: không có người bấm -> mọi tác vụ trả phí = HỦY
        def deny(task):
            return False
        cost.set_approver(deny)
        return deny
    a = Approver(parent)
    cost.set_approver(a)
    return a
