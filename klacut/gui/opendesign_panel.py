"""Cửa sổ "Open Design" (nút trên thanh công cụ, cạnh TTS):
- Tạo: motion graphics (MP4) / thumbnail-poster (PNG) bằng app Open Design đang chạy trên máy → Đưa vào Timeline.
- Bộ nhận diện: tên, logo, 5 màu, font, giọng điệu → dùng cho Open Design và phụ đề KLACUT.
Mọi việc đi qua lệnh od_* — cửa sổ này không có logic riêng."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QColorDialog, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from .tts_panel import _btn, _fit_buttons

COLOR_LABELS = {"primary": "Màu chính", "secondary": "Màu phụ", "accent": "Màu nhấn", "text": "Màu chữ",
                "background": "Màu nền"}
STATUS = {"done": "Xong", "error": "Lỗi", "running": "Đang tạo", "starting": "Đang bắt đầu"}


def _ref_tag(r: dict | None) -> str:
    if not r:
        return ""
    parts = [f"{len(r[k])} {lab}" for k, lab in (("images", "ảnh"), ("videos", "video")) if r.get(k)]
    return f"  [tham chiếu: {', '.join(parts)}]" if parts else ""


class _Bridge(QObject):
    done = Signal(object, object, object)


class OpenDesignWindow(QDialog):
    def __init__(self, main):
        super().__init__(main if isinstance(main, QWidget) else None)
        self.main = main
        self.setWindowTitle("Open Design — Đồ họa & thumbnail")
        self.resize(960, 860)
        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)
        self.busy = False
        self.job_dir: Path | None = None
        self.t0 = 0.0
        self.colors: dict[str, str] = {}
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        top = QHBoxLayout()
        self.state = QLabel("Đang kiểm tra Open Design…")
        self.state.setWordWrap(True)
        top.addWidget(self.state, 1)
        top.addWidget(_btn("Kiểm tra lại", self.check))
        self.b_launch = _btn("Mở Open Design", self.launch)
        top.addWidget(self.b_launch)
        v.addLayout(top)

        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_gen(), "Tạo")
        self.tabs.addTab(self._build_brand(), "Bộ nhận diện")
        _fit_buttons(self)
        self.check()
        self.load_brands()
        self.load_jobs()

    # ------------------------------------------------------------------ giao diện
    def _build_gen(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        f = QFormLayout()
        self.kind = QComboBox()
        self.kind.addItem("Motion graphics → MP4 (intro, outro, banner động…)", "motion")
        self.kind.addItem("Thumbnail / poster → PNG", "thumbnail")
        self.kind.currentIndexChanged.connect(lambda *_: self.duration.setEnabled(self.kind.currentData() == "motion"))
        f.addRow("Loại", self.kind)
        self.brand = QComboBox()
        f.addRow("Bộ nhận diện", self.brand)
        self.duration = QDoubleSpinBox()
        self.duration.setRange(1, 60)
        self.duration.setValue(5)
        self.duration.setSuffix(" giây")
        f.addRow("Thời lượng", self.duration)
        v.addLayout(f)
        v.addWidget(QLabel("Yêu cầu (chữ trên hình giữ nguyên như bạn gõ):"))
        self.brief = QPlainTextEdit()
        self.brief.setPlaceholderText("Ví dụ: Intro 5 giây cho video review Polo KLACUT mới. Chữ lớn \"POLO KLACUT 2026\", "
                                      "logo bay vào, nền đỏ đen năng động.")
        self.brief.setMaximumHeight(120)
        v.addWidget(self.brief)
        v.addWidget(self._build_refs())
        row = QHBoxLayout()
        self.b_gen = _btn("Tạo bằng Open Design", self.generate, primary=True,
                          tip="Chạy trong app Open Design (agent Claude Code / Codex đã chọn trong app)")
        self.b_cancel = _btn("Hủy", self.cancel)
        self.b_cancel.setEnabled(False)
        row.addWidget(self.b_gen)
        row.addWidget(self.b_cancel)
        self.prog = QProgressBar()
        self.prog.setRange(0, 0)
        self.prog.setVisible(False)
        row.addWidget(self.prog, 1)
        self.elapsed = QLabel("")
        row.addWidget(self.elapsed)
        v.addLayout(row)
        v.addWidget(QLabel("Kết quả trong dự án (nhấp đúp để xem):"))
        self.jobs = QTableWidget(0, 5)
        self.jobs.setHorizontalHeaderLabels(["Thời gian", "Loại", "Yêu cầu", "Trạng thái", "Mã"])
        self.jobs.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.jobs.setColumnHidden(4, True)
        self.jobs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.jobs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.jobs.cellDoubleClicked.connect(lambda r, c: self.open_output())
        v.addWidget(self.jobs, 1)
        row = QHBoxLayout()
        self.b_place = _btn("Đưa vào Timeline (tại đầu phát)", self.place, primary=True)
        row.addWidget(self.b_place)
        row.addWidget(_btn("Xem", self.open_output))
        row.addWidget(_btn("Mở thư mục", self.open_folder))
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _build_refs(self) -> QWidget:
        """Tham chiếu bằng ảnh (màu, bố cục, kiểu chữ) và bằng video (nhịp, chuyển động)."""
        from ..opendesign import refs as RF
        g = QGroupBox("Tham chiếu (tùy chọn)")
        v = QVBoxLayout(g)
        row = QHBoxLayout()
        self.ref_lists: dict[str, QListWidget] = {}
        for kind, title, mx in (("image", "Ảnh tham chiếu", RF.MAX_IMAGES), ("video", "Video tham chiếu", RF.MAX_VIDEOS)):
            col = QVBoxLayout()
            col.addWidget(QLabel(f"{title} (tối đa {mx})"))
            lw = QListWidget()
            lw.setMaximumHeight(78)
            lw.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.ref_lists[kind] = lw
            col.addWidget(lw)
            br = QHBoxLayout()
            br.addWidget(_btn("Thêm ảnh…" if kind == "image" else "Thêm video…",
                              lambda checked=False, k=kind: self.add_refs(k)))
            br.addWidget(_btn("Bỏ", lambda checked=False, k=kind: self.remove_refs(k)))
            br.addStretch(1)
            col.addLayout(br)
            row.addLayout(col, 1)
        v.addLayout(row)
        self.ref_note = QLineEdit()
        self.ref_note.setPlaceholderText("Lấy gì từ tham chiếu? Vd: màu và kiểu chữ của ảnh; nhịp chuyển cảnh, chữ bay "
                                         "vào như video")
        v.addWidget(self.ref_note)
        hint = QLabel("Video được gửi cho Open Design dạng khung hình chính + số đo nhịp (agent không xem video trực "
                      "tiếp). Chỉ lấy phong cách — không chép logo, chữ, người trong mẫu.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8B9099;")
        v.addWidget(hint)
        return g

    def add_refs(self, kind: str):
        from ..opendesign import refs as RF
        if kind == "image":
            exts = " ".join(f"*{e}" for e in sorted(RF.IMAGE_OK | RF.IMAGE_CONVERT))
            files, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh tham chiếu", "", f"Ảnh ({exts})")
            mx = RF.MAX_IMAGES
        else:
            exts = " ".join(f"*{e}" for e in sorted(RF.VIDEO_EXT))
            files, _ = QFileDialog.getOpenFileNames(self, "Chọn video tham chiếu", "", f"Video ({exts})")
            mx = RF.MAX_VIDEOS
        lw = self.ref_lists[kind]
        have = {lw.item(i).data(256) for i in range(lw.count())}
        for f in files:
            if f in have:
                continue
            if lw.count() >= mx:
                QMessageBox.information(self, "Tham chiếu", f"Tối đa {mx} {'ảnh' if kind == 'image' else 'video'}.")
                break
            it = QListWidgetItem(Path(f).name)
            it.setData(256, f)
            it.setToolTip(f)
            lw.addItem(it)

    def remove_refs(self, kind: str):
        lw = self.ref_lists[kind]
        for it in lw.selectedItems() or ([lw.item(lw.count() - 1)] if lw.count() else []):
            lw.takeItem(lw.row(it))

    def ref_paths(self, kind: str) -> list[str]:
        lw = self.ref_lists[kind]
        return [lw.item(i).data(256) for i in range(lw.count())]

    def _build_brand(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("Bộ đã lưu:"))
        self.brand_pick = QComboBox()
        self.brand_pick.currentIndexChanged.connect(lambda *_: self._fill_brand())
        row.addWidget(self.brand_pick, 1)
        row.addWidget(_btn("Mới", self._new_brand))
        v.addLayout(row)
        f = QFormLayout()
        self.b_name = QLineEdit()
        f.addRow("Tên thương hiệu", self.b_name)
        lr = QHBoxLayout()
        self.b_logo = QLineEdit()
        lr.addWidget(self.b_logo, 1)
        lr.addWidget(_btn("Chọn…", self._pick_logo))
        f.addRow("Logo (PNG)", lr)
        self.color_btns: dict[str, QPushButton] = {}
        for k, lab in COLOR_LABELS.items():
            b = QPushButton()
            b.clicked.connect(lambda checked=False, key=k: self._pick_color(key))
            self.color_btns[k] = b
            f.addRow(lab, b)
        self.f_head = QFontComboBox()
        self.f_body = QFontComboBox()
        f.addRow("Font tiêu đề", self.f_head)
        f.addRow("Font nội dung / phụ đề", self.f_body)
        self.b_tone = QPlainTextEdit()
        self.b_tone.setMaximumHeight(70)
        self.b_tone.setPlaceholderText("Giọng điệu, phong cách (vd: năng động, thể thao, trẻ trung; tránh màu pastel)")
        f.addRow("Phong cách", self.b_tone)
        v.addLayout(f)
        row = QHBoxLayout()
        row.addWidget(_btn("Lưu", lambda: self.save_brand(False), primary=True))
        row.addWidget(_btn("Lưu + đưa vào Open Design", lambda: self.save_brand(True)))
        row.addWidget(_btn("Áp vào phụ đề dự án", self.apply_brand))
        row.addStretch(1)
        v.addLayout(row)
        v.addStretch(1)
        self._new_brand()
        return w

    # ------------------------------------------------------------------ chạy nền
    def _bg(self, tag, fn):
        def work():
            try:
                self.bridge.done.emit(tag, fn(), None)
            except Exception as e:  # noqa: BLE001 — chuyển lỗi lên giao diện
                self.bridge.done.emit(tag, None, e)
        threading.Thread(target=work, daemon=True).start()

    def _sess(self):
        return getattr(self.main, "sess", None)

    def _need_project(self):
        """Kết quả Open Design lưu trong dự án → chưa mở dự án thì hỏi mở/tạo (không im lặng bỏ qua)."""
        s = self._sess()
        if s is not None:
            return s
        box = QMessageBox(self)
        box.setWindowTitle("Open Design")
        box.setText("Chưa mở dự án KLACUT.\nKết quả Open Design được lưu trong dự án, nên cần mở hoặc tạo dự án trước.")
        b_new = box.addButton("Dự án mới…", QMessageBox.ButtonRole.AcceptRole)
        b_open = box.addButton("Mở dự án…", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_new and hasattr(self.main, "new_project"):
            self.main.new_project()
        elif clicked is b_open and hasattr(self.main, "open_dialog"):
            self.main.open_dialog()
        s = self._sess()
        if s is not None:
            self.check()
            self.load_jobs()
        return s

    def _done(self, tag, res, err):
        if tag == "check":
            if err:
                self.state.setText(f"Open Design: lỗi kiểm tra — {err}")
                return
            self.status = res
            if not res["installed"]:
                txt, color = "Open Design: CHƯA CÀI — tải bản Windows tại open-design.ai, mở app một lần.", "#d64545"
            elif res["running"]:
                txt, color = "Open Design: Sẵn sàng", "#2e9e5b"
            else:
                txt, color = f"Open Design: {res['detail']}", "#c98a1b"
            self.state.setText(txt)
            self.state.setStyleSheet(f"color: {color};")
            self.b_launch.setEnabled(bool(res["installed"]))
            return
        if tag == "gen":
            self._set_busy(False)
            self.load_jobs()
            if err:
                QMessageBox.warning(self, "Open Design", str(err))
            else:
                self.state.setText(f"Đã tạo xong trong {res['seconds']:.0f} s: {Path(res['output']).name}")
                self._select_job(res["job"])
            return
        if tag == "brand_save":
            if err:
                QMessageBox.warning(self, "Bộ nhận diện", str(err))
                return
            self.load_brands(res["brand"]["id"])
            msg = "Đã lưu bộ nhận diện."
            if res.get("synced"):
                msg += " Đã đưa vào Open Design."
            elif res.get("sync_error"):
                msg += f" Chưa đưa vào Open Design: {res['sync_error']}"
            QMessageBox.information(self, "Bộ nhận diện", msg)

    def _set_busy(self, on: bool, msg: str = ""):
        self.busy = on
        self.prog.setVisible(on)
        self.b_gen.setEnabled(not on)
        self.b_cancel.setEnabled(on)
        if on:
            self.t0 = time.time()
            self.timer.start()
        else:
            self.timer.stop()
            self.elapsed.setText("")
        if msg:
            self.state.setText(msg)

    def _tick(self):
        s = int(time.time() - self.t0)
        self.elapsed.setText(f"{s // 60}:{s % 60:02d}")

    # ------------------------------------------------------------------ hành động
    def check(self):
        s = self._sess()
        if s is None:
            self.state.setText("Chưa mở dự án KLACUT — mở hoặc tạo dự án để tạo đồ họa")
            self.state.setStyleSheet("color: #c98a1b;")
            return
        self._bg("check", lambda: s.execute("od_status", {}, actor="user"))

    def launch(self):
        from .. import opendesign as OD
        for d in OD.install_dirs():
            exe = d / "Open Design.exe"
            if exe.is_file():
                subprocess.Popen([str(exe)], close_fds=True)
                self.state.setText("Đang mở Open Design… chờ app lên rồi bấm Kiểm tra lại.")
                return
        QMessageBox.information(self, "Open Design", "Chưa tìm thấy app Open Design trên máy.")

    def generate(self):
        if self.busy:
            return
        s = self._need_project()
        if s is None:
            return
        brief = self.brief.toPlainText().strip()
        if not brief:
            QMessageBox.information(self, "Open Design", "Nhập yêu cầu trước.")
            return
        args = {"kind": self.kind.currentData(), "brief": brief, "duration": self.duration.value()}
        if self.brand.currentData():
            args["brand"] = self.brand.currentData()
        imgs, vids = self.ref_paths("image"), self.ref_paths("video")
        if imgs:
            args["ref_images"] = imgs
        if vids:
            args["ref_videos"] = vids
        if (imgs or vids) and self.ref_note.text().strip():
            args["ref_note"] = self.ref_note.text().strip()
        self.job_dir = None
        self._set_busy(True, ("Đang chuẩn bị tham chiếu rồi gửi Open Design… " if (imgs or vids) else "")
                       + "Open Design đang làm (agent thiết kế + dựng; thường vài phút)…")
        self._bg("gen", lambda: s.execute("od_generate", args, actor="user"))

    def cancel(self):
        s = self._sess()
        if not s:
            return
        base = s.assets / "opendesign"
        jobs = sorted(base.glob("*/klacut_job.json")) if base.is_dir() else []
        if jobs:
            (jobs[-1].parent / "cancel.flag").write_text("1", encoding="utf-8")
            self.state.setText("Đang hủy…")

    def load_jobs(self):
        s = self._sess()
        self.jobs.setRowCount(0)
        if s is None:
            return
        try:
            jobs = s.execute("od_jobs", {}, actor="user")["jobs"]
        except Exception as e:  # noqa: BLE001
            self.state.setText(f"Không đọc được danh sách: {e}")
            return
        for j in jobs:
            r = self.jobs.rowCount()
            self.jobs.insertRow(r)
            vals = [j.get("created", "")[5:16].replace("T", " "), "MP4" if j["kind"] == "motion" else "PNG",
                    j.get("brief", "") + _ref_tag(j.get("refs")), STATUS.get(j.get("status"), j.get("status", "")) +
                    (f": {j['error'][:80]}" if j.get("error") else ""), j["job"]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 3 and j.get("error"):
                    it.setToolTip(j["error"])
                self.jobs.setItem(r, c, it)

    def _select_job(self, job):
        for r in range(self.jobs.rowCount()):
            if self.jobs.item(r, 4).text() == job:
                self.jobs.selectRow(r)
                return

    def _cur_job(self) -> dict | None:
        s = self._sess()
        rows = sorted({i.row() for i in self.jobs.selectedIndexes()})
        if not s or not rows:
            QMessageBox.information(self, "Open Design", "Chọn 1 kết quả trong danh sách.")
            return None
        job = self.jobs.item(rows[0], 4).text()
        return next((j for j in s.execute("od_jobs", {}, actor="user")["jobs"] if j["job"] == job), None)

    def open_output(self):
        j = self._cur_job()
        if j and j.get("output_path"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(j["output_path"]))

    def open_folder(self):
        j = self._cur_job()
        if j:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._sess().assets / "opendesign" / j["job"])))

    def place(self):
        if self._need_project() is None:
            return
        j = self._cur_job()
        if not j:
            return
        if j.get("status") != "done":
            QMessageBox.information(self, "Open Design", "Việc này chưa có kết quả.")
            return
        tl = getattr(self.main, "timeline", None)
        start = round(float(getattr(tl, "playhead", 0.0) or 0.0), 3)
        r = self.main.run_cmd("od_place", {"job": j["job"], "start": start}) if hasattr(self.main, "run_cmd") \
            else self._sess().execute("od_place", {"job": j["job"], "start": start}, actor="user")
        if r:
            self.state.setText(f"Đã đưa vào {r['track']} tại {start:.2f} s (Ctrl+Z để gỡ)")

    # ------------------------------------------------------------------ bộ nhận diện
    def load_brands(self, select: str | None = None):
        from ..opendesign import brand as BR
        brands = BR.list_brands()
        cur = select or self.brand.currentData()
        self.brand.blockSignals(True)
        self.brand_pick.blockSignals(True)
        self.brand.clear()
        self.brand_pick.clear()
        self.brand.addItem("(không dùng)", None)
        for b in brands:
            self.brand.addItem(b["name"], b["id"])
            self.brand_pick.addItem(b["name"], b["id"])
        for cb in (self.brand, self.brand_pick):
            i = cb.findData(cur)
            if i >= 0:
                cb.setCurrentIndex(i)
        self.brand.blockSignals(False)
        self.brand_pick.blockSignals(False)
        self._fill_brand()

    def _paint_colors(self):
        for k, b in self.color_btns.items():
            c = self.colors[k]
            fg = "#000000" if QColor(c).lightness() > 140 else "#FFFFFF"
            b.setText(c)
            b.setStyleSheet(f"background:{c}; color:{fg}; border:1px solid #555; padding:4px 10px;")

    def _new_brand(self):
        from ..opendesign import brand as BR
        self.brand_pick.setCurrentIndex(-1)
        self.b_name.setText("")
        self.b_logo.setText("")
        self.colors = dict(BR.DEFAULT["colors"])
        self.f_head.setCurrentText(BR.DEFAULT["fonts"]["heading"])
        self.f_body.setCurrentText(BR.DEFAULT["fonts"]["body"])
        self.b_tone.setPlainText("")
        self._paint_colors()

    def _fill_brand(self):
        from ..opendesign import brand as BR
        bid = self.brand_pick.currentData()
        if not bid:
            return
        b = BR.load(bid)
        self.b_name.setText(b["name"])
        self.b_logo.setText(b.get("logo") or "")
        self.colors = dict(b["colors"])
        self.f_head.setCurrentText(b["fonts"]["heading"])
        self.f_body.setCurrentText(b["fonts"]["body"])
        self.b_tone.setPlainText(b.get("tone") or "")
        self._paint_colors()

    def _pick_logo(self):
        f, _ = QFileDialog.getOpenFileName(self, "Chọn logo", "", "Ảnh (*.png *.jpg *.jpeg *.svg *.webp)")
        if f:
            self.b_logo.setText(f)

    def _pick_color(self, key):
        c = QColorDialog.getColor(QColor(self.colors[key]), self, COLOR_LABELS[key])
        if c.isValid():
            self.colors[key] = c.name().upper()
            self._paint_colors()

    def _brand_dict(self) -> dict:
        return {"name": self.b_name.text().strip(), "logo": self.b_logo.text().strip(), "colors": dict(self.colors),
                "fonts": {"heading": self.f_head.currentText(), "body": self.f_body.currentText()},
                "tone": self.b_tone.toPlainText().strip()}

    def save_brand(self, sync: bool):
        """Bộ nhận diện lưu chung (~/.klacut/brands), không cần mở dự án."""
        b = self._brand_dict()

        def work():
            from .. import opendesign as OD
            from ..opendesign import brand as BR
            saved = BR.save(b)
            pkg = BR.od_package(saved)
            res = {"brand": saved, "package": str(pkg), "synced": False}
            if sync:
                try:
                    res["design_system"] = OD.Client().design_system_import(pkg)
                    res["synced"] = True
                except OD.ODError as e:
                    res["sync_error"] = str(e)
            return res
        self._bg("brand_save", work)

    def apply_brand(self):
        bid = self.brand_pick.currentData()
        if not bid:
            QMessageBox.information(self, "Bộ nhận diện", "Lưu bộ nhận diện trước.")
            return
        if self._need_project() is None:
            return
        r = self.main.run_cmd("od_brand_apply", {"brand": bid}) if hasattr(self.main, "run_cmd") else None
        if r:
            self.state.setText("Đã áp màu/font vào phụ đề dự án (Ctrl+Z để hoàn tác)")
