"""Mốc 6 – GIAO DIỆN XUẤT (mở rộng hộp thoại 'Xuất video' sẵn có — không có giao diện Export thứ hai).

ExportDialog: preset nền tảng, tỷ lệ, độ phân giải (điểm ảnh), FPS, chất lượng, bộ mã hóa, reframe, thư mục + tên file,
danh sách cấu hình (xuất hàng loạt), xem khung theo tỷ lệ, ước tính dung lượng (ghi rõ là ước tính), kiểm tra bộ mã
hóa thật, preflight QC (BLOCKER chặn xuất; cảnh báo phải xác nhận đã xem).
ExportQueueWindow: job đang chạy / chờ / xong — tiến độ thật, tốc độ, thời gian, lỗi, kiểm tra file, Hủy, mở thư mục.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .. import export_pro as X
from ..reframe import MODE_LABEL
from ..render import PRESETS
from ..util import load_config


class _Bridge(QObject):
    done = Signal(str, object, object)
    job = Signal(object)


def _combo(items: dict, cur=None) -> QComboBox:
    c = QComboBox()
    for k, v in items.items():
        c.addItem(str(v), k)
    if cur is not None:
        i = c.findData(cur)
        if i >= 0:
            c.setCurrentIndex(i)
    return c


class ExportDialog(QDialog):
    """Giữ các thuộc tính cũ: .preset (QComboBox tên preset cũ), .encoder, .path — mã cũ vẫn chạy."""

    def __init__(self, parent, default_path: str, proj: dict | None = None, sess=None):
        super().__init__(parent)
        self.setWindowTitle("Xuất video")
        self.setMinimumWidth(640)
        self.proj, self.sess = proj, sess
        self.configs: list[dict] = []
        self.pre: dict | None = None
        self._threads: list[threading.Thread] = []
        self.br = _Bridge()
        self.br.done.connect(self._done)
        v = QVBoxLayout(self)
        g = QGroupBox("Định dạng")
        f = QFormLayout(g)
        plats = {k: p["label"] for k, p in X.PLATFORMS.items()}
        for name in X.load_presets():
            plats[f"user:{name}"] = f"★ {name}"
        self.platform = _combo(plats, "project")
        self.platform.currentIndexChanged.connect(lambda _i: self._platform_changed())
        self.aspect = _combo({a: a for a in X.ASPECTS})
        self.res = _combo(X.RES_LABEL, "1080p")
        self.fps = _combo({n: f"{n} fps" for n in X.FPS_CHOICES}, 30)
        self.quality = _combo(X.QUALITY_LABEL, "chuan")
        self.encoder = QComboBox()                       # giữ tên cũ
        self.encoder.addItems(["auto", "nvenc", "x264"])
        self.encoder.setCurrentText(load_config().get("export_encoder") or "auto")
        self.reframe = _combo(MODE_LABEL, "smart")
        self.preset = QComboBox()                        # tương thích mã cũ (không hiển thị): bộ dựng nhận "tiktok"…
        self.preset.addItems(list(PRESETS))
        self.overwrite = QCheckBox("Ghi đè nếu đã có file cùng tên (mặc định: không)")
        self.path = QLineEdit(default_path)
        b = QPushButton("Chọn…")
        b.clicked.connect(self.browse)
        row = QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(b)
        f.addRow("Nền tảng / preset", self.platform)
        f.addRow("Tỷ lệ khung", self.aspect)
        f.addRow("Độ phân giải", self.res)
        f.addRow("FPS", self.fps)
        f.addRow("Chất lượng", self.quality)
        f.addRow("Bộ mã hóa", self.encoder)
        f.addRow("Đổi khung (reframe)", self.reframe)
        f.addRow("Lưu tại", row)
        f.addRow("", self.overwrite)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#98A3B3")
        f.addRow("", self.info)
        self.src_note = QLabel("")
        self.src_note.setWordWrap(True)
        self.src_note.setStyleSheet("color:#5E6A7C;font-size:11px")
        f.addRow("", self.src_note)
        brow = QHBoxLayout()
        for text, fn in (("Xem khung theo tỷ lệ", self.preview_frame), ("Lưu preset…", self.save_preset),
                         ("Nhân bản preset…", self.dup_preset), ("Kiểm tra bộ mã hóa", self.check_encoder)):
            bb = QPushButton(text)
            bb.clicked.connect(lambda checked=False, fn=fn: fn())
            brow.addWidget(bb)
        f.addRow("", brow)
        v.addWidget(g)
        g2 = QGroupBox("Danh sách xuất (hàng loạt) — để trống = xuất cấu hình ở trên")
        v2 = QVBoxLayout(g2)
        self.lst = QListWidget()
        self.lst.setMaximumHeight(110)
        v2.addWidget(self.lst)
        r2 = QHBoxLayout()
        ba, bd = QPushButton("Thêm cấu hình này vào danh sách"), QPushButton("Xóa khỏi danh sách")
        ba.clicked.connect(lambda checked=False: self.add_config())
        bd.clicked.connect(lambda checked=False: self.remove_config())
        r2.addWidget(ba)
        r2.addWidget(bd)
        r2.addStretch(1)
        v2.addLayout(r2)
        v.addWidget(g2)
        g3 = QGroupBox("Kiểm tra trước khi xuất (Auto QC)")
        v3 = QVBoxLayout(g3)
        self.qc_lbl = QLabel("Đang kiểm tra…" if sess else "Không có dự án — bỏ qua kiểm tra")
        self.qc_lbl.setWordWrap(True)
        self.qc_lbl.setTextFormat(Qt.TextFormat.RichText)
        v3.addWidget(self.qc_lbl)
        r3 = QHBoxLayout()
        self.b_qc = QPushButton("Xem chi tiết QC…")
        self.b_qc.clicked.connect(lambda checked=False: self.open_qc())
        self.ack = QCheckBox("Tôi đã xem cảnh báo — vẫn xuất")
        self.ack.toggled.connect(lambda _b: self._update_ok())
        r3.addWidget(self.b_qc)
        r3.addWidget(self.ack)
        r3.addStretch(1)
        v3.addLayout(r3)
        v.addWidget(g3)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setText("Xuất")
        self.bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        self.bb.accepted.connect(self._accept)
        self.bb.rejected.connect(self.reject)
        v.addWidget(self.bb)
        for w in (self.aspect, self.res, self.fps, self.quality, self.encoder, self.reframe):
            w.currentIndexChanged.connect(lambda _i: self._refresh_info())
        self._platform_changed()
        if sess is not None and proj is not None:
            self._bg("pre", lambda: __import__("klacut.qc.engine", fromlist=["x"]).preflight(proj, sess.dir))
        self._update_ok()

    # ------------------------------------------------------------------ nền
    def _bg(self, name, fn):
        def work():
            try:
                self.br.done.emit(name, fn(), None)
            except Exception as e:                     # báo lên giao diện
                self.br.done.emit(name, None, e)
        th = threading.Thread(target=work, daemon=True, name=f"exp-{name}")
        self._threads.append(th)
        th.start()

    def wait_idle(self, timeout: float = 300):
        for th in list(self._threads):
            th.join(timeout)

    def _done(self, name, res, err):
        if name == "pre":
            if err is not None:
                self.pre = {"overall": "QC_LOI", "overall_label": f"QC lỗi: {err}", "counts": {}, "can_export": True,
                            "findings": []}
            else:
                self.pre = res
            self._show_pre()
        elif name == "cap":
            if err is not None:
                QMessageBox.warning(self, "Bộ mã hóa", str(err))
                return
            e = res["encoders"]
            QMessageBox.information(self, "Bộ mã hóa", f"{res['w']}x{res['h']} @ {res['fps']} fps\n"
                                    f"NVENC: {'được' if e['h264_nvenc']['ok'] else 'KHÔNG – ' + e['h264_nvenc']['error'][:120]}\n"
                                    f"x264 (CPU): {'được' if e['libx264']['ok'] else 'KHÔNG – ' + e['libx264']['error'][:120]}\n"
                                    f"Sẽ dùng: {res['chosen'] or 'KHÔNG CÓ — không xuất được tổ hợp này'}")
        elif name == "frame":
            if err is not None:
                QMessageBox.warning(self, "Xem khung", str(err))
                return
            d = QDialog(self)
            d.setWindowTitle(f"Khung {res['size'][0]}x{res['size'][1]} tại {res['t']:.1f}s")
            lv = QVBoxLayout(d)
            pm = QPixmap(res["png"])
            lab = QLabel()
            lab.setPixmap(pm.scaled(560, 560, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            lv.addWidget(lab)
            if res.get("notes"):
                n = QLabel("\n".join(res["notes"][:8]))
                n.setWordWrap(True)
                lv.addWidget(n)
            d.show()

    def _show_pre(self):
        r = self.pre or {}
        cnt = r.get("counts") or {}
        col = {"DAT": "#35C46E", "CANH_BAO": "#F5A524", "LOI": "#FF8A4C", "CHAN": "#F25555", "QC_LOI": "#F25555",
               "CHUA_DU": "#F5A524"}.get(r.get("overall"), "#F2F5FA")
        blk = [f for f in r.get("findings", []) if f["id"] in (r.get("blocking") or [])]
        txt = (f"<b style='color:{col}'>{r.get('overall_label', '')}</b> — chặn {cnt.get('BLOCKER', 0)} · lỗi "
               f"{cnt.get('ERROR', 0)} · cảnh báo {cnt.get('WARNING', 0)} · thông tin {cnt.get('INFO', 0)}")
        if blk:
            txt += "<br><span style='color:#F25555'>Không xuất được khi còn lỗi chặn:</span> " + "; ".join(
                f"{f['title']}" for f in blk[:4])
        self.qc_lbl.setText(txt)
        self._update_ok()

    def _update_ok(self):
        r = self.pre
        ok = True
        if self.sess is not None:
            if r is None:
                ok = False                                   # đang kiểm tra
            elif not r.get("can_export", True):
                ok = False                                   # BLOCKER
            elif r.get("overall") in ("LOI", "CANH_BAO", "QC_LOI", "CHUA_DU"):
                ok = self.ack.isChecked()
        self.ack.setVisible(bool(r) and r.get("overall") in ("LOI", "CANH_BAO", "QC_LOI", "CHUA_DU") and r.get("can_export", True))
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)

    # ------------------------------------------------------------------ cấu hình
    def cfg(self) -> dict:
        key = self.platform.currentData()
        c = {"platform": key, "aspect": self.aspect.currentData(), "res": self.res.currentData(),
             "fps": self.fps.currentData(), "quality": self.quality.currentData(), "encoder": self.encoder.currentText(),
             "reframe": self.reframe.currentData(), "overwrite": self.overwrite.isChecked()}
        if str(key).startswith("user:"):
            c["platform"] = X.load_presets().get(key[5:], {}).get("platform") or "custom"
        return c

    def _platform_changed(self):
        key = self.platform.currentData()
        user = X.load_presets().get(key[5:]) if str(key).startswith("user:") else None
        pl = user or X.PLATFORMS.get(key) or {}
        proj_mode = key == "project"
        for w in (self.aspect, self.res, self.fps, self.reframe):
            w.setEnabled(not proj_mode)
        if pl.get("aspect"):
            self.aspect.setCurrentIndex(max(0, self.aspect.findData(pl["aspect"])))
        if pl.get("res"):
            self.res.setCurrentIndex(max(0, self.res.findData(pl["res"])))
        if pl.get("fps"):
            self.fps.setCurrentIndex(max(0, self.fps.findData(int(pl["fps"]))))
        for k, w in (("quality", self.quality), ("reframe", self.reframe)):
            if user and user.get(k):
                w.setCurrentIndex(max(0, w.findData(user[k])))
        src = (X.PLATFORMS.get(key) or {}).get("source") or ("Preset của bạn" if user else "")
        self.src_note.setText(f"Thông số: {src} (kiểm {X.VERIFIED_ON})" if src else "")
        self._refresh_info()

    def _refresh_info(self):
        p = self.proj
        if p is None:
            self.info.setText("")
            return
        try:
            c = X.normalize(self.cfg(), p)
        except X.ExportError as e:
            self.info.setText(f"<span style='color:#F25555'>{e}</span>")
            return
        from .. import project as P
        mb = X.estimate_mb(c, P.timeline_duration(p))
        same = abs(int(p["settings"]["width"]) / int(p["settings"]["height"]) - c["w"] / c["h"]) < 0.01
        self.info.setText(f"{c['w']}×{c['h']} · {c['fps']} fps · dung lượng ƯỚC TÍNH ~{mb} MB"
                          + ("" if same else f" · đổi khung: {MODE_LABEL[c['reframe']]}"))
        cur = Path(self.path.text())
        if cur.suffix.lower() == ".mp4" and self.sess is not None and cur.parent == Path(self.sess.dir) / "exports":
            self.path.setText(str(cur.parent / X.default_name(p, c)))

    def add_config(self):
        if self.proj is None:
            return
        try:
            c = X.normalize(self.cfg(), self.proj)
        except X.ExportError as e:
            QMessageBox.warning(self, "Xuất video", str(e))
            return
        out = self.path.text().strip()
        if any(Path(x["out"]) == Path(out) for x in self.configs):
            out = str(Path(out).with_name(X.default_name(self.proj, c)))
        if any(Path(x["out"]) == Path(out) for x in self.configs):
            QMessageBox.warning(self, "Xuất video", "Đã có cấu hình ghi vào file này — đổi tên file")
            return
        self.configs.append({"cfg": self.cfg(), "out": out})
        self.lst.addItem(f"{c['w']}×{c['h']} @{c['fps']} · {X.QUALITY_LABEL[c['quality']]} · {Path(out).name}")

    def remove_config(self):
        r = self.lst.currentRow()
        if 0 <= r < len(self.configs):
            self.configs.pop(r)
            self.lst.takeItem(r)

    def jobs(self) -> list[dict]:
        """[(cfg, out)] sẽ xuất."""
        return list(self.configs) or [{"cfg": self.cfg(), "out": self.path.text().strip()}]

    def browse(self):
        p, _ = QFileDialog.getSaveFileName(self, "Lưu video", self.path.text(), "MP4 (*.mp4)")
        if p:
            self.path.setText(p)

    def _accept(self):
        for j in self.jobs():
            out = Path(j["out"])
            if out.exists() and not j["cfg"].get("overwrite"):
                q = QMessageBox.question(self, "Ghi đè?", f"Đã có file:\n{out}\n\nGhi đè file này?")
                if q != QMessageBox.StandardButton.Yes:
                    return
                j["cfg"]["overwrite"] = True
        self.accept()

    def preview_frame(self):
        if self.sess is None:
            return
        c = self.cfg()
        if c["platform"] == "project":
            QMessageBox.information(self, "Xem khung", "Đang giữ khung dự án — chọn tỷ lệ / nền tảng khác để xem.")
            return
        sess, aspect, mode = self.sess, c["aspect"], c["reframe"]
        self._bg("frame", lambda: sess.execute("reframe_preview", {"aspect": aspect, "mode": mode}))

    def check_encoder(self):
        if self.proj is None:
            return
        try:
            c = X.normalize(self.cfg(), self.proj)
        except X.ExportError as e:
            QMessageBox.warning(self, "Bộ mã hóa", str(e))
            return
        self._bg("cap", lambda: X.capability(c["w"], c["h"], c["fps"], c["encoder"]))

    def save_preset(self):
        name, ok = QInputDialog.getText(self, "Lưu preset", "Tên preset:")
        if ok and name.strip():
            X.save_preset(name.strip(), self.cfg())
            self.platform.addItem(f"★ {name.strip()}", f"user:{name.strip()}")

    def dup_preset(self):
        key = self.platform.currentData()
        src = key[5:] if str(key).startswith("user:") else key
        name, ok = QInputDialog.getText(self, "Nhân bản preset", f"Tên bản sao của '{self.platform.currentText()}':")
        if ok and name.strip():
            X.duplicate_preset(src, name.strip())
            self.platform.addItem(f"★ {name.strip()}", f"user:{name.strip()}")

    def open_qc(self):
        mw = self.parent()
        if mw is not None and hasattr(mw, "open_qc"):
            mw.open_qc(report=self.pre)


class ExportQueueWindow(QDialog):
    COLS = ["Job", "Cấu hình", "Trạng thái", "Tiến độ", "Tốc độ", "Thời gian", "File", "Kiểm tra / lỗi"]
    ST = {"queued": "Chờ", "running": "Đang xuất", "verifying": "Đang kiểm tra file", "done": "Xong",
          "failed": "LỖI", "cancelled": "Đã hủy", "interrupted": "Gián đoạn"}
    COL = {"done": "#35C46E", "failed": "#F25555", "cancelled": "#98A3B3", "running": "#4DA6FF", "verifying": "#4DA6FF",
           "queued": "#F2F5FA", "interrupted": "#F5A524"}

    def __init__(self, main, queue: X.ExportQueue):
        super().__init__(main)
        self.setWindowTitle("Xuất video — hàng đợi")
        self.setModal(False)
        self.resize(1080, 380)
        self.q = queue
        self.br = _Bridge()
        self.br.job.connect(self._on_job)
        v = QVBoxLayout(self)
        lab = QLabel("Mỗi lúc xuất MỘT job (không chạy mã hóa chồng). Mỗi file được kiểm tra sau xuất trước khi đổi tên "
                     "thành file đích; file chưa đạt giữ tên *.LOI_kiem_tra.mp4.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for i, w in enumerate((150, 170, 120, 70, 70, 80, 220, 260)):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._sel)
        v.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(120)
        v.addWidget(self.detail)
        row = QHBoxLayout()
        for text, fn in (("Hủy job đang chọn", self.cancel), ("Mở thư mục file", self.open_folder)):
            b = QPushButton(text)
            b.clicked.connect(lambda checked=False, fn=fn: fn())
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.refresh()

    def hook(self, job):                    # gọi từ luồng xuất -> chuyển về luồng giao diện
        self.br.job.emit(dict(job))

    def _on_job(self, job):
        self.refresh()

    def refresh(self):
        items = self.q.items
        self.table.setRowCount(len(items))
        for r, j in enumerate(items):
            c = j["cfg"]
            vr = j.get("verify") or {}
            bad = [x["name"] for x in vr.get("checks", []) if not x["ok"]]
            chk = ("Đạt " + str(len(vr.get("checks", []))) + " mục kiểm tra" if vr.get("ok") else
                   ("Không đạt: " + ", ".join(bad[:3]) if bad else "")) if vr else ""
            vals = [j["id"], f"{c['w']}×{c['h']} @{c['fps']} {c.get('encoder', '')}", self.ST.get(j["status"], j["status"]),
                    f"{j.get('progress', 0) * 100:.0f}%", f"{j['speed']:.2f}×" if j.get("speed") else "",
                    f"{j['seconds']:.0f}s" if j.get("seconds") else "", Path(j["out"]).name,
                    j.get("error") or chk]
            for col, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if col == 2:
                    it.setForeground(QColor(self.COL.get(j["status"], "#F2F5FA")))
                it.setToolTip(str(val))
                self.table.setItem(r, col, it)

    def _cur(self):
        r = self.table.currentRow()
        return self.q.items[r] if 0 <= r < len(self.q.items) else None

    def _sel(self):
        j = self._cur()
        if not j:
            return
        lines = [f"{j['id']} · {self.ST.get(j['status'], j['status'])} · {j['out']}"]
        lines += [f"Ghi chú: {n}" for n in j.get("notes") or []]
        if j.get("error"):
            lines.append(f"Lỗi: {j['error']}")
        for x in (j.get("verify") or {}).get("checks", []):
            lines.append(f"{'✓' if x['ok'] else '✗'} {x['name']} {x['detail']}")
        self.detail.setPlainText("\n".join(lines))

    def cancel(self):
        j = self._cur()
        if j and j["status"] in ("queued", "running", "verifying"):
            self.q.cancel(j["id"])

    def open_folder(self):
        j = self._cur()
        if j:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(j["out"]).parent)))
