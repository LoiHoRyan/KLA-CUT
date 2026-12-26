"""Nút 'Xuất sang…' (Premiere Pro / CapCut PC) trên thanh công cụ chính, cạnh 'Xuất video'.
Chạy lệnh export_premiere / export_capcut ở luồng nền; không sửa dự án."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton


def install(win, bar) -> QPushButton:
    b = QPushButton("  Xuất sang…")
    b.setObjectName("exportTo")
    b.setToolTip("Xuất dự án sang Premiere Pro (XML) hoặc CapCut PC (bản nháp) để dựng tiếp")
    m = QMenu(b)
    m.addAction("Premiere Pro (XML)…", lambda: export_premiere(win))
    m.addAction("CapCut PC (bản nháp)…", lambda: export_capcut(win))
    b.setMenu(m)
    bar.addWidget(b)
    win.export_to_button = b
    return b


def _limits(res: dict) -> str:
    nt = res.get("not_transferred") or []
    return ("\n\nKhông chuyển được (làm lại trong phần mềm kia): " + ", ".join(nt)) if nt else ""


def _start(win, text: str) -> bool:
    if not win.sess or not win.proj:
        return False
    if not any(t["clips"] for t in win.proj["tracks"]):
        QMessageBox.information(win, "Xuất sang", "Timeline đang trống.")
        return False
    win.pbar.setVisible(True)
    win.pbar.setRange(0, 0)
    win.status_lbl.setText(text)
    return True


def _end(win):
    win.pbar.setRange(0, 100)
    win.pbar.setVisible(False)
    win.status_lbl.setText("")


def export_premiere(win):
    if not _start(win, "Đang xuất sang Premiere (dựng lớp chữ trong suốt)…"):
        return

    def done(res, err):
        _end(win)
        if err:
            QMessageBox.warning(win, "Xuất Premiere lỗi", str(err))
            return
        r = QMessageBox.question(
            win, "Đã xuất sang Premiere",
            f"File XML: {res['xml']}\n"
            + (f"Lớp chữ + phụ đề: {Path(res['overlay']).name}\n" if res.get("overlay") else "")
            + (f"Phụ đề: {Path(res['srt']).name}\n" if res.get("srt") else "")
            + "\nTrong Premiere: File > Import… > chọn file .xml (giữ nguyên các file trong thư mục)."
            + _limits(res) + "\n\nMở thư mục?")
        if r == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(res["folder"]))
    win.run_async(lambda: win.sess.execute("export_premiere", {}, actor="user"), done)


def export_capcut(win):
    from ..interchange import capcut as CC
    if CC.capcut_running():
        r = QMessageBox.question(win, "CapCut đang mở",
                                 "Nên ĐÓNG CapCut trước khi xuất, rồi mở lại để thấy bản nháp mới.\n\nVẫn xuất ngay?")
        if r != QMessageBox.StandardButton.Yes:
            return
    if not CC.default_root().is_dir():
        QMessageBox.warning(win, "Xuất CapCut", f"Không thấy thư mục nháp CapCut:\n{CC.default_root()}\n\n"
                                               "Cần cài CapCut PC và mở ít nhất 1 lần.")
        return
    if not _start(win, "Đang xuất sang CapCut (dựng lớp chữ trong suốt)…"):
        return

    def done(res, err):
        _end(win)
        if err:
            QMessageBox.warning(win, "Xuất CapCut lỗi", str(err))
            return
        r = QMessageBox.question(
            win, "Đã xuất sang CapCut",
            f"Bản nháp mới: {res['name']}\n{res['segments']} đoạn trên {res['tracks']} track.\n\n"
            "Mở CapCut PC → Bản nháp (Projects) → chọn bản nháp này."
            + _limits(res) + "\n\nMở thư mục bản nháp?")
        if r == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(res["folder"]))
    win.run_async(lambda: win.sess.execute("export_capcut", {}, actor="user"), done)
