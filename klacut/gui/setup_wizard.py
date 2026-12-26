"""Cửa sổ 'Thiết lập thành phần': dò máy, liệt kê thành phần nặng (model, thư viện GPU, môi trường riêng) kèm công
dụng / dung lượng / trạng thái; người dùng chọn Cài ngay / Để sau. Cài lần lượt trong luồng nền, có tiến độ, nhật ký,
nút Hủy (tải dở được giữ để tải tiếp). Mở: sau khi cài KLACUT, lần mở đầu tiên, menu Công cụ."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import setup_components as SC

STATE_COLOR = {"ok": "#3FD48A", "builtin": "#3FD48A", "missing": "#F2C94C", "partial": "#F5A524",
               "unsupported": "#8B8F98", "needs": "#F5A524"}
DEFAULT_ON = ("cuda", "whisper", "matte", "scene")          # nhẹ & hay dùng: tích sẵn; mục nặng để người dùng tự chọn


class _Worker(QObject):
    log = Signal(str)
    prog = Signal(float, float)
    item = Signal(str, dict)
    finished = Signal()

    def __init__(self, ids, opts, dry_run, cancel_ev):
        super().__init__()
        self.ids, self.opts, self.dry_run, self.cancel_ev = ids, opts, dry_run, cancel_ev

    def run(self):
        for cid in self.ids:
            if self.cancel_ev.is_set():
                break
            r = SC.run_install(cid, log=self.log.emit, progress=lambda a, b: self.prog.emit(float(a), float(b or 0)),
                               cancel=self.cancel_ev.is_set, opts=self.opts, dry_run=self.dry_run)
            self.item.emit(cid, r)
        self.finished.emit()


class SetupWizard(QDialog):
    def __init__(self, parent=None, dry_run: bool | None = None):
        super().__init__(parent)
        self.setWindowTitle("Thiết lập thành phần – KLACUT")
        self.resize(980, 640)
        self.dry_run = bool(os.environ.get("KLACUT_SETUP_DRYRUN")) if dry_run is None else dry_run
        self.thread = None
        self.cancel_ev = threading.Event()
        v = QVBoxLayout(self)
        t = QLabel("<b>Thiết lập thành phần cho máy này</b><br>Bản cài KLACUT không kèm model và thành phần nặng. "
                   "Chọn những mục bạn cần — KLACUT tải từ nguồn chính thức và cài vào máy này. "
                   "Mục nào chưa cần thì để sau; mở lại ở menu <i>Công cụ → Thiết lập thành phần</i>.")
        t.setWordWrap(True)
        v.addWidget(t)
        self.mach = QLabel()
        self.mach.setWordWrap(True)
        self.mach.setObjectName("hint")
        v.addWidget(self.mach)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Cài", "Thành phần", "Dùng cho", "Dung lượng", "Trạng thái trên máy này"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setWordWrap(True)
        v.addWidget(self.table, 3)
        opt = QHBoxLayout()
        opt.addWidget(QLabel("Model Whisper:"))
        self.c_whisper = QComboBox()
        for k, lab in (("small", "small (~0,5 GB, máy yếu / không GPU)"), ("medium", "medium (~1,5 GB)"),
                       ("large-v3-turbo", "large-v3-turbo (~1,6 GB, cần NVIDIA ≥ 5 GB)")):
            self.c_whisper.addItem(lab, k)
        opt.addWidget(self.c_whisper)
        opt.addSpacing(16)
        opt.addWidget(QLabel("AI xem hình (Ollama):"))
        self.c_vl = QComboBox()
        for k, lab in (("qwen3-vl:4b-instruct", "qwen3-vl 4b (~3,3 GB, GPU 4–8 GB)"),
                       ("qwen3-vl:8b-instruct", "qwen3-vl 8b (~6 GB, GPU ≥ 8 GB)")):
            self.c_vl.addItem(lab, k)
        opt.addWidget(self.c_vl)
        opt.addStretch(1)
        v.addLayout(opt)
        self.cur = QLabel("")
        v.addWidget(self.cur)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        v.addWidget(self.bar)
        self.logw = QPlainTextEdit()
        self.logw.setReadOnly(True)
        self.logw.setMaximumBlockCount(3000)
        v.addWidget(self.logw, 2)
        bl = QHBoxLayout()
        self.dont_ask = QCheckBox("Không tự hỏi lại khi mở KLACUT")
        self.dont_ask.setChecked(bool(SC.load_state().get("dont_ask")))
        bl.addWidget(self.dont_ask)
        bl.addStretch(1)
        self.b_check = QPushButton("Kiểm tra lại")
        self.b_install = QPushButton("Cài các mục đã chọn")
        self.b_install.setObjectName("primary")
        self.b_cancel = QPushButton("Hủy tải")
        self.b_cancel.setEnabled(False)
        self.b_close = QPushButton("Để sau")
        for b in (self.b_check, self.b_install, self.b_cancel, self.b_close):
            bl.addWidget(b)
        v.addLayout(bl)
        self.b_check.clicked.connect(self.refresh)
        self.b_install.clicked.connect(self.start)
        self.b_cancel.clicked.connect(self.cancel)
        self.b_close.clicked.connect(self.close)
        if self.dry_run:
            self.b_install.setText("Chạy thử (chỉ dò, không tải)")
        self.refresh()

    # -------------------------------------------------- bảng
    def refresh(self):
        self.rep = SC.report()
        m = self.rep["machine"]
        g = m.get("gpu") or {}
        self.mach.setText(f"Máy này: GPU {g.get('name', 'không có NVIDIA')} · VRAM {m['vram_gb']:g} GB · "
                          f"ổ trống {m['disk_free_gb']:g} GB ({m['home']}) · Python 3.10: "
                          f"{'có' if m.get('python') else 'chưa có'} · Ollama: {'có' if m.get('ollama') else 'chưa có'}")
        i = self.c_whisper.findData(SC.whisper_choice(m))
        self.c_whisper.setCurrentIndex(max(0, i))
        i = self.c_vl.findData(SC.vl_choice(m))
        self.c_vl.setCurrentIndex(max(0, i))
        items = self.rep["items"]
        self.table.setRowCount(len(items))
        self.checks = {}
        for r, it in enumerate(items):
            cb = QCheckBox()
            can = it["state"] in ("missing", "partial", "needs") and it["id"] != "ffmpeg"
            cb.setEnabled(can)
            cb.setChecked(can and it["id"] in DEFAULT_ON and it["state"] != "needs")
            cb.setToolTip("" if can else it.get("detail", ""))
            self.checks[it["id"]] = cb
            self.table.setCellWidget(r, 0, cb)
            name = QTableWidgetItem(it["name"] + ("  (nặng)" if it.get("heavy") else ""))
            name.setToolTip(it.get("note", ""))
            self.table.setItem(r, 1, name)
            self.table.setItem(r, 2, QTableWidgetItem(it["purpose"]))
            sz = it["size_mb"]
            self.table.setItem(r, 3, QTableWidgetItem("—" if not sz else (f"~{sz / 1024:.1f} GB" if sz >= 1024
                                                                            else f"~{sz:.0f} MB")))
            det = str(it.get("detail", ""))
            short = det if len(det) <= 70 else "…" + det[-60:]          # đường dẫn dài: rút gọn, rê chuột xem đủ
            st = QTableWidgetItem(f"{it['label']} — {short}")
            st.setToolTip(det)
            st.setForeground(QColor(STATE_COLOR.get(it["state"], "#CCCCCC")))
            self.table.setItem(r, 4, st)
        self.table.resizeRowsToContents()

    def selected(self) -> list[str]:
        order = [c.id for c in SC.components()]
        sel = [cid for cid, cb in self.checks.items() if cb.isChecked() and cb.isEnabled()]
        if any(c in sel for c in ("vieneu", "aimc")) and not self.rep["machine"].get("python") and "python" not in sel:
            sel.append("python")                               # VieNeu / AI MC cần Python 3.10: tự thêm vào hàng đợi
        return sorted(sel, key=order.index)

    # -------------------------------------------------- cài
    def start(self):
        ids = self.selected()
        if not ids:
            self.cur.setText("Chưa chọn mục nào.")
            return
        total = sum(SC.by_id(i).size_mb for i in ids)
        self.cur.setText(f"Sẽ cài {len(ids)} mục, tải khoảng {total / 1024:.1f} GB…" if not self.dry_run else
                         "Chạy thử: chỉ dò, không tải gì")
        self.cancel_ev.clear()
        opts = {"whisper": self.c_whisper.currentData(), "vl_model": self.c_vl.currentData()}
        self.thread = QThread(self)
        self.worker = _Worker(ids, opts, self.dry_run, self.cancel_ev)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.log.connect(self.logw.appendPlainText)
        self.worker.prog.connect(self._prog)
        self.worker.item.connect(self._item_done)
        self.worker.finished.connect(self._all_done)
        self.worker.finished.connect(self.thread.quit)
        for b in (self.b_install, self.b_check):
            b.setEnabled(False)
        self.b_cancel.setEnabled(True)
        self.results = {}
        self.thread.start()

    def _prog(self, a: float, b: float):
        if b <= 0:
            self.bar.setRange(0, 0)                            # không biết tổng: thanh chạy liên tục
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(int(1000 * min(1.0, a / b)))
        if b > 10:
            self.cur.setText(f"Đang tải {a / 1e6:.0f} / {b / 1e6:.0f} MB")

    def _item_done(self, cid: str, r: dict):
        self.results[cid] = r
        name = SC.by_id(cid).name
        if r.get("dry_run"):
            st = (r.get("before") or {}).get("label", "")
            self.logw.appendPlainText(f"[CHẠY THỬ] {name}: {st} — không tải gì")
        elif r.get("ok"):
            self.logw.appendPlainText(f"[XONG] {name}")
        elif r.get("cancelled"):
            self.logw.appendPlainText(f"[ĐÃ HỦY] {name} — lần sau tải tiếp")
        else:
            self.logw.appendPlainText(f"[LỖI] {name}: {r.get('error', 'chưa xong')} (nhật ký: {r.get('log', '')})")

    def _all_done(self):
        self.bar.setRange(0, 1000)
        self.bar.setValue(1000)
        ok = sum(1 for r in self.results.values() if r.get("ok"))
        self.cur.setText(f"Chạy thử xong: đã dò {len(self.results)} mục, không tải gì" if self.dry_run else
                         f"Xong: {ok}/{len(self.results)} mục cài thành công")
        for b in (self.b_install, self.b_check):
            b.setEnabled(True)
        self.b_cancel.setEnabled(False)
        self.refresh()

    def cancel(self):
        self.cancel_ev.set()
        self.cur.setText("Đang hủy… (file tải dở được giữ để lần sau tải tiếp)")

    def busy(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def closeEvent(self, e):
        SC.save_state(dont_ask=self.dont_ask.isChecked(), last_opened=__import__("time").strftime("%Y-%m-%dT%H:%M:%S"))
        if self.busy():
            self.cancel()
            self.thread.wait(5000)
        super().closeEvent(e)
