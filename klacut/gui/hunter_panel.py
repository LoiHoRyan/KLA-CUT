"""Tab "Tìm tư liệu AI" — AI MEDIA HUNTER (Phase A–C).

A. Sản phẩm (ảnh kéo thả / chọn nhiều, tên, mã, chủ đề)  ->  1. Nhận diện (Gemini) -> từ khóa sửa được
B. Nguồn (chỉ YouTube/Shorts hoạt động; nguồn khác ghi rõ 'chưa hỗ trợ')  C. Bộ lọc  ->  2. Tìm
D. Kết quả dạng lưới: xem trước (mở link gốc), kiểm tra quyền theo nguồn, đặt quyền, tải (chỉ khi đủ quyền), thêm vào dự án.
Việc chậm chạy ở luồng nền (không treo giao diện); giao diện chỉ được cập nhật trên luồng chính qua QTimer.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget)

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


class _DropList(QListWidget):
    def __init__(self, on_files):
        super().__init__()
        self.on_files = on_files
        self.setAcceptDrops(True)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(72, 72))
        self.setFixedHeight(110)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        self.on_files([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith(IMG_EXT)])


class RightsDialog(QDialog):
    def __init__(self, parent, it: dict):
        super().__init__(parent)
        from ..hunter.library import RIGHTS
        self.setWindowTitle("Quyền sử dụng tư liệu")
        f = QFormLayout(self)
        f.addRow(QLabel(f"<b>{it.get('title', '')[:80]}</b><br>{it.get('author', '')} · {it.get('url')}"))
        self.status = QComboBox()
        for k in ("chua_ro", "cua_toi", "da_xin_phep", "khong_dung"):
            self.status.addItem(RIGHTS[k], k)
        self.status.setCurrentIndex(max(0, self.status.findData((it.get("rights") or {}).get("status"))))
        self.note = QLineEdit((it.get("rights") or {}).get("note") or "")
        self.note.setPlaceholderText("Bắt buộc với 'đã được cho phép': ai cho phép, khi nào, dùng vào đâu")
        f.addRow("Trạng thái", self.status)
        f.addRow("Ghi chú", self.note)
        f.addRow(QLabel("Creative Commons chỉ gán theo giấy phép của nguồn (nút 'Kiểm tra quyền').\n"
                        "Cắt ghép video người khác KHÔNG tự tạo ra quyền sử dụng."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


class HunterPanel(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.code = None
        self._task = None                 # (tên, thread)
        self._result = None               # (tên, kết quả, lỗi) do luồng nền đặt
        self._progress = (0.0, "")
        self._cancel = threading.Event()
        self._images: list[str] = []
        self._items: list[dict] = []
        self._build()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(250)
        self._fill_products()

    # ------------------------------------------------------------------ giao diện
    def _build(self):
        from ..hunter.library import TOPICS
        from ..hunter.sources import SOURCES
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        outer.addWidget(sc)
        body = QWidget()
        sc.setWidget(body)
        v = QVBoxLayout(body)
        # A
        ga = QGroupBox("A · Sản phẩm")
        fa = QFormLayout(ga)
        self.products = QComboBox()
        self.products.activated.connect(lambda *_: self.open_product(self.products.currentData()))
        fa.addRow("Đã có", self.products)
        self.name = QLineEdit()
        self.code_ed = QLineEdit()
        self.code_ed.setPlaceholderText("vd. ZT036 (thư mục thư viện đặt theo mã)")
        self.topic = QComboBox()
        for k, lab in TOPICS.items():
            self.topic.addItem(lab, k)
        fa.addRow("Tên", self.name)
        fa.addRow("Mã", self.code_ed)
        fa.addRow("Chủ đề", self.topic)
        self.imgs = _DropList(self.add_images)
        fa.addRow("Ảnh (kéo thả)", self.imgs)
        ra = QHBoxLayout()
        ra.addWidget(_btn("Chọn ảnh…", self.pick_images))
        ra.addWidget(_btn("Lưu sản phẩm", self.save_product, primary=True))
        ra.addWidget(_btn("1. AI nhận diện", self.analyze, primary=True, tip="Gemini xem ảnh -> đặc điểm + từ khóa vi/en/zh"))
        fa.addRow(ra)
        self.analysis = QLabel("")
        self.analysis.setWordWrap(True)
        fa.addRow(self.analysis)
        self.queries = QPlainTextEdit()
        self.queries.setFixedHeight(80)
        self.queries.setPlaceholderText("Cụm tìm kiếm, mỗi dòng 1 cụm (AI điền sau bước nhận diện, sửa được)")
        fa.addRow("Từ khóa", self.queries)
        v.addWidget(ga)
        # B + C
        gb = QGroupBox("B · Nguồn  ·  C · Bộ lọc")
        vb = QVBoxLayout(gb)
        rb = QHBoxLayout()
        self.src_boxes = {}
        for k, s in SOURCES.items():
            cb = QCheckBox(s["label"] + ("" if s["supported"] else " (chưa hỗ trợ)"))
            if s.get("browser"):
                cb.setText(s["label"] + " (trình duyệt)")
            cb.setChecked(s["supported"])
            cb.setEnabled(s["supported"])
            cb.setToolTip(s["note"])
            self.src_boxes[k] = cb
            rb.addWidget(cb)
        rb.addStretch(1)
        vb.addLayout(rb)
        # Phase C: TikTok không tìm theo từ khóa -> theo @kênh / dán link (ghi rõ trên giao diện)
        rt = QHBoxLayout()
        rt.addWidget(QLabel("Kênh TikTok:"))
        self.tt_channels = QLineEdit()
        self.tt_channels.setPlaceholderText("@comfort.vietnam, @kenh2 … (TikTok chưa tìm theo từ khóa được — lấy video theo kênh)")
        rt.addWidget(self.tt_channels, 1)
        self.tt_n = QComboBox()
        for n in (10, 20, 40):
            self.tt_n.addItem(f"{n} video/kênh", n)
        self.tt_n.setCurrentIndex(1)
        rt.addWidget(self.tt_n)
        rt.addWidget(_btn("Lấy video từ kênh", self.fetch_channels))
        vb.addLayout(rt)
        rl = QHBoxLayout()
        self.links = QPlainTextEdit()
        self.links.setFixedHeight(52)
        self.links.setPlaceholderText("Dán link video YouTube / TikTok, mỗi dòng 1 link (link Douyin, Facebook… sẽ báo 'chưa hỗ trợ')")
        rl.addWidget(self.links, 1)
        rl.addWidget(_btn("Thêm link", self.add_links))
        vb.addLayout(rl)
        rc = QHBoxLayout()
        self.f_video = QCheckBox("Chỉ video")
        self.f_video.setChecked(True)
        self.f_video.setEnabled(False)
        self.f_video.setToolTip("Nguồn hiện có (YouTube, TikTok) chỉ có video")
        self.f_vertical = QCheckBox("Ưu tiên dọc 9:16")
        self.f_vertical.setChecked(True)
        self.f_hd = QCheckBox("Chỉ HD (≥720p, sau khi kiểm tra)")
        self.f_rights = QCheckBox("Chỉ hiện nội dung đủ quyền")
        self.f_cc = QCheckBox("Chỉ tìm video Creative Commons")
        self.f_cc.setToolTip("Dùng bộ lọc Creative Commons của YouTube khi tìm — nhiều khả năng tải được hơn "
                             "(vẫn kiểm từng video bằng 'Kiểm tra quyền')")
        rc.addWidget(self.f_cc)
        self.f_correct = QCheckBox("Chỉ hiện đúng sản phẩm")
        self.f_correct.setToolTip("Phase B: chỉ các kết quả AI so khớp xếp 'Đúng sản phẩm' (cả mục chưa rõ quyền — "
                                  "để tham khảo, không tự tải)")
        for w in (self.f_video, self.f_vertical, self.f_hd, self.f_rights, self.f_correct):
            w.toggled.connect(lambda *_: self.refresh())
            rc.addWidget(w)
        self.f_platform = QComboBox()
        self.f_platform.addItem("Mọi nền tảng", "")
        for k, sv in SOURCES.items():
            if sv["supported"]:
                self.f_platform.addItem(sv["label"].split(" (")[0], k)
        self.f_platform.currentIndexChanged.connect(lambda *_: self.refresh())
        rc.addWidget(self.f_platform)
        self.f_kind = QComboBox()
        self.f_kind.addItem("Video + hình ảnh", "")
        self.f_kind.addItem("Chỉ video", "video")
        self.f_kind.addItem("Chỉ hình ảnh", "image")
        self.f_kind.setToolTip("Instagram có cả bài ảnh và reel; YouTube / TikTok chỉ có video")
        rc.addWidget(self.f_kind)
        rc.addStretch(1)
        vb.addLayout(rc)
        rs = QHBoxLayout()
        rs.addWidget(QLabel("Mỗi cụm:"))
        self.per_q = QComboBox()
        for n in (5, 10, 20):
            self.per_q.addItem(f"{n} kết quả", n)
        self.per_q.setCurrentIndex(1)
        rs.addWidget(self.per_q)
        rs.addWidget(_btn("2. Tìm tư liệu", self.search, primary=True))
        self.btn_auto = _btn("AI TÌM TẤT CẢ NGUỒN", self.auto_all, primary=True,
                             tip="Từ ảnh sản phẩm: nhận diện -> YouTube -> TikTok (mở cửa sổ Edge, trang tìm kiếm công khai, "
                                 "không đăng nhập, gặp CAPTCHA thì dừng) -> so khớp -> xem thêm khung hình video dễ nhầm")
        rs.addWidget(self.btn_auto)
        rs.addWidget(_btn("Đăng nhập nguồn…", self.login_sources,
                          tip="Mở cửa sổ Edge RIÊNG của KLACUT để bạn TỰ đăng nhập Facebook, Instagram, Pinterest, Shopee, 1688, "
                              "TikTok. KLACUT không đọc / không lưu mật khẩu. Đăng nhập xong đóng cửa sổ đó."))
        rs.addStretch(1)
        vb.addLayout(rs)
        v.addWidget(gb)
        # D
        gd = QGroupBox("D · Kết quả (đã loại trùng)")
        vd = QVBoxLayout(gd)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setIconSize(QSize(176, 132))
        self.grid.setGridSize(QSize(200, 236))
        self.grid.setWordWrap(True)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setMinimumHeight(360)
        self.grid.itemDoubleClicked.connect(lambda *_: self.preview())
        vd.addWidget(self.grid)
        rd = QHBoxLayout()
        rd.addWidget(_btn("3. AI so khớp", self.match_all, primary=True,
                          tip="CLIP trên máy so ảnh mẫu với ảnh xem trước + khung hình video, kết hợp thương hiệu/chữ/màu"))
        rd.addWidget(_btn("Tìm lại kết quả tương tự", self.similar,
                          tip="Dùng tiêu đề các kết quả đang chọn (mặc định: các mục 'Đúng sản phẩm') để tìm thêm rồi so khớp"))
        rd.addWidget(_btn("Xem thêm khung hình", self.deep_selected,
                          tip="Video dễ nhầm / sản phẩm xuất hiện ngắn: xem khung hình rải đều cả video (YouTube, không tải video)"))
        rd.addWidget(_btn("Xem trước (link gốc)", self.preview))
        rd.addWidget(_btn("Kiểm tra quyền", self.check, tip="Mở từng video (không tải): giấy phép theo nguồn, độ phân giải, dọc/ngang"))
        rd.addWidget(_btn("Đặt quyền…", self.set_rights))
        rd.addWidget(_btn("Tải về", self.download, primary=True, tip="Chỉ tải mục đủ quyền"))
        rd.addWidget(_btn("Thử lại mục lỗi", self.retry_failed, tip="Tải lại các mục lỗi ở lần tải trước (tiếp tục từ phần đã tải)"))
        rd.addWidget(_btn("Thêm vào dự án", self.add_to_project, primary=True))
        rd.addWidget(_btn("Mở thư mục", self.open_folder))
        vd.addLayout(rd)
        v.addWidget(gd)
        rp = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFormat("—")
        rp.addWidget(self.bar, 1)
        rp.addWidget(_btn("Hủy", self.cancel))
        v.addLayout(rp)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)

    # ------------------------------------------------------------------ chạy nền
    def _run(self, name: str, fn):
        if self._task and self._task[1].is_alive():
            QMessageBox.information(self, "Đang bận", f"Đang chạy: {self._task[0]} — chờ xong hoặc bấm Hủy")
            return
        self._cancel.clear()
        self._progress = (0.0, name)

        def work():
            try:
                self._result = (name, fn(), None)
            except Exception as e:
                self._result = (name, None, e)
        t = threading.Thread(target=work, daemon=True)
        self._task = (name, t)
        t.start()

    def _poll(self):
        frac, msg = self._progress
        busy = bool(self._task and self._task[1].is_alive())
        self.bar.setValue(int(frac * 1000) if busy else (1000 if self._task else 0))
        self.bar.setFormat(f"{msg} · %p%" if busy else (msg or "—"))
        if self._result:
            name, res, err = self._result
            self._result = None
            self._progress = (1.0, f"{name}: {'lỗi' if err else 'xong'}")
            if err:
                self.status.setText(f"✖ {name}: {err}")
                QMessageBox.warning(self, name, str(err)[:1500])
            else:
                getattr(self, "_done_" + name.split(" ")[0], lambda r: None)(res)
            self.refresh()

    def cancel(self):
        self._cancel.set()
        self.status.setText("Đã yêu cầu hủy (dừng sau bước hiện tại)")

    def _cmd(self, name, args):
        """Lệnh hunter_* chạy được cả khi chưa mở dự án (thư viện nằm ngoài dự án)."""
        sess = getattr(self.main, "sess", None)
        if sess is not None:
            return sess.execute(name, args, actor="user")
        from ..commands import REGISTRY
        cmd = REGISTRY[name]
        return cmd.func(None, **cmd.clean(args))

    # ------------------------------------------------------------------ A
    def _fill_products(self):
        from ..hunter.library import Product
        self.products.blockSignals(True)
        self.products.clear()
        self.products.addItem("(sản phẩm mới)", None)
        for pr in Product.list_all():
            self.products.addItem(f"{pr['code']} · {pr.get('name') or ''} · {pr['items']} kết quả, {pr['downloaded']} đã tải",
                                  pr["code"])
        if self.code:
            self.products.setCurrentIndex(max(0, self.products.findData(self.code)))
        self.products.blockSignals(False)

    def pick_images(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh sản phẩm", "", "Ảnh (*.png *.jpg *.jpeg *.webp *.bmp)")
        self.add_images(fs)

    def add_images(self, files):
        for f in files:
            if f and f not in self._images:
                self._images.append(f)
                it = QListWidgetItem(QIcon(QPixmap(f).scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio)), Path(f).name)
                self.imgs.addItem(it)

    def save_product(self) -> bool:
        code, name = self.code_ed.text().strip(), self.name.text().strip()
        if not (code or name):
            QMessageBox.information(self, "Sản phẩm", "Nhập mã hoặc tên sản phẩm")
            return False
        try:
            r = self._cmd("hunter_product", {"action": "new", "code": code, "name": name,
                                             "topic": self.topic.currentData(), "images": self._images})
        except Exception as e:
            QMessageBox.warning(self, "Sản phẩm", str(e))
            return False
        self.code = r["code"]
        self._fill_products()
        self.open_product(self.code)
        return True

    def open_product(self, code):
        if not code:
            self.code = None
            self._images = []
            self.imgs.clear()
            self.name.clear()
            self.code_ed.clear()
            self.analysis.clear()
            self.queries.clear()
            self.refresh()
            return
        r = self._cmd("hunter_product", {"action": "show", "code": code})
        self.code = r["code"]
        self.name.setText(r.get("name") or "")
        self.code_ed.setText(r["code"])
        self.topic.setCurrentIndex(max(0, self.topic.findData(r.get("topic"))))
        self._images = []
        self.imgs.clear()
        self.add_images(r["references"])
        self._images = []                           # ảnh đã ở thư viện; danh sách này chỉ cho ảnh mới thêm
        self._show_analysis(r.get("analysis"))
        self.refresh()

    def _show_analysis(self, a):
        if not a:
            self.analysis.setText("")
            return
        self.analysis.setText(f"<b>{a.get('loai', '')}</b> · màu {', '.join(a.get('mau_sac') or [])} · {a.get('kieu_dang', '')}"
                              f" · logo: {a.get('logo') or '—'} · chữ: {a.get('chu_tren_sp') or '—'}<br>"
                              f"Đặc điểm: {'; '.join(a.get('dac_diem') or [])} · độ chắc {a.get('do_chac')}"
                              + (" · (dùng lại kết quả trước)" if a.get("cached") else ""))

    # ------------------------------------------------------------------ bước 1–2
    def analyze(self):
        if not self.code and not self.save_product():
            return
        if self._images:
            self.save_product()
        code = self.code
        self._run("analyze AI nhận diện", lambda: self._cmd("hunter_analyze", {"code": code}))

    def _done_analyze(self, r):
        self._show_analysis(r["analysis"])
        self.queries.setPlainText("\n".join(r["queries"]))
        self.status.setText(f"Đã nhận diện: {r['analysis'].get('loai')} — sửa từ khóa nếu cần rồi bấm '2. Tìm tư liệu'")

    def search(self):
        if not self.code:
            QMessageBox.information(self, "Tìm", "Lưu sản phẩm và nhận diện trước")
            return
        qs = [q.strip() for q in self.queries.toPlainText().splitlines() if q.strip()]
        from ..hunter.sources import SOURCES
        srcs = [k for k, cb in self.src_boxes.items() if cb.isChecked() and SOURCES[k].get("keyword")]
        code, n, cc = self.code, self.per_q.currentData(), self.f_cc.isChecked()
        chans = self._channels() if self.src_boxes.get("tiktok") and self.src_boxes["tiktok"].isChecked() else []
        tn = self.tt_n.currentData()

        def work():
            r = self._cmd("hunter_search", {"code": code, "sources": srcs or ["youtube"], "queries": qs, "per_query": n,
                                            "cc_only": cc}) if srcs else {"queries": qs, "log": [], "errors": [], "total": 0}
            if chans:
                from ..commands_hunter import hunter_channel
                c = hunter_channel(None, code, chans, "tiktok", tn, on_progress=self._prog, cancel=self._cancel)
                r["log"] = r["log"] + [{"new": x["new"]} for x in c["log"]]
                r["errors"] = r["errors"] + [{"error": f"{x.get('channel') or x.get('key')}: {x['error']}"} for x in c["errors"]]
                r["total"] = c["total"]
            return r
        self._run("search Tìm tư liệu", work)

    def auto_all(self):
        if not self.code and not self.save_product():
            return
        if self._images:
            self.save_product()
        from ..hunter import clip as C
        if not C.installed():
            if QMessageBox.question(self, "Model CLIP", "Cần model CLIP ViT-B/16 (~345 MB, MIT) để so khớp. Tải về "
                                    "~/.klacut/models/clip rồi tìm?") != QMessageBox.StandardButton.Yes:
                return
        from ..hunter.sources import SOURCES
        srcs = [k for k, cb in self.src_boxes.items() if cb.isChecked() and SOURCES[k].get("supported")] or ["youtube", "tiktok"]
        code, n = self.code, self.per_q.currentData()

        def work():
            from ..commands_hunter import hunter_auto
            C.ensure_model(on_progress=self._prog, cancel=self._cancel)
            return hunter_auto(None, code, srcs, n, 4, True, on_progress=self._prog, cancel=self._cancel)
        self._run("auto AI tìm tất cả nguồn", work)

    def _done_auto(self, r):
        lab = {"ok": "✔", "captcha": "⛔ CAPTCHA / xác minh (dừng)", "can_dang_nhap": "🔒 cần đăng nhập",
               "khong_doc_duoc": "✖ không đọc được trang", "chua_ho_tro": "— chưa hỗ trợ",
               "loi": "✖ lỗi", "loi_trang": "✖ trang lỗi", "khong_co_ket_qua": "0 kết quả", "thieu_playwright": "✖ thiếu Playwright"}
        parts = []
        for s, v in r["report"].items():
            if v["status"] == "chua_ho_tro":
                continue
            parts.append(f"{s}: {lab.get(v['status'], v['status'])}" + (f" {v.get('new', 0)} mới / {v.get('found', 0)}"
                                                                         if v["status"] == "ok" else ""))
        c = r["counts"]
        dp = (r.get("deep") or {}).get("stats") or {}
        self.status.setText(" · ".join(parts) + f" — {c['dung']} đúng sản phẩm, {c['tuong_tu']} tương tự, {c['khong']} không "
                            f"liên quan" + (f"; xem thêm khung hình {dp.get('items', 0)} video ({dp.get('upgraded', 0)} lên "
                                            "'đúng')" if dp else "") + ". Nguồn chưa hỗ trợ: rê chuột lên ô nguồn để xem lý do.")
        self._fill_products()

    def deep_selected(self):
        if not self.code:
            return
        keys, code = self._sel(), self.code
        from ..commands_hunter import hunter_deep
        self._run("deep Xem thêm khung hình", lambda: hunter_deep(None, code, keys or None, on_progress=self._prog,
                                                                     cancel=self._cancel))

    def _done_deep(self, r):
        st = r["stats"]
        self.status.setText(f"Xem thêm khung hình: {st['items']} video, {st['frames']} khung, {st['upgraded']} lên 'đúng sản "
                            f"phẩm'" + (f", {st['no_storyboard']} video không có khung xem trước (chỉ YouTube có)"
                                        if st["no_storyboard"] else ""))

    def login_sources(self):
        from ..hunter import browser as BR
        ok, why = BR.available()
        if not ok:
            QMessageBox.warning(self, "Đăng nhập nguồn", why)
            return
        QMessageBox.information(self, "Đăng nhập nguồn", "Cửa sổ Edge riêng của KLACUT sẽ mở các trang Facebook, Instagram, "
                                "Pinterest, Shopee, 1688, TikTok.\n\nBạn TỰ đăng nhập trang cần dùng (KLACUT không đọc mật khẩu), "
                                "xong thì ĐÓNG cửa sổ Edge đó.\n\nLưu ý: tìm kiếm tự động bằng tài khoản thật có thể bị nền tảng "
                                "hạn chế — KLACUT tìm ít lượt và dừng khi gặp xác minh.")
        self._run("login Đăng nhập nguồn", lambda: BR.open_login_window(
            on_open=lambda: setattr(self, "_progress", (0.5, "Đang chờ bạn đăng nhập rồi đóng cửa sổ Edge…"))))

    def _done_login(self, r):
        self.status.setText("Đã đóng cửa sổ đăng nhập — phiên đăng nhập được giữ trong hồ sơ riêng của KLACUT.")

    def _prog(self, f, m):
        self._progress = (f, m)

    def _channels(self) -> list[str]:
        import re as _re
        return [c for c in _re.split(r"[\s,;]+", self.tt_channels.text()) if c.strip()]

    def fetch_channels(self):
        if not self.code:
            QMessageBox.information(self, "Kênh", "Lưu sản phẩm trước")
            return
        chans, code, n = self._channels(), self.code, self.tt_n.currentData()
        if not chans:
            QMessageBox.information(self, "Kênh", "Nhập @kênh TikTok (cách nhau bằng dấu phẩy)")
            return
        from ..commands_hunter import hunter_channel
        self._run("channel Lấy video từ kênh", lambda: hunter_channel(None, code, chans, "tiktok", n,
                                                                       on_progress=self._prog, cancel=self._cancel))

    def _done_channel(self, r):
        new = sum(x["new"] for x in r["log"])
        err = f" · {len(r['errors'])} lỗi: {r['errors'][0]['error'][:140]}" if r["errors"] else ""
        self.status.setText(f"Kênh: {new} video mới, đã mở {len(r['checked'])} video · tổng {r['total']}{err}. Quyền: 'chưa rõ'.")
        self._after_new()

    def add_links(self):
        if not self.code:
            QMessageBox.information(self, "Link", "Lưu sản phẩm trước")
            return
        urls = [u.strip() for u in self.links.toPlainText().splitlines() if u.strip()]
        if not urls:
            return
        code = self.code
        from ..commands_hunter import hunter_links
        self._run("links Thêm link", lambda: hunter_links(None, code, urls, on_progress=self._prog, cancel=self._cancel))

    def _done_links(self, r):
        msg = f"Đã thêm {sum(1 for a in r['added'] if a['new'])} link mới ({len(r['added'])} link hợp lệ)"
        if r["unsupported"]:
            msg += f" · {len(r['unsupported'])} link chưa hỗ trợ ({r['unsupported'][0].get('platform') or 'không nhận ra'})"
        if r["errors"]:
            msg += f" · {len(r['errors'])} lỗi: {r['errors'][0]['error'][:140]}"
        self.status.setText(msg)
        self.links.clear()
        self._after_new()

    def _after_new(self):
        from ..hunter import clip as C
        if C.installed():
            QTimer.singleShot(0, lambda: self.match_all(auto=True))
        else:
            QTimer.singleShot(0, self._fetch_thumbs)

    def _done_search(self, r):
        err = f" · {len(r['errors'])} cụm lỗi: {r['errors'][0]['error'][:120]}" if r["errors"] else ""
        self.status.setText(f"Tìm {len(r['queries'])} cụm: {sum(x['new'] for x in r['log'])} kết quả mới, tổng {r['total']}"
                            f" (đã loại trùng){err}. Tất cả đang 'chưa rõ quyền'.")
        from ..hunter import clip as C
        if not C.installed():
            self.status.setText(self.status.text() + " Bấm '3. AI so khớp' để phân loại đúng / tương tự / không liên quan.")
        self._after_new()                                  # có model rồi -> tự so khớp ngay sau khi tìm

    def _fetch_thumbs(self):
        from ..hunter import download as DL
        from ..hunter.library import Product
        if self._task and self._task[1].is_alive():
            return
        p = Product.open(self.code)
        keys = [k for k, it in p.load()["items"].items() if it.get("thumbnail") and not it.get("thumb_file")]

        def work():
            n = 0
            for i, k in enumerate(keys):
                if self._cancel.is_set():
                    break
                self._progress = (i / max(1, len(keys)), "Tải ảnh xem trước")
                try:
                    DL.fetch_thumbnail(p, k)
                    n += 1
                except Exception:
                    p.set_item(k, thumb_file="")            # ảnh xem trước lỗi -> hiện chữ, không thử lại liên tục
            return n
        if keys:
            self._run("thumbs Ảnh xem trước", work)

    # ------------------------------------------------------------------ D
    def refresh(self):
        self.grid.clear()
        self._items = []
        if not self.code:
            return
        from ..hunter.library import RIGHTS, Product
        try:
            p = Product.open(self.code)
            r = self._cmd("hunter_product", {"action": "show", "code": self.code,
                                             "filter": {"rights_ok": self.f_rights.isChecked(), "hd": self.f_hd.isChecked(),
                                                        "vertical": self.f_vertical.isChecked(),
                                                        "only_correct": self.f_correct.isChecked(),
                                                        "platforms": [self.f_platform.currentData()] if self.f_platform.currentData() else [],
                                                        "kind": self.f_kind.currentData()}})
        except Exception as e:
            self.status.setText(str(e))
            return
        self._items = r["items"]
        for it in self._items:
            st = (it.get("rights") or {}).get("status", "chua_ro")
            res = f"{it.get('width')}×{it.get('height')}" if it.get("height") else "?"
            mark = {"cc_by": "✔ CC", "cua_toi": "✔ của tôi", "da_xin_phep": "✔ được phép", "chua_ro": "? chưa rõ quyền",
                    "khong_dung": "✖ không dùng"}.get(st, st)
            mt = it.get("match") or {}
            cls = {"dung": "✔ ĐÚNG SẢN PHẨM", "tuong_tu": "≈ tương tự", "khong": "✖ không liên quan"}.get(mt.get("cls"), "chưa so khớp")
            plat = {"youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram",
                    "facebook": "Facebook"}.get(it["platform"], it["platform"])
            if (it.get("kind") or "video") == "image":
                plat += " · ảnh"
            txt = (f"[{plat}] {cls}" + (f" · giống hình {mt['clip']:.0%}" if mt.get("clip") is not None else "")
                   + f"\n{it.get('title', '')[:58]}\n{it['platform']} · {it.get('author', '')[:22]}\n{mark} · {res}"
                   + (" · dọc" if it.get("vertical") or it.get("shorts") else "")
                   + ("\n⬇ đã tải" if it.get("file") else ""))
            w = QListWidgetItem(txt)
            tf = p.dir / "thumbnails" / it["thumb_file"] if it.get("thumb_file") else None
            if tf and tf.exists():
                w.setIcon(QIcon(QPixmap(str(tf))))
            w.setToolTip(f"{it.get('title')}\n{it['url']}\nTác giả: {it.get('author')}\nQuyền: {RIGHTS.get(st, st)}"
                         + (f"\nGhi chú quyền: {it['rights'].get('note')}" if (it.get('rights') or {}).get('note') else "")
                         + (f"\nGiấy phép nguồn: {it.get('license')}" if it.get("license") else "")
                         + (f"\nSo khớp: {'; '.join(mt.get('why') or [])} · màu {mt.get('color')}"
                            "\n(% = độ giống hình ảnh CLIP, KHÔNG phải xác suất đúng sản phẩm)" if mt else ""))
            w.setData(Qt.ItemDataRole.UserRole, it["key"])
            self.grid.addItem(w)

    def match_all(self, auto: bool = False):
        from ..hunter import clip as C
        from ..hunter import match as M
        from ..hunter.library import Product
        if not self.code:
            return
        if not C.installed() and not auto:
            if QMessageBox.question(self, "Model CLIP", "Lần đầu cần tải model CLIP ViT-B/16 (~345 MB, MIT) từ Hugging Face "
                                    "về ~/.klacut/models/clip. Tải và so khớp?") != QMessageBox.StandardButton.Yes:
                return
        p, keys = Product.open(self.code), self._sel() or None
        cancel = self._cancel

        def work():
            C.ensure_model(on_progress=lambda f, m: setattr(self, "_progress", (f, m)), cancel=cancel)
            from ..hunter import download as DLth
            for k, it in p.load()["items"].items():          # ảnh xem trước cho lưới (nếu chưa có)
                if it.get("thumbnail") and not it.get("thumb_file"):
                    try:
                        DLth.fetch_thumbnail(p, k)
                    except Exception:
                        p.set_item(k, thumb_file="")
            return M.match(p, keys, on_progress=lambda f, m: setattr(self, "_progress", (f, m)), cancel=cancel)
        self._run("match AI so khớp", work)

    def _done_match(self, r):
        c, st = r["counts"], r["stats"]
        self.status.setText(f"So khớp xong ({st.get('device')}, {st.get('seconds')}s{', ' + st['reason'] if st.get('reason') else ''}): "
                            f"{c['dung']} đúng sản phẩm · {c['tuong_tu']} tương tự · {c['khong']} không liên quan"
                            f" · {c['trung_hinh']} trùng hình (ẩn). Thương hiệu nhận diện: {', '.join(r['own_terms']) or '—'}"
                            f"; dễ nhầm: {', '.join(r['competitor_terms']) or '—'}. % là độ giống hình, không phải xác suất.")

    def similar(self):
        if not self.code:
            return
        keys, code, cc = self._sel(), self.code, self.f_cc.isChecked()
        self._run("similar Tìm lại tương tự", lambda: self._cmd("hunter_similar", {"code": code, "keys": keys, "cc_only": cc}))

    def _done_similar(self, r):
        c = r["match"]["counts"]
        self.status.setText(f"Tìm lại theo {len(r['queries'])} tiêu đề: {len(r['new'])} kết quả mới · hiện có {c['dung']} đúng "
                            f"sản phẩm, {c['tuong_tu']} tương tự")

    def _sel(self) -> list[str]:
        return [w.data(Qt.ItemDataRole.UserRole) for w in self.grid.selectedItems()]

    def _it(self, key):
        return next((i for i in self._items if i["key"] == key), None)

    def preview(self):
        for k in self._sel()[:3]:
            QDesktopServices.openUrl(QUrl(self._it(k)["url"]))

    def check(self):
        if not self.code:
            return
        keys, code = self._sel(), self.code
        self._run("check Kiểm tra quyền", lambda: self._cmd("hunter_check", {"code": code, "keys": keys, "limit": 15}))

    def _done_check(self, r):
        cc = sum(1 for i in r["items"] if (i.get("rights") or {}).get("status") == "cc_by")
        self.status.setText(f"Đã kiểm {len(r['checked'])} mục: {cc} có giấy phép Creative Commons"
                            + (f" · {len(r['errors'])} lỗi: {r['errors'][0]['error'][:160]} — chọn lại và bấm 'Kiểm tra quyền' "
                               "để thử lại" if r["errors"] else ""))

    def set_rights(self):
        keys = self._sel()
        if len(keys) != 1:
            QMessageBox.information(self, "Quyền", "Chọn đúng 1 kết quả")
            return
        it = self._it(keys[0])
        dlg = RightsDialog(self, it)
        if dlg.exec():
            try:
                self._cmd("hunter_rights", {"code": self.code, "key": keys[0], "status": dlg.status.currentData(),
                                            "note": dlg.note.text()})
            except Exception as e:
                QMessageBox.warning(self, "Quyền", str(e))
            self.refresh()

    def download(self):
        from ..hunter import download as DL
        from ..hunter.library import Product
        keys = self._sel()
        if not keys or not self.code:
            return
        p = Product.open(self.code)
        items = p.load()["items"]
        ok = [k for k in keys if DL.can_download(items[k])[0]]
        bad = [k for k in keys if k not in ok]
        if bad and not ok:
            QMessageBox.information(self, "Tải về", "Các mục đã chọn chưa đủ quyền: " + DL.can_download(items[bad[0]])[1])
            return

        def work():
            res = {"done": [], "errors": [], "refused": bad}
            for i, k in enumerate(ok):
                if self._cancel.is_set():
                    break
                try:
                    r = DL.download(p, k, cancel=self._cancel,
                                    on_progress=lambda f, m, i=i: setattr(self, "_progress", ((i + f) / len(ok), m)))
                    res["done"].append({"key": k, "skipped": r.get("skipped")})
                except Exception as e:
                    res["errors"].append({"key": k, "error": str(e)[:200]})
            return res
        self._run("download Tải tư liệu", work)

    def _done_download(self, r):
        self._failed = [e["key"] for e in r["errors"]]
        self.status.setText(f"Đã tải {len(r['done'])} mục" + (f" · bỏ qua {len(r['refused'])} mục chưa đủ quyền" if r["refused"] else "")
                            + (f" · {len(r['errors'])} lỗi: {r['errors'][0]['error']} — bấm 'Thử lại mục lỗi'" if r["errors"] else ""))
        self._fill_products()

    def retry_failed(self):
        keys = [k for k in getattr(self, "_failed", []) if self._it(k)]
        if not keys:
            QMessageBox.information(self, "Thử lại", "Không có mục lỗi ở lần tải trước")
            return
        self.grid.clearSelection()
        for i in range(self.grid.count()):
            if self.grid.item(i).data(Qt.ItemDataRole.UserRole) in keys:
                self.grid.item(i).setSelected(True)
        self.download()

    def add_to_project(self):
        if getattr(self.main, "sess", None) is None:
            QMessageBox.information(self, "Dự án", "Mở hoặc tạo dự án trước")
            return
        keys = self._sel()
        if not keys:
            return
        try:
            r = self._cmd("hunter_add_to_project", {"code": self.code, "keys": keys})
        except Exception as e:
            QMessageBox.warning(self, "Dự án", str(e))
            return
        self.status.setText(f"Đã thêm {len(r['added'])} tư liệu vào thư viện media của dự án"
                            + (f" · {len(r['refused'])} mục chưa tải / chưa đủ quyền" if r["refused"] else ""))
        if hasattr(self.main, "reload"):
            self.main.reload()

    def open_folder(self):
        from ..hunter.library import Product, root
        d = Product.open(self.code).dir if self.code else root()
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
