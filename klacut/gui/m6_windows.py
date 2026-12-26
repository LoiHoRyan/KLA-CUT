"""Mốc 6 – Cửa sổ Lịch sử phiên bản (Bản dựng V1, V2… — khác track V1/V2), Khôi phục khi gián đoạn, Dữ liệu dự án."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


class _Bridge(QObject):
    done = Signal(str, object, object)


class _BgMixin:
    def _init_bg(self):
        self._threads: list[threading.Thread] = []
        self.br = _Bridge()
        self.br.done.connect(self._done)

    def _bg(self, name, fn):
        def work():
            try:
                self.br.done.emit(name, fn(), None)
            except Exception as e:                       # báo lên giao diện
                self.br.done.emit(name, None, e)
        th = threading.Thread(target=work, daemon=True, name=f"m6-{name}")
        self._threads.append(th)
        th.start()

    def wait_idle(self, timeout: float = 300):
        for th in list(self._threads):
            th.join(timeout)


def _btn(text, fn, tip=""):
    b = QPushButton(text)
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class VersionsWindow(QDialog, _BgMixin):
    COLS = ["Bản dựng", "Thời gian", "Loại", "Ghi chú", "Thời lượng", "Clip", "QC", "Asset thiếu"]

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Lịch sử phiên bản bản dựng (Bản dựng V1, V2… — không phải track V1/V2)")
        self.setModal(False)
        self.resize(1100, 600)
        self._init_bg()
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        for b in (_btn("Lưu phiên bản…", self.save, "Lưu bản dựng hiện tại (kèm ảnh, EDL Quick Edit, QC)"),
                  _btn("So sánh với hiện tại", lambda: self.compare(None)),
                  _btn("So sánh 2 bản đã chọn", self.compare2, "Giữ Ctrl để chọn 2 dòng"),
                  _btn("Khôi phục bản đã chọn…", self.restore, "Tự lưu bản trước khi khôi phục; không xóa lịch sử"),
                  _btn("Làm mới", self.refresh)):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for i, w in enumerate((90, 140, 150, 220, 80, 50, 110, 80)):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._sel)
        sp.addWidget(self.table)
        side = QWidget()
        sv = QVBoxLayout(side)
        self.thumb = QLabel("")
        self.thumb.setMinimumSize(200, 200)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sv.addWidget(self.thumb)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        sv.addWidget(self.detail, 1)
        sp.addWidget(side)
        sp.setStretchFactor(0, 3)
        v.addWidget(sp, 1)
        self.vs: list = []
        self.refresh()

    def sess(self):
        return getattr(self.main, "sess", None)

    def refresh(self):
        s = self.sess()
        if s is None:
            return
        from .. import versions as V
        try:
            self.vs = V.index(s.dir)["versions"]
        except V.VersionError as e:
            QMessageBox.warning(self, "Phiên bản", str(e))
            return
        self.table.setRowCount(len(self.vs))
        for r, x in enumerate(reversed(self.vs)):
            sm = x.get("summary") or {}
            qc = x.get("qc") or {}
            vals = [f"Bản dựng {x['id']}", x["time"].replace("T", " "), x.get("kind_label", ""), x.get("note", ""),
                    f"{sm.get('duration', 0):.1f}s", sm.get("clips", ""), qc.get("overall") or "chưa QC",
                    sum(1 for a in x.get("assets", []) if not a["exists"])]
            for c, val in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(val)))

    def _rows(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [list(reversed(self.vs))[r] for r in rows]

    def _sel(self):
        rows = self._rows()
        if not rows:
            return
        x = rows[0]
        s = self.sess()
        th = x.get("thumb")
        if th and s is not None and (Path(s.dir) / "versions" / th).exists():
            self.thumb.setPixmap(QPixmap(str(Path(s.dir) / "versions" / th)).scaled(
                220, 220, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.thumb.setText("(không có ảnh)")
        info = {k: x.get(k) for k in ("id", "time", "note", "kind_label", "summary", "qe", "qc", "edl_hash")}
        info["asset"] = [f"{a['media']} {a['name']} {'OK' if a['exists'] else 'THIẾU'}" for a in x.get("assets", [])]
        self.detail.setPlainText(json.dumps(info, ensure_ascii=False, indent=1))

    def save(self):
        s = self.sess()
        if s is None:
            return
        note, ok = QInputDialog.getText(self, "Lưu phiên bản", "Ghi chú thay đổi:")
        if not ok:
            return
        self._bg("save", lambda: s.execute("version_save", {"note": note}))

    def compare(self, b):
        rows = self._rows()
        s = self.sess()
        if not rows or s is None:
            return
        self._bg("cmp", lambda: s.execute("version_compare", {"a": rows[0]["id"]} | ({"b": b} if b else {})))

    def compare2(self):
        rows = self._rows()
        if len(rows) != 2:
            QMessageBox.information(self, "So sánh", "Chọn đúng 2 phiên bản (giữ Ctrl).")
            return
        s = self.sess()
        a, b = sorted(rows, key=lambda x: x["n"])
        self._bg("cmp", lambda: s.execute("version_compare", {"a": a["id"], "b": b["id"]}))

    def restore(self):
        rows = self._rows()
        s = self.sess()
        if not rows or s is None:
            return
        x = rows[0]
        box = QMessageBox(self)
        box.setWindowTitle("Khôi phục phiên bản")
        box.setText(f"Khôi phục Bản dựng {x['id']} ({x['time']})?\n\nBản hiện tại được TỰ LƯU thành phiên bản mới trước; "
                    "lịch sử không bị xóa; có thể Hoàn tác (Ctrl+Z).")
        cb = QCheckBox("Khôi phục cả Quick Edit (storyboard / EDL / lời thoại)")
        cb.setEnabled(bool((x.get("files") or {}).get("qe")))
        box.setCheckBox(cb)
        ok = box.addButton("Khôi phục", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not ok:
            return
        qe = cb.isChecked()
        self._bg("restore", lambda: s.execute("version_restore", {"version": x["id"], "restore_qe": qe}))

    def _done(self, name, res, err):
        if err is not None:
            QMessageBox.warning(self, "Phiên bản", str(err))
            return
        if name == "cmp":
            lines = [f"So sánh {res['a']} ↔ {res['b']}", f"A: {res['summary_a']}", f"B: {res['summary_b']}", ""]
            for c in res["changes"][:200]:
                lines.append(f"• {c['what']}: {c.get('before', '')} → {c.get('after', c.get('change', ''))}")
            if res.get("storyboard"):
                lines.append(f"Storyboard: {json.dumps(res['storyboard'], ensure_ascii=False)}")
            self.detail.setPlainText("\n".join(lines) if res["changes"] or res.get("storyboard") else "Không khác nhau.")
            return
        if name == "restore":
            QMessageBox.information(self, "Phiên bản", f"Đã khôi phục {res['restored']} (bản trước lưu thành "
                                    f"{res['saved_before']}). Quick Edit: {res.get('qe', 'không đổi')}")
            if hasattr(self.main, "reload"):
                self.main.reload(force=True)
            qp = getattr(self.main, "qe_panel", None)
            if qp is not None and res.get("qe") == "đã khôi phục" and self.sess() is not None:
                qp.set_project(self.sess().dir)
        self.refresh()


class RecoveryDialog(QDialog, _BgMixin):
    """Phiên làm việc chưa hoàn tất: việc đã xong / chưa xong + Tiếp tục / Mở bản lưu / Hủy."""

    def __init__(self, main, rep: dict):
        super().__init__(main)
        self.main, self.rep, self.choice = main, rep, None
        self.setWindowTitle("Khôi phục phiên làm việc chưa hoàn tất")
        self.resize(760, 480)
        self._init_bg()
        v = QVBoxLayout(self)
        lines = []
        pr = rep["project"]
        lines.append("Dự án: " + ("đọc được" if pr["ok"] else f"LỖI — {pr.get('error')}"))
        for j in rep["exports_interrupted"]:
            c = j.get("cfg") or {}
            lines.append(f"✗ Xuất video bị gián đoạn: {Path(j['out']).name} ({c.get('w')}×{c.get('h')}) — "
                         f"file tạm {'còn' if j.get('part_exists') else 'không còn'} (không dùng tiếp được, sẽ giữ lại để kiểm tra)")
        for t in rep["qe_tasks_interrupted"]:
            lines.append(f"✗ Tác vụ Dựng nhanh đang chạy dở: {t.get('label') or t['name']} (bắt đầu {t.get('started')})")
        for p in rep["paid_unknown"]:
            lines.append(f"⚠ Yêu cầu có thể tính phí đang dở: {p['purpose']} ({p['provider']}, duyệt {p['time']}) — "
                         "KHÔNG tự gửi lại; nếu chạy lại sẽ hỏi duyệt mới")
        q = rep.get("qe") or {}
        if q.get("voice"):
            vv = q["voice"]
            lines.append(f"✓ Giọng đã tạo: {vv['files_ok']}/{vv['segments']} câu còn file (dùng lại, không tạo lại)")
        for j in rep["exports_done"][-5:]:
            lines.append(f"✓ Đã xuất xong: {Path(j['out']).name} ({'còn file' if j['out_ok'] else 'FILE ĐÃ MẤT'})")
        if rep.get("last_version"):
            lines.append(f"✓ Phiên bản gần nhất: {rep['last_version']['id']} ({rep['last_version']['time']})")
        if rep["leftovers"]["temp"]:
            lines.append(f"• File tạm còn lại: {len(rep['leftovers']['temp'])} (giữ nguyên — không tự xóa)")
        t = QPlainTextEdit("\n".join(lines))
        t.setReadOnly(True)
        v.addWidget(t, 1)
        note = QLabel("<b>Tiếp tục</b>: xếp lại job xuất (làm trên máy, miễn phí); tác vụ Dựng nhanh bấm lại để chạy tiếp "
                      "(phần đã xong được dùng lại). <b>Mở bản lưu</b>: dùng dữ liệu đã lưu, không chạy lại gì. "
                      "<b>Hủy</b>: bỏ các job dở. Không lựa chọn nào tự gọi lại API trả phí.")
        note.setWordWrap(True)
        v.addWidget(note)
        row = QHBoxLayout()
        row.addStretch(1)
        for text, ch in (("Tiếp tục", "continue"), ("Mở bản lưu", "open_saved"), ("Hủy", "cancel")):
            row.addWidget(_btn(text, lambda ch=ch: self._pick(ch)))
        v.addLayout(row)

    def _pick(self, ch):
        self.choice = ch
        self.accept()

    def _done(self, name, res, err):
        pass


class DataDialog(QDialog, _BgMixin):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Dữ liệu dự án — dung lượng, nguồn thiếu, relink, dọn bộ đệm")
        self.resize(900, 560)
        self._init_bg()
        v = QVBoxLayout(self)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        v.addWidget(self.info, 1)
        v.addWidget(QLabel("Bộ đệm có thể dọn (bản nháp cũ của Dựng nhanh, bộ đệm xem trước) — tích chọn rồi bấm Dọn:"))
        self.lst = QListWidget()
        v.addWidget(self.lst, 1)
        row = QHBoxLayout()
        for b in (_btn("Làm mới", self.refresh), _btn("Tìm file nguồn bị di chuyển…", self.relink),
                  _btn("Dọn các file đã chọn", self.clean)):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.cands: list = []
        self.refresh()

    def sess(self):
        return getattr(self.main, "sess", None)

    def refresh(self):
        s = self.sess()
        if s is None:
            return
        self._bg("inv", lambda: (s.execute("data_inventory", {}), s.execute("cache_clean", {"preview": True})))

    def relink(self):
        from PySide6.QtWidgets import QFileDialog
        s = self.sess()
        if s is None:
            return
        d = QFileDialog.getExistingDirectory(self, "Thư mục mới chứa file nguồn")
        if not d:
            return
        self._bg("relink", lambda: s.execute("media_relink_search", {"dirs": [d]}))

    def clean(self):
        s = self.sess()
        paths = [self.cands[i]["path"] for i in range(self.lst.count())
                 if self.lst.item(i).checkState() == Qt.CheckState.Checked]
        if not paths or s is None:
            return
        mb = sum(c["bytes"] for c in self.cands if c["path"] in paths) / 1e6
        q = QMessageBox.question(self, "Dọn bộ đệm", f"Xóa {len(paths)} file bộ đệm ({mb:.1f} MB)?\n"
                                 "Chỉ file bộ đệm tái tạo được — không đụng file gốc, phiên bản, bản xuất, _acceptance.")
        if q != QMessageBox.StandardButton.Yes:
            return
        self._bg("clean", lambda: s.execute("cache_clean", {"preview": False, "paths": paths}))

    def _done(self, name, res, err):
        if err is not None:
            QMessageBox.warning(self, "Dữ liệu dự án", str(err))
            return
        if name == "inv":
            inv, cc = res
            lines = [f"Dự án: {inv['project']}"]
            for r in inv["categories"]:
                lines.append(f"• {r['label']}: {r['bytes'] / 1e6:.1f} MB ({r['files']} file)")
            lines.append(f"Nguồn liên kết: {len(inv['linked_sources'])} (thiếu {len(inv['missing_sources'])})")
            for m in inv["missing_sources"]:
                lines.append(f"  ✗ THIẾU {m['media']}: {m['path']}")
            self.info.setPlainText("\n".join(lines))
            self.cands = cc["candidates"]
            self.lst.clear()
            for c in self.cands:
                it = QListWidgetItem(f"{c['bytes'] / 1e6:.1f} MB · {c['mtime']} · {c['path']}")
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
                self.lst.addItem(it)
        elif name == "relink":
            s = self.sess()
            done = []
            for mid, x in res["media"].items():
                good = [c for c in x["candidates"] if c["ok"]]
                if len(good) == 1:
                    s.execute("media_relink", {"media": mid, "path": good[0]["path"]})
                    done.append(f"{mid} → {good[0]['path']}")
                elif len(good) > 1:
                    done.append(f"{mid}: {len(good)} file khớp — chọn tay (không tự chọn)")
                else:
                    done.append(f"{mid}: không tìm thấy file khớp")
            QMessageBox.information(self, "Relink", "\n".join(done) or "Không có nguồn nào bị thiếu.")
            if hasattr(self.main, "reload"):
                self.main.reload(force=True)
            self.refresh()
        elif name == "clean":
            QMessageBox.information(self, "Dọn bộ đệm", f"Đã xóa {res['removed']} file, giải phóng "
                                    f"{res['freed_bytes'] / 1e6:.1f} MB. Từ chối: {len(res['refused'])}")
            self.refresh()
