"""THƯ VIỆN PHONG CÁCH (Mốc 4) — nằm trong cửa sổ Video tham chiếu (tab thứ 2, không tạo tab chính mới).

Học phong cách từ video MP4/MOV (chọn nhiều / kéo thả), link, dự án KLACUT cũ (chỉ đọc), nhập bảng prompt cũ;
AI LOCAL mặc định (không phí), Gemini chỉ khi chọn + xác nhận chi phí từng lần, lỗi thì báo (không tự đổi dịch vụ).
Xem 7 nhóm (bằng chứng, độ tin cậy), sửa thông số thực thi, nhân bản / đổi tên / xóa (thùng rác) / xuất / nhập,
kết hợp theo nhóm (xử lý xung đột), thử áp vào AI AUTOEDIT SMART KLACUT, so sánh 2 bản dựng.
"""
from __future__ import annotations

import json
import queue
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .. import style_preset as SP

VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi")
BTN_W = 132


def _btn(text, fn, tip="", w=BTN_W):
    b = QPushButton(text)
    b.setMinimumWidth(w)
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class _Bridge(QObject):
    say = Signal(str)
    prog = Signal(int, int)
    done = Signal(object, object)          # (kết quả, lỗi)


class _Dropper(QListWidget):
    """Danh sách preset nhận kéo-thả file video để học."""
    dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setIconSize(QSize(72, 72))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if not e.mimeData().hasUrls():
            return super().dropEvent(e)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
        e.acceptProposedAction()
        self.dropped.emit(paths)


class CombineDialog(QDialog):
    """Chọn preset cho từng nhóm + cách xử lý xung đột (xem trước ngay)."""

    def __init__(self, parent, items: list, preselect: list | None = None):
        super().__init__(parent)
        self.setWindowTitle("Kết hợp phong cách theo nhóm")
        self.resize(760, 520)
        self.items = items
        self.prio: dict = {}
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Mỗi nhóm lấy từ 1 phong cách (bỏ trống = không áp nhóm đó). Phong cách thành phần không bị sửa."))
        g = QGridLayout()
        self.cb: dict = {}
        pre = list(preselect or [])
        for r, grp in enumerate(SP.GROUPS):
            g.addWidget(QLabel(SP.GROUP_LABEL[grp]), r, 0)
            cb = QComboBox()
            cb.addItem("— không áp —", None)
            for x in items:
                cb.addItem(f"{x['name']}  (tin cậy {x.get('confidence', {}).get(grp, 0):.2f})", x["id"])
            if pre:
                cb.setCurrentIndex(max(cb.findData(pre[r % len(pre)]), 0))
            cb.currentIndexChanged.connect(lambda *_: self._preview())
            self.cb[grp] = cb
            g.addWidget(cb, r, 1)
        g.setColumnStretch(1, 1)
        v.addLayout(g)
        self.conf_box = QGroupBox("Xung đột (chọn cách xử lý)")
        self.conf_lay = QFormLayout(self.conf_box)
        v.addWidget(self.conf_box)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color:#98A3B3")
        v.addWidget(self.info, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._preview()

    def selection(self) -> dict:
        return {g: cb.currentData() for g, cb in self.cb.items() if cb.currentData()}

    def priority(self) -> dict:
        return dict(self.prio)

    def _preview(self):
        while self.conf_lay.rowCount():
            self.conf_lay.removeRow(0)
        sel = self.selection()
        if not sel:
            self.info.setText("Chưa chọn nhóm nào.")
            return
        try:
            r = SP.combine(sel, self.prio)
        except Exception as e:
            self.info.setText(f"Lỗi: {e}")
            return
        for c in r["conflicts"]:
            cb = QComboBox()
            for k, lab in c["options"].items():
                cb.addItem(lab, k)
            cb.setCurrentIndex(max(cb.findData(c["chosen"]), 0))
            cb.activated.connect(lambda *_, cid=c["id"], w=cb: self._set_prio(cid, w.currentData()))
            lab = QLabel(c["text"])
            lab.setWordWrap(True)
            self.conf_lay.addRow(lab, cb)
        if not r["conflicts"]:
            self.conf_lay.addRow(QLabel("Không có xung đột."))
        q = SP.to_qe(r["preset"])
        self.info.setText("Sẽ áp: " + json.dumps({**q["config"], **{k: v for k, v in q["plan"].items()
                                                                    if k != "structure"}},
                                                  ensure_ascii=False)[:900])

    def _set_prio(self, cid, val):
        self.prio[cid] = val
        QTimer.singleShot(0, self._preview)

    def _ok(self):
        if not self.selection():
            QMessageBox.information(self, "Kết hợp", "Chọn ít nhất 1 nhóm.")
            return
        self.accept()


class StyleLibraryWidget(QWidget):
    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.cur: dict | None = None
        self.br = _Bridge()
        self.br.say.connect(self._on_say)
        self.br.prog.connect(self._on_prog)
        self.br.done.connect(self._on_done)
        self.jobs: queue.Queue = queue.Queue()
        self.cancel_ev = threading.Event()
        self.running = False
        self.n_total = 0
        self.n_done = 0
        self.errors: list = []
        self._build()
        self.reload()

    # ------------------------------------------------------------------ giao diện
    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Máy phân tích"))
        self.engine = QComboBox()
        self.engine.addItem("AI LOCAL (trên máy, không phí)", "local")
        self.engine.addItem("GEMINI (cloud, hỏi phí mỗi lần)", "gemini")
        self.engine.setMinimumWidth(220)
        try:                                      # nguồn mặc định chọn ở AI & Chi phí (vẫn hỏi phí mỗi lần nếu cloud)
            from ..ai_hub.router import default_for
            if default_for("video_understanding") == "gemini":
                self.engine.setCurrentIndex(1)
        except Exception as e:                    # cấu hình hỏng -> giữ AI LOCAL
            print(f"[style_library] bỏ qua nguồn mặc định: {e}")
        r1.addWidget(self.engine)
        self.ck_vl = QCheckBox("Qwen3-VL")
        self.ck_vl.setChecked(True)
        self.ck_vl.setToolTip("Qwen3-VL đọc khung hình để học phụ đề / bố cục (trên máy, qua hàng đợi GPU); "
                              "bỏ chọn = chỉ đo tín hiệu, nhanh hơn")
        self.ck_wh = QCheckBox("Whisper")
        self.ck_wh.setChecked(True)
        self.ck_wh.setToolTip("Chép lời trên máy để học cấu trúc (hook / nội dung / CTA) và nhịp phụ đề")
        r1.addWidget(self.ck_vl)
        r1.addWidget(self.ck_wh)
        r1.addWidget(QLabel("Loại"))
        self.vtype = QComboBox()
        self.vtype.addItems(SP.VIDEO_TYPES)
        self.vtype.setCurrentText("khác")
        r1.addWidget(self.vtype)
        r1.addStretch(1)
        v.addLayout(r1)
        r2 = QHBoxLayout()
        for b in (_btn("Học từ video…", self.learn_files, "Chọn 1 hoặc nhiều MP4/MOV (hoặc kéo thả vào danh sách)"),
                  _btn("Học từ link…", self.learn_url, "Kiểm tra link trước, không đăng nhập / không vượt DRM"),
                  _btn("Học từ dự án cũ…", self.learn_project, "Đọc timeline dự án KLACUT (chỉ đọc, không sửa)"),
                  _btn("Dữ liệu cũ…", self.legacy, "Tạo phong cách từ video tham chiếu / bảng prompt đã có")):
            r2.addWidget(b)
        r2.addStretch(1)
        self.bar = QProgressBar()
        self.bar.setMaximumWidth(220)
        self.bar.setVisible(False)
        self.b_cancel = _btn("Hủy", self.cancel, "Hủy việc đang chạy và các việc đang chờ", 80)
        self.b_cancel.setEnabled(False)
        r2.addWidget(self.bar)
        r2.addWidget(self.b_cancel)
        v.addLayout(r2)

        sp = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 4, 0)
        fr = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm phong cách (không dấu được)…")
        self.search.textChanged.connect(lambda *_: self.reload())
        self.f_group = QComboBox()
        self.f_group.setMinimumWidth(110)
        self.f_group.activated.connect(lambda *_: self.reload())
        fr.addWidget(self.search, 1)
        fr.addWidget(self.f_group)
        lv.addLayout(fr)
        self.lst = _Dropper()
        self.lst.dropped.connect(self._dropped)
        self.lst.currentItemChanged.connect(lambda *_: self._select())
        lv.addWidget(self.lst, 1)
        g = QGridLayout()
        acts = [("Nhân bản", self.dup), ("Đổi tên", self.rename), ("Nhóm…", self.set_group), ("Xóa…", self.delete),
                ("Xuất…", self.export), ("Nhập…", self.import_), ("Mới (trống)", self.new_blank),
                ("Kết hợp…", self.combine)]
        for i, (t, fn) in enumerate(acts):
            g.addWidget(_btn(t, fn, w=100), i // 2, i % 2)
        lv.addLayout(g)
        sp.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(4, 0, 0, 0)
        top = QHBoxLayout()
        self.thumb = QLabel("")
        self.thumb.setFixedSize(150, 150)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.thumb)
        self.head = QLabel("Chọn 1 phong cách bên trái.")
        self.head.setWordWrap(True)
        self.head.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.head.setAlignment(Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.head, 1)
        rv.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Nhóm / bằng chứng", "Tin cậy"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(1, 70)
        rv.addWidget(self.tree, 3)
        rv.addWidget(QLabel("Thông số thực thi (sửa trực tiếp, giá trị dạng JSON: 1.2 / \"x_fade\" / true / {…})"))
        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels(["Nhóm", "Thông số", "Giá trị"])
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tbl.setColumnWidth(0, 120)
        self.tbl.setColumnWidth(1, 150)
        rv.addWidget(self.tbl, 2)
        br = QHBoxLayout()
        self.lbl_ro = QLabel("")
        self.lbl_ro.setStyleSheet("color:#F2B155")
        br.addWidget(self.lbl_ro, 1)
        for b in (_btn("Lưu thông số", self.save_params),
                  _btn("Thử áp dụng", self.try_apply, "Áp phong cách này vào AI AUTOEDIT SMART KLACUT của dự án đang mở "
                       "(hoàn tác được), rồi dựng nháp ở bước Bản nháp"),
                  _btn("So sánh 2 bản dựng…", self.compare, "Đo thật 2 dự án đã dựng: độ dài cảnh, chuyển cảnh, màu, phụ đề")):
            br.addWidget(b)
        rv.addLayout(br)
        sp.addWidget(right)
        sp.setSizes([330, 820])
        v.addWidget(sp, 1)
        self.status = QLabel("Thư viện: ~/.klacut/styles · Mặc định AI LOCAL — không gửi video lên cloud.")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        v.addWidget(self.status)

    # ------------------------------------------------------------------ danh sách
    def reload(self, select: str | None = None):
        keep = select or (self.cur or {}).get("id")
        gsel = self.f_group.currentData()
        allp = SP.list_presets()
        groups = sorted({x.get("group") for x in allp if x.get("group")})
        self.f_group.blockSignals(True)
        self.f_group.clear()
        self.f_group.addItem("Mọi nhóm", None)
        for g in groups:
            self.f_group.addItem(g, g)
        self.f_group.setCurrentIndex(max(self.f_group.findData(gsel), 0))
        self.f_group.blockSignals(False)
        rows = SP.list_presets(self.search.text().strip(), self.f_group.currentData())
        self.lst.blockSignals(True)
        self.lst.clear()
        pick = None
        for x in rows:
            tag = "  [cũ, chỉ đọc]" if x.get("read_only") else ""
            if x.get("error"):
                it = QListWidgetItem(f"⚠ {x['name']} — lỗi đọc")
                it.setToolTip(x["error"])
            else:
                it = QListWidgetItem(f"{x['name']}{tag}\n{x.get('video_type') or ''} · {x.get('engine') or ''}"
                                     + (f" · {x['group']}" if x.get("group") else ""))
                th = x.get("thumbnail")
                if th and Path(th).is_file():
                    it.setIcon(QIcon(QPixmap(th).scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio,
                                                        Qt.TransformationMode.SmoothTransformation)))
            it.setData(Qt.ItemDataRole.UserRole, x)
            self.lst.addItem(it)
            if x["id"] == keep:
                pick = it
        self.lst.blockSignals(False)
        if pick is not None:
            self.lst.setCurrentItem(pick)
        self._select()

    def _row(self) -> dict | None:
        it = self.lst.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _select(self):
        x = self._row()
        self.tree.clear()
        self.tbl.setRowCount(0)
        self.cur = None
        if not x or x.get("error"):
            self.head.setText(x["error"] if x else "Chọn 1 phong cách bên trái.")
            self.thumb.clear()
            return
        try:
            p = SP.get(x["file"] if x.get("read_only") else x["id"])
        except Exception as e:
            self.head.setText(f"Không đọc được: {e}")
            return
        self.cur = p
        th = p.get("thumbnail")
        if th and Path(th).is_file():
            self.thumb.setPixmap(QPixmap(th).scaled(150, 150, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        else:
            self.thumb.setText("(không có ảnh)")
        src = "; ".join(f"{s.get('kind')}: {Path(str(s.get('path') or s.get('name') or '')).name}"
                        for s in p.get("sources") or [])[:300]
        tm = p.get("timing") or {}
        self.head.setText(f"<b>{p['name']}</b><br>Loại: {p['video_type']} · Máy: {p.get('engine')} · "
                          f"Schema v{p['schema']} · Tạo {str(p.get('created'))[:16]}<br>Nguồn: {src or '—'}"
                          + (f"<br>Thời gian phân tích: {tm.get('total_s')} s" if tm.get("total_s") else "")
                          + (f"<br>Chưa hỗ trợ: {', '.join(p.get('unsupported') or [])}" if p.get("unsupported") else ""))
        for g in SP.GROUPS:
            d = p[g]
            top = QTreeWidgetItem([SP.GROUP_LABEL[g] + (f"  (từ {d['from']['name']})" if d.get("from") else ""),
                                   f"{float(d.get('confidence') or 0):.2f}"])
            for ev in d.get("evidence") or []:
                QTreeWidgetItem(top, [str(ev), ""])
            if not d.get("exec"):
                QTreeWidgetItem(top, ["(không có thông số thực thi — nhóm này không áp)", ""])
            self.tree.addTopLevelItem(top)
            for k, val in (d.get("exec") or {}).items():
                r = self.tbl.rowCount()
                self.tbl.insertRow(r)
                for c, txt in enumerate((g, k, json.dumps(val, ensure_ascii=False))):
                    it = QTableWidgetItem(txt)
                    if c < 2:
                        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.tbl.setItem(r, c, it)
        self.tree.expandToDepth(0)
        self.lbl_ro.setText("Bảng prompt cũ — chỉ đọc; Nhân bản để sửa." if p.get("read_only") else "")

    # ------------------------------------------------------------------ học phong cách (hàng đợi)
    def _dropped(self, paths):
        files = [p for p in paths if Path(p).suffix.lower() in VIDEO_EXT and Path(p).is_file()]
        dirs = [p for p in paths if (Path(p) / "project.json").is_file()]
        if not files and not dirs:
            self.status.setText("Chỉ nhận file video MP4/MOV… hoặc thư mục dự án KLACUT.")
            return
        self._enqueue(files + dirs)

    def learn_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn video mẫu để học phong cách", "",
                                             "Video (*.mp4 *.mov *.m4v *.mkv *.webm *.avi)")
        if fs:
            self._enqueue(fs)

    def learn_url(self):
        u, ok = QInputDialog.getText(self, "Học từ link", "Link video (TikTok / YouTube / Facebook…):")
        u = (u or "").strip()
        if not ok or not u:
            return
        from .. import reference as R
        self.status.setText("Đang kiểm tra link…")

        def work():
            return R.check_url(u)

        def done(chk):
            if not chk.get("ok"):
                QMessageBox.warning(self, "Link không dùng được", chk.get("error", "") +
                                    "\n\nBạn có thể tải video về máy rồi bấm 'Học từ video…' để thay thế.")
                self.status.setText("Link không dùng được.")
                return
            if chk.get("drm"):
                QMessageBox.warning(self, "Link có DRM", "Video có bảo vệ bản quyền (DRM) — KLACUT không vượt DRM. "
                                    "Hãy dùng file MP4/MOV bạn có quyền sử dụng.")
                return
            msg = (f"Tiêu đề: {chk.get('title')}\nKênh: {chk.get('uploader')}\nThời lượng: {chk.get('duration')} s\n"
                   f"Nguồn: {chk.get('extractor')}\n\nTải bản xem để phân tích?")
            if QMessageBox.question(self, "Thông tin link", msg) == QMessageBox.StandardButton.Yes:
                self._enqueue([u])
        self._oneoff(work, done)

    def learn_project(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục dự án KLACUT (có project.json)")
        if not d:
            return
        if not (Path(d) / "project.json").is_file():
            QMessageBox.information(self, "Học từ dự án", "Thư mục này không có project.json.")
            return
        self._enqueue([d])

    def _enqueue(self, sources: list):
        eng = self.engine.currentData()
        paid = False
        if eng == "gemini":
            paid = self._gemini_confirm(sources)
            if not paid:
                self.status.setText("Đã hủy: không gửi gì lên Gemini.")
                return
        for s in sources:
            self.jobs.put({"source": s, "engine": eng if not (Path(s) / "project.json").is_file() else "local",
                           "confirm_paid": paid, "video_type": self.vtype.currentText(),
                           "use_vl": self.ck_vl.isChecked(), "use_whisper": self.ck_wh.isChecked()})
        self.n_total += len(sources)
        self._kick()

    def _gemini_confirm(self, sources) -> bool:
        """Chỉ kiểm tra có key; việc DUYỆT CHI PHÍ do hộp thoại chung (Mốc 5) hỏi riêng cho TỪNG video ngay trước khi
        gửi (nhà cung cấp, model, dữ liệu, token ước tính). Hủy ở hộp thoại đó = không gửi video đó."""
        from ..util import api_key
        if not api_key("gemini"):
            QMessageBox.warning(self, "Gemini", "Chưa có API key Gemini (Công cụ › AI & Chi phí). Dùng AI LOCAL thay thế.")
            return False
        return True

    def _kick(self):
        if self.running or self.jobs.empty():
            return
        job = self.jobs.get()
        self.running = True
        self.cancel_ev.clear()
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.b_cancel.setEnabled(True)
        name = Path(job["source"]).name if not job["source"].startswith("http") else job["source"][:60]
        self.status.setText(f"[{self.n_done + 1}/{self.n_total}] Đang học: {name} ({job['engine']})")

        def work():
            from ..commands_stylelib import learn
            return learn(job["source"], job["engine"], None, job["video_type"], use_vl=job["use_vl"],
                         use_whisper=job["use_whisper"], confirm_paid=job["confirm_paid"],
                         progress=lambda s: self.br.say.emit(str(s)), cancel=self.cancel_ev.is_set)

        def run():
            try:
                self.br.done.emit(("learn", job, work()), None)
            except BaseException as e:              # báo lỗi lên giao diện (không nuốt lỗi)
                self.br.done.emit(("learn", job, None), e)
        threading.Thread(target=run, daemon=True).start()

    def _oneoff(self, work, done):
        def run():
            try:
                self.br.done.emit(("oneoff", done, work()), None)
            except BaseException as e:
                self.br.done.emit(("oneoff", done, None), e)
        threading.Thread(target=run, daemon=True).start()

    def _on_say(self, s):
        self.status.setText(s[:300])

    def _on_prog(self, i, n):
        self.bar.setRange(0, n)
        self.bar.setValue(i)

    def _on_done(self, res, err):
        kind, ctx, val = res
        if kind == "oneoff":
            if err:
                QMessageBox.warning(self, "Lỗi", str(err))
                self.status.setText("Lỗi: " + str(err)[:200])
            else:
                ctx(val)
            return
        self.running = False
        self.n_done += 1
        if err:
            self.errors.append(f"{Path(ctx['source']).name}: {err}")
            self.status.setText(f"Lỗi khi học {Path(ctx['source']).name}: {str(err)[:200]}")
        else:
            self.reload(select=val["id"])
            self.status.setText(f"Đã học xong: {val['name']} ({(val.get('timing') or {}).get('total_s', '?')} s)")
        if self.cancel_ev.is_set():
            while not self.jobs.empty():
                self.jobs.get()
        if self.jobs.empty():
            self.bar.setVisible(False)
            self.b_cancel.setEnabled(False)
            if self.errors:
                QMessageBox.warning(self, "Học phong cách", "Có nguồn chưa học được:\n" + "\n".join(self.errors)[:2000])
            self.errors, self.n_total, self.n_done = [], 0, 0
        else:
            self._kick()

    def cancel(self):
        self.cancel_ev.set()
        self.status.setText("Đang hủy… (đợi bước hiện tại dừng an toàn)")

    # ------------------------------------------------------------------ quản lý
    def _need(self, writable=True) -> dict | None:
        if not self.cur:
            QMessageBox.information(self, "Phong cách", "Chọn 1 phong cách trước.")
            return None
        if writable and self.cur.get("read_only"):
            QMessageBox.information(self, "Phong cách", "Bảng prompt cũ chỉ đọc. Bấm 'Nhân bản' để có bản sửa được.")
            return None
        return self.cur

    def _do(self, fn, msg, select_new=True):
        try:
            r = fn()
        except Exception as e:
            QMessageBox.warning(self, "Phong cách", str(e))
            return None
        self.reload(select=r.get("id") if (select_new and isinstance(r, dict)) else None)
        self.status.setText(msg)
        return r

    def dup(self):
        p = self._need(False)
        if p:
            src = p.get("legacy_file") or p["id"]
            self._do(lambda: SP.duplicate(src, p["name"] + " (bản sao)"), "Đã nhân bản.")

    def rename(self):
        p = self._need()
        if p:
            n, ok = QInputDialog.getText(self, "Đổi tên", "Tên mới:", text=p["name"])
            if ok and n.strip():
                self._do(lambda: SP.rename(p["id"], n.strip()), "Đã đổi tên.")

    def set_group(self):
        p = self._need()
        if p:
            n, ok = QInputDialog.getText(self, "Nhóm", "Tên nhóm (bỏ trống = không nhóm):", text=p.get("group") or "")
            if ok:
                self._do(lambda: SP.update(p["id"], {"group": n.strip()}), "Đã đổi nhóm.")

    def delete(self):
        p = self._need()
        if not p:
            return
        if QMessageBox.question(self, "Xóa phong cách", f"Xóa '{p['name']}'?\nPhong cách được chuyển vào thùng rác "
                                f"của thư viện (styles/_thung_rac), khôi phục được.") != QMessageBox.StandardButton.Yes:
            return
        try:
            SP.delete(p["id"], confirm=True)
        except Exception as e:
            QMessageBox.warning(self, "Xóa", str(e))
            return
        self.cur = None
        self.reload()
        self.status.setText("Đã chuyển vào thùng rác.")

    def export(self):
        p = self._need(False)
        if not p:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Xuất phong cách", f"{p['name']}.zstyle.json", "Phong cách (*.json)")
        if f:
            try:
                out = SP.export_preset(p.get("legacy_file") or p["id"], f)
            except Exception as e:
                QMessageBox.warning(self, "Xuất", str(e))
                return
            self.status.setText(f"Đã xuất: {out}")

    def import_(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Nhập phong cách", "", "Phong cách (*.json)")
        for f in fs:
            self._do(lambda f=f: SP.import_preset(f), f"Đã nhập {Path(f).name}")

    def new_blank(self):
        n, ok = QInputDialog.getText(self, "Phong cách mới", "Tên:")
        if ok and n.strip():
            self._do(lambda: SP.save(SP.new_preset(n.strip(), self.vtype.currentText())), "Đã tạo phong cách trống.")

    def legacy(self):
        dirs = []
        if getattr(self.main, "sess", None):
            dirs.append(str(self.main.sess.dir))
        items = SP.legacy_sources(dirs)
        if not items:
            QMessageBox.information(self, "Dữ liệu cũ", "Không thấy video tham chiếu / bảng prompt cũ.")
            return
        labels = [f"{x['title']}  ({x['kind']}, {x['id']})" for x in items]
        sel, ok = QInputDialog.getItem(self, "Dữ liệu cũ (giữ nguyên)", "Tạo phong cách MỚI từ:", labels, 0, False)
        if ok:
            self._do(lambda: SP.import_legacy(items[labels.index(sel)]), "Đã tạo phong cách từ dữ liệu cũ (nguồn giữ nguyên).")

    def save_params(self):
        p = self._need()
        if not p:
            return
        patch: dict = {}
        for r in range(self.tbl.rowCount()):
            g, k, txt = (self.tbl.item(r, c).text() for c in range(3))
            try:
                val = json.loads(txt)
            except ValueError:
                QMessageBox.warning(self, "Thông số", f"Giá trị '{txt}' ở {g}.{k} không phải JSON hợp lệ "
                                    "(chuỗi phải có ngoặc kép).")
                return
            patch.setdefault(g, {"exec": {}})["exec"][k] = val
        self._do(lambda: SP.update(p["id"], patch), "Đã lưu thông số (đã kiểm tra giới hạn an toàn).")

    def combine(self):
        items = [x for x in SP.list_presets() if not x.get("error")]
        if len(items) < 1:
            return
        sel = [it.data(Qt.ItemDataRole.UserRole)["id"] for it in self.lst.selectedItems()]
        dlg = CombineDialog(self, items, sel)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        n, ok = QInputDialog.getText(self, "Lưu bản kết hợp", "Tên phong cách kết hợp (preset mới):")
        if not ok:
            return
        r = SP.combine(dlg.selection(), dlg.priority(), n.strip() or None)
        self._do(lambda: SP.save(r["preset"]), "Đã lưu phong cách kết hợp (phong cách thành phần giữ nguyên).")

    def try_apply(self):
        p = self._need(False)
        if not p:
            return
        qe = getattr(self.main, "qe_panel", None)
        if qe is None or qe.project_dir is None:
            QMessageBox.information(self, "Thử áp dụng", "Mở dự án và vào AI AUTOEDIT SMART KLACUT (Dựng nhanh) trước.")
            return
        from ..commands_stylelib import apply_to_state
        try:
            r = apply_to_state(qe.state, preset=p.get("legacy_file") or p["id"])
        except Exception as e:
            QMessageBox.warning(self, "Thử áp dụng", str(e))
            return
        qe.refresh_all()
        qe._changed(None)
        self.status.setText(f"Đã áp '{r['name']}' vào Dựng nhanh. Sang bước Bản nháp để dựng thử; "
                            "Hoàn tác ở ô Phong cách của bước Cấu hình.")

    def compare(self):
        a = QFileDialog.getExistingDirectory(self, "Dự án A (vd. dựng không phong cách)")
        if not a:
            return
        b = QFileDialog.getExistingDirectory(self, "Dự án B (vd. dựng có phong cách)")
        if not b:
            return
        from ..commands_stylelib import metrics
        try:
            ma, mb = metrics(a), metrics(b)
        except Exception as e:
            QMessageBox.warning(self, "So sánh", str(e))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("So sánh 2 bản dựng (số đo thật từ timeline)")
        dlg.resize(640, 480)
        v = QVBoxLayout(dlg)
        t = QTableWidget(0, 3)
        t.setHorizontalHeaderLabels(["Chỉ số", f"A: {Path(a).name}", f"B: {Path(b).name}"])
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for k in ma:
            r = t.rowCount()
            t.insertRow(r)
            for c, val in enumerate((k, ma.get(k), mb.get(k))):
                t.setItem(r, c, QTableWidgetItem(json.dumps(val, ensure_ascii=False) if c else str(val)))
        v.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        dlg.exec()
