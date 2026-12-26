"""Mốc 6 – Cửa sổ AUTO QC (giao diện tối KLACUT): danh sách phát hiện, lọc theo mức, chi tiết, nhấp để nhảy tới
thời điểm, đánh dấu đã xử lý / bỏ qua, kiểm tra lại, sửa an toàn (có danh sách cần duyệt + diff), xuất báo cáo.
Dùng chung cho Timeline, bước Xem và duyệt của Dựng nhanh và Export."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QHeaderView, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..qc.findings import KINDS, SEV_LABEL, STATUS_LABEL

SEV_COLOR = {"BLOCKER": "#F25555", "ERROR": "#FF8A4C", "WARNING": "#F5A524", "INFO": "#7FA7D9"}
OVERALL_COLOR = {"DAT": "#35C46E", "CANH_BAO": "#F5A524", "LOI": "#FF8A4C", "CHAN": "#F25555", "QC_LOI": "#F25555",
                 "CHUA_DU": "#F5A524"}
COLS = ["Mức", "QC", "Phát hiện", "Vị trí", "Clip / cảnh", "Loại", "Tin cậy", "Trạng thái"]


def _t(x) -> str:
    if x is None:
        return ""
    x = float(x)
    return f"{int(x // 60)}:{x % 60:04.1f}"


class _Bridge(QObject):
    done = Signal(str, object, object)


class QCWindow(QDialog):
    """sess_fn() -> Session để chạy QC; on_jump(t, clip) nhảy tới thời điểm; video_fn() -> file đã dựng để đo (tùy chọn);
    scene_of(clip) -> nhãn cảnh (Quick Edit)."""

    def __init__(self, parent=None, sess_fn=None, on_jump=None, video_fn=None, scene_of=None, title="Auto QC"):
        super().__init__(parent)
        self.setWindowTitle(f"{title} — kiểm tra chất lượng")
        self.setModal(False)
        self.resize(1180, 700)
        self.sess_fn, self.on_jump, self.video_fn, self.scene_of = sess_fn, on_jump, video_fn, scene_of
        self.rep: dict | None = None
        self._threads: list[threading.Thread] = []
        self.br = _Bridge()
        self.br.done.connect(self._done)
        v = QVBoxLayout(self)
        self.head = QLabel("Chưa chạy QC.")
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.head)
        row = QHBoxLayout()
        self.b_quick = self._btn("Kiểm tra nhanh", lambda: self.run("static"),
                                 "Dữ liệu dự án + lớp chữ (không dựng) — giống kiểm tra trước khi xuất")
        self.b_deep = self._btn("Kiểm tra đo thật", lambda: self.run("draft"),
                                "Dựng bản nháp rồi ĐO hình / tiếng thật (khung đen, sáng, nét, mức âm, mất tiếng, che lời)")
        self.b_again = self._btn("Kiểm tra lại", lambda: self.run(self._last_mode), "Chạy lại lần kiểm tra vừa rồi")
        self.b_fix = self._btn("Sửa an toàn…", self.autofix, "Xem các phương án sửa (an toàn / cần duyệt) rồi áp dụng")
        for b in (self.b_quick, self.b_deep, self.b_again, self.b_fix):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(QLabel("Lọc:"))
        self.f_sev = QComboBox()
        self.f_sev.addItems(["Tất cả mức", "BLOCKER", "ERROR", "WARNING", "INFO"])
        self.f_sev.currentIndexChanged.connect(lambda _i: self.fill())
        row.addWidget(self.f_sev)
        self.f_kind = QComboBox()
        self.f_kind.addItems(["Mọi loại"] + list(KINDS.values()))
        self.f_kind.currentIndexChanged.connect(lambda _i: self.fill())
        row.addWidget(self.f_kind)
        self.f_open = QCheckBox("Chỉ chưa xử lý")
        self.f_open.toggled.connect(lambda _b: self.fill())
        row.addWidget(self.f_open)
        v.addLayout(row)
        sp = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        hh = self.table.horizontalHeader()
        for i, w in enumerate((84, 54, 380, 110, 120, 170, 66, 150)):
            self.table.setColumnWidth(i, w)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._sel)
        self.table.cellDoubleClicked.connect(lambda r, c: self.jump())
        sp.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        sp.addWidget(self.detail)
        sp.setStretchFactor(0, 3)
        sp.setStretchFactor(1, 1)
        v.addWidget(sp, 1)
        row2 = QHBoxLayout()
        self.b_jump = self._btn("Tới thời điểm", self.jump, "Nhảy playhead / trình phát tới lỗi (hoặc nhấp đúp dòng)")
        self.b_handled = self._btn("Đánh dấu đã xử lý", lambda: self.mark("handled"))
        self.b_ignore = self._btn("Bỏ qua", lambda: self.mark("ignored"))
        self.b_reopen = self._btn("Mở lại", lambda: self.mark("open"))
        self.b_json = self._btn("Xuất JSON + bản đọc…", self.export_files, "Mở thư mục qc/ của dự án (JSON, .md, .html)")
        for b in (self.b_jump, self.b_handled, self.b_ignore, self.b_reopen):
            row2.addWidget(b)
        row2.addStretch(1)
        row2.addWidget(self.b_json)
        v.addLayout(row2)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#98A3B3")
        v.addWidget(self.status)
        self._last_mode = "static"
        self._busy(False)

    # ------------------------------------------------------------------ tiện ích
    def _btn(self, text, fn, tip=""):
        b = QPushButton(text)
        b.setToolTip(tip)
        b.clicked.connect(lambda checked=False: fn())
        return b

    def _busy(self, on: bool, msg: str = ""):
        for b in (self.b_quick, self.b_deep, self.b_again, self.b_fix):
            b.setEnabled(not on)
        self.b_fix.setEnabled(not on and bool(self.rep))
        self.b_again.setEnabled(not on and bool(self.rep))
        self.status.setText(msg)

    def _bg(self, name, fn):
        def work():
            try:
                self.br.done.emit(name, fn(), None)
            except Exception as e:                   # báo lên giao diện, không nuốt lỗi
                self.br.done.emit(name, None, e)
        th = threading.Thread(target=work, daemon=True, name=f"qc-{name}")
        self._threads.append(th)
        th.start()

    def wait_idle(self, timeout: float = 600):
        for th in list(self._threads):
            th.join(timeout)

    # ------------------------------------------------------------------ chạy QC
    def run(self, mode: str = "static"):
        sess = self.sess_fn() if self.sess_fn else None
        if sess is None:
            QMessageBox.information(self, "Auto QC", "Mở dự án trước.")
            return
        self._last_mode = mode
        video = self.video_fn() if (self.video_fn and mode == "draft") else None
        self._busy(True, "Đang kiểm tra…" if mode == "static" else "Đang dựng nháp và đo thật… (có thể mất vài phút)")

        def job():
            from ..commands_qc import _qe_analysis
            from ..commands import Ctx
            from ..qc import engine
            p = sess.load()
            ctx = Ctx(sess, p, "user")
            if video and Path(video).exists():
                rep = engine.run(p, sess.dir, video=Path(video), draft=True, qe_analysis=_qe_analysis(ctx), target="draft")
            else:
                rep = engine.run(p, sess.dir, render_draft=(mode == "draft"), qe_analysis=_qe_analysis(ctx), target=mode)
            rep["files"] = engine.save(sess.dir, rep)
            return rep
        self._bg("run", job)

    def show_report(self, rep: dict):
        self.rep = rep
        self.fill()
        self._busy(False, f"{len(rep['checks'])} phép kiểm · {rep.get('seconds')} s")

    def _done(self, name, res, err):
        self._busy(False)
        if err is not None:
            QMessageBox.warning(self, "Auto QC", f"QC không chạy được — KHÔNG kết luận đạt:\n{err}")
            self.head.setText(f"<b style='color:#F25555'>QC lỗi — không kết luận đạt</b>: {err}")
            return
        if name == "run":
            self.show_report(res)
        elif name == "fix":
            self._fix_done(res)

    def fill(self):
        rep = self.rep
        if not rep:
            return
        cnt = " · ".join(f"<span style='color:{SEV_COLOR[k]}'>{SEV_LABEL[k]} {v}</span>" for k, v in rep["counts"].items())
        errs = [c for c in rep["checks"] if c["status"] == "error"]
        skipped = [c for c in rep["checks"] if c["status"] == "skipped"]
        extra = (f"<br><span style='color:#F25555'>Phép kiểm lỗi: {', '.join(c['name'] for c in errs)}</span>" if errs else "")
        extra += (f"<br><span style='color:#98A3B3'>Bỏ qua (có lý do): "
                  f"{'; '.join(c['name'] + ' — ' + c['note'] for c in skipped)}</span>" if skipped else "")
        self.head.setText(f"<b style='color:{OVERALL_COLOR.get(rep['overall'], '#F2F5FA')}'>{rep['overall_label']}</b>"
                          f" &nbsp; {cnt} &nbsp; <span style='color:#98A3B3'>({rep.get('mode', '')}, {rep.get('created', '')})"
                          f"</span>{extra}")
        sev = self.f_sev.currentText()
        kind = self.f_kind.currentText()
        rows = [f for f in rep["findings"] if (sev.startswith("Tất cả") or f["severity"] == sev)
                and (kind == "Mọi loại" or KINDS[f["kind"]] == kind) and (not self.f_open.isChecked() or f["status"] == "open")]
        self._rows = rows
        self.table.setRowCount(len(rows))
        for r, f in enumerate(rows):
            pos = _t(f["t0"]) + (f"–{_t(f['t1'])}" if f.get("t1") is not None else "")
            clip = f.get("clip") or f.get("track") or ""
            if self.scene_of and f.get("clip"):
                sc = self.scene_of(f["clip"])
                clip = f"{clip} ({sc})" if sc else clip
            vals = [f["severity"], f["qc"], f["title"], pos, clip, KINDS[f["kind"]], f"{f['confidence']:.0%}",
                    STATUS_LABEL.get(f["status"], f["status"])]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c == 0:
                    it.setForeground(QColor(SEV_COLOR[f["severity"]]))
                if f["status"] != "open":
                    it.setForeground(QColor("#5E6A7C"))
                it.setToolTip(f.get("evidence") or "")
                self.table.setItem(r, c, it)
        self.detail.clear()

    def _cur(self):
        r = self.table.currentRow()
        rows = getattr(self, "_rows", [])
        return rows[r] if 0 <= r < len(rows) else None

    def _sel(self):
        f = self._cur()
        if not f:
            return
        lines = [f"[{f['severity']}] {f['qc']} – {f['group']}: {f['title']}", f"Loại: {KINDS[f['kind']]} · độ tin cậy "
                 f"{f['confidence']:.0%} · trạng thái: {STATUS_LABEL.get(f['status'], f['status'])}"]
        if f.get("evidence"):
            lines.append(f"Bằng chứng / số đo: {f['evidence']}")
        if f.get("measured") is not None:
            lines.append(f"Giá trị đo: {json.dumps(f['measured'], ensure_ascii=False)}")
        if f.get("threshold") is not None:
            lines.append(f"Ngưỡng: {f['threshold']}")
        if f.get("fix"):
            af = f.get("autofix") or {}
            lines.append(f"Khắc phục: {f['fix']}" + (" — SỬA TỰ ĐỘNG AN TOÀN được" if af.get("safe")
                                                      else (" — có phương án, CẦN BẠN DUYỆT" if af else "")))
        self.detail.setPlainText("\n".join(lines))

    def jump(self):
        f = self._cur()
        if f and f.get("t0") is not None and self.on_jump:
            self.on_jump(float(f["t0"]), f.get("clip"))

    def mark(self, status: str):
        f = self._cur()
        sess = self.sess_fn() if self.sess_fn else None
        if not f or sess is None:
            return
        from ..qc import engine
        engine.mark(sess.dir, f["id"], status)
        f["status"] = status
        self.fill()

    def export_files(self):
        sess = self.sess_fn() if self.sess_fn else None
        if sess is None or not self.rep:
            return
        d = Path(sess.dir) / "qc"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    # ------------------------------------------------------------------ sửa an toàn
    def autofix(self):
        sess = self.sess_fn() if self.sess_fn else None
        if sess is None or not self.rep:
            return
        from ..qc import autofix as AF
        props = AF.proposals(self.rep)
        if not props:
            QMessageBox.information(self, "Sửa an toàn", "Không có phương án sửa tự động cho các lỗi đang mở.")
            return
        dlg = FixDialog(self, props)
        if not dlg.exec():
            return
        ids, approved = dlg.chosen()
        if not ids:
            return
        rep = self.rep
        self._busy(True, "Đang sửa (snapshot + 1 bước Undo) và QC lại phần đã sửa…")
        self._bg("fix", lambda: AF.apply(sess, rep, finding_ids=ids, approved=approved, actor="user"))

    def _fix_done(self, r):
        n = len(r.get("applied") or [])
        steps = "\n".join("• " + s for s in (r.get("steps") or []))
        rc = r.get("recheck") or {}
        QMessageBox.information(self, "Sửa an toàn", f"Đã sửa {n} lỗi (Hoàn tác được bằng Ctrl+Z).\n{steps}\n\n"
                                f"Snapshot trước khi sửa: {r.get('snapshot')}\nQC lại phần đã sửa: "
                                f"{rc.get('overall_label', '?')}")
        if self.parent() is not None and hasattr(self.parent(), "reload"):
            self.parent().reload(force=True)
        self.run(self._last_mode)


class FixDialog(QDialog):
    def __init__(self, parent, props: list[dict]):
        super().__init__(parent)
        self.setWindowTitle("Sửa an toàn — chọn phương án")
        self.resize(820, 460)
        self.props = props
        v = QVBoxLayout(self)
        lab = QLabel("<b>An toàn</b> (đã chọn sẵn): sửa xác định được, hoàn tác được, không đổi lời thoại / cảnh / "
                     "thương hiệu. <b style='color:#F5A524'>Cần duyệt</b>: có thể ảnh hưởng nội dung — chỉ chạy khi bạn tích chọn.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        self.lst = QListWidget()
        for x in props:
            tag = "AN TOÀN" if x["safe"] else "CẦN DUYỆT"
            it = QListWidgetItem(f"[{tag}] {x['qc']} {x['title']} @{_t(x['t0'])} — {x['fix']}")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if x["safe"] else Qt.CheckState.Unchecked)
            if not x["safe"]:
                it.setForeground(QColor("#F5A524"))
            self.lst.addItem(it)
        v.addWidget(self.lst, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Áp dụng")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def chosen(self) -> tuple[list, list]:
        ids, approved = [], []
        for i, x in enumerate(self.props):
            if self.lst.item(i).checkState() == Qt.CheckState.Checked:
                ids.append(x["finding"])
                if x["needs_approval"]:
                    approved.append(x["finding"])
        return ids, approved
