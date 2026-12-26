"""Tab "Phân cảnh & QC" — Smart Scene + Auto QC (Phase 1).

Kịch bản → Giọng đọc → Phân cảnh → Duyệt → Tạo Timeline → QC → Xuất video.
Mọi thay đổi đi qua Session.execute (Hoàn tác được); việc chậm chạy nền bằng main.run_async. Không đụng giao diện cũ.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

STEPS = ["1 Kịch bản", "2 Giọng đọc", "3 Phân cảnh", "4 Duyệt", "5 Tạo Timeline", "6 QC", "7 Xuất video"]
PRESETS = [("9:16 (TikTok / Reels)", "tiktok"), ("1:1", "square"), ("16:9", "youtube_1080p")]
MEDIA_FILTER = "Ảnh / video (*.png *.jpg *.jpeg *.webp *.mp4 *.mov *.m4v *.mkv)"
ST_COLOR = {"PASS": "#2e9e5b", "FAIL": "#d64545", "NEEDS_REVIEW": "#c98a1b"}


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


def _tm(t) -> str:
    return "" if t is None else f"{t:.2f}s"


def _lines(text: str) -> list[list[str]]:
    out = []
    for raw in text.splitlines():
        if raw.strip():
            out.append([x.strip() for x in raw.split("|")])
    return out


class SmartScenePanel(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.busy = False
        self.last_video: str | None = None
        self.last_report: str | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(10, 8, 10, 10)
        self.steps = QLabel()
        self.steps.setWordWrap(True)
        v.addWidget(self.steps)

        g1 = QGroupBox("1 · Kịch bản đã duyệt (mỗi câu một dòng)")
        l1 = QVBoxLayout(g1)
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Dán kịch bản đã duyệt. Không đổi chữ sau khi đã có giọng đọc.")
        self.script.setMinimumHeight(110)
        l1.addWidget(self.script)
        l1.addWidget(_btn("Mở file .txt…", self.load_script))
        v.addWidget(g1)

        g2 = QGroupBox("2 · Giọng đọc")
        l2 = QVBoxLayout(g2)
        self.r_file = QRadioButton("File giọng WAV / MP3 có sẵn (căn mốc từng chữ bằng Whisper có sẵn)")
        self.r_v2 = QRadioButton("KLACUT Voice V2 – Fine-tune, tạo từng câu (sửa câu nào tạo lại câu đó)")
        self.r_file.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.r_file)
        grp.addButton(self.r_v2)
        row = QHBoxLayout()
        self.voice = QLineEdit()
        self.voice.setPlaceholderText("đường dẫn file giọng")
        row.addWidget(self.voice, 1)
        row.addWidget(_btn("Chọn…", self.pick_voice))
        l2.addWidget(self.r_file)
        l2.addLayout(row)
        l2.addWidget(self.r_v2)
        v.addWidget(g2)

        g3 = QGroupBox("Thư viện ảnh / video sản phẩm + dữ liệu đã duyệt")
        f3 = QFormLayout(g3)
        self.lib = QListWidget()
        self.lib.setFixedHeight(70)
        lr = QHBoxLayout()
        lr.addWidget(_btn("Thêm thư mục…", self.add_folder))
        lr.addWidget(_btn("Thêm file…", self.add_files))
        lr.addWidget(_btn("Bỏ dòng chọn", lambda: [self.lib.takeItem(self.lib.row(i)) for i in self.lib.selectedItems()]))
        lw = QWidget()
        lv = QVBoxLayout(lw)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.lib)
        lv.addLayout(lr)
        f3.addRow("Thư viện", lw)
        self.brand, self.headline, self.logo = QLineEdit(), QLineEdit(), QLineEdit()
        lg = QHBoxLayout()
        lg.addWidget(self.logo, 1)
        lg.addWidget(_btn("Chọn…", self.pick_logo))
        f3.addRow("Thương hiệu", self.brand)
        f3.addRow("Tiêu đề mở đầu", self.headline)
        f3.addRow("Logo", lg)
        self.products = QPlainTextEdit()
        self.products.setPlaceholderText("MÃ | tên   (vd. ZCT041 | Polo KLACUT)")
        self.prices = QPlainTextEdit()
        self.prices.setPlaceholderText("Nhãn | số tiền   (vd. Áo Polo | 160000)")
        self.facts = QPlainTextEdit()
        self.facts.setPlaceholderText("Chữ hiện trên hình | từ khóa trong lời, từ khóa   (vd. Size M – 3XL | size từ)")
        for w in (self.products, self.prices, self.facts):
            w.setFixedHeight(64)
        f3.addRow("Sản phẩm", self.products)
        f3.addRow("Giá", self.prices)
        f3.addRow("Ý chính", self.facts)
        self.hotline, self.website = QLineEdit(), QLineEdit()
        f3.addRow("Hotline", self.hotline)
        f3.addRow("Website", self.website)
        self.preset = QComboBox()
        for t, k in PRESETS:
            self.preset.addItem(t, k)
        self.music = QLineEdit()
        mr = QHBoxLayout()
        mr.addWidget(self.music, 1)
        mr.addWidget(_btn("Chọn…", self.pick_music))
        self.captions = QCheckBox("Phụ đề đúng chữ kịch bản")
        self.captions.setChecked(True)
        f3.addRow("Khung hình", self.preset)
        f3.addRow("Nhạc nền", mr)
        f3.addRow("", self.captions)
        f3.addRow("", _btn("Nạp dữ liệu đã duyệt từ JSON…", self.load_approved_json))
        v.addWidget(g3)

        v.addWidget(_btn("3 · Phân cảnh", self.make_plan, True,
                         "Chia cảnh theo lời đọc thật, gợi ý media có sẵn. Chưa đặt gì lên timeline."))

        g4 = QGroupBox("4 · Duyệt cảnh (đổi media trước khi dựng)")
        l4 = QVBoxLayout(g4)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Cảnh", "Thời gian", "Lời", "Media", "Chữ trên hình", "Gợi ý", "Duyệt"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(220)
        self.table.cellDoubleClicked.connect(lambda r, c: self.change_media() if c == 3 else None)
        self.table.cellClicked.connect(self._cell_clicked)
        l4.addWidget(self.table)
        r4 = QHBoxLayout()
        r4.addWidget(_btn("Đổi media…", self.change_media))
        self.b_text = _btn("Sửa lời (Voice V2)…", self.edit_text)
        self.b_regen = _btn("Tạo lại giọng câu", self.regen_voice)
        r4.addWidget(self.b_text)
        r4.addWidget(self.b_regen)
        r4.addWidget(_btn("Duyệt tất cả", lambda: self._exec("scene_plan_set", {"scene": "all", "approved": True})))
        r4.addWidget(_btn("Kiểm trước dựng", self.check))
        r4.addStretch(1)
        l4.addLayout(r4)
        self.check_view = QLabel("")
        self.check_view.setWordWrap(True)
        self.check_view.setTextFormat(Qt.TextFormat.RichText)
        l4.addWidget(self.check_view)
        v.addWidget(g4)

        r5 = QHBoxLayout()
        r5.addWidget(_btn("5 · Tạo / cập nhật Timeline", self.build, True,
                          "Chỉ dựng lại cảnh đã đổi; giọng giữ nguyên nếu không đổi. Hoàn tác được (Ctrl+Z)."))
        r5.addWidget(_btn("Xuất nháp + QC", lambda: self.export(True)))
        v.addLayout(r5)
        r6 = QHBoxLayout()
        r6.addWidget(_btn("6 · QC file đã xuất…", self.qc_pick))
        self.b_report = _btn("Mở báo cáo QC", self.open_report)
        r6.addWidget(self.b_report)
        r6.addWidget(_btn("7 · Xuất video chính + QC", lambda: self.export(False), True))
        v.addLayout(r6)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.state)
        v.addStretch(1)
        sa.setWidget(body)
        outer.addWidget(sa)
        self.r_v2.toggled.connect(self._sync)
        self.refresh()

    # ------------------------------------------------------------------ tiện ích
    def _sess(self):
        return getattr(self.main, "sess", None)

    def _plan(self) -> dict | None:
        s = self._sess()
        if s is None:
            return None
        try:
            return (s.load().get("meta") or {}).get("smart_scene")
        except Exception:
            return None

    def _sync(self):
        pl = self._plan()
        v2 = bool(pl and pl["voice"]["mode"] == "voice_v2")
        self.b_text.setEnabled(v2 and not self.busy)
        self.b_regen.setEnabled(v2 and not self.busy)
        self.voice.setEnabled(self.r_file.isChecked())
        self.b_report.setEnabled(bool(self.last_report))
        done = 0
        if pl:
            done = 3 + (1 if all(sc.get("approved") for sc in pl["scenes"]) else 0)
            if pl.get("last_build"):
                done = 5
        self.steps.setText("  →  ".join(f"<b>{s}</b>" if i < done else s for i, s in enumerate(STEPS)))

    def _run(self, label, fn, done):
        if self._sess() is None:
            QMessageBox.information(self, "Phân cảnh & QC", "Mở hoặc tạo dự án trước.")
            return
        if self.busy:
            return
        self.busy = True
        self.state.setText(f"Đang {label}…")
        self._sync()

        def cb(res, err):
            self.busy = False
            if err:
                self.state.setText(f"<span style='color:{ST_COLOR['FAIL']}'>Lỗi: {err}</span>")
                QMessageBox.warning(self, "Phân cảnh & QC", str(err))
            else:
                done(res)
            if hasattr(self.main, "reload"):
                self.main.reload()
            self.refresh()
        self.main.run_async(fn, cb)

    def _exec(self, cmd, args, label="cập nhật", done=None):
        s = self._sess()
        self._run(label, lambda: s.execute(cmd, args, actor="user"),
                  done or (lambda r: self.state.setText("Xong.")))

    def _row_scene(self) -> str | None:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.text() if it else None

    # ------------------------------------------------------------------ nhập liệu
    def load_script(self):
        f, _ = QFileDialog.getOpenFileName(self, "Kịch bản", "", "Văn bản (*.txt *.md)")
        if f:
            self.script.setPlainText(Path(f).read_text(encoding="utf-8-sig"))

    def pick_voice(self):
        f, _ = QFileDialog.getOpenFileName(self, "Giọng đọc", "", "Âm thanh (*.wav *.mp3 *.m4a *.flac)")
        if f:
            self.voice.setText(f)
            self.r_file.setChecked(True)

    def pick_logo(self):
        f, _ = QFileDialog.getOpenFileName(self, "Logo", "", "Ảnh (*.png *.jpg *.webp)")
        if f:
            self.logo.setText(f)

    def pick_music(self):
        f, _ = QFileDialog.getOpenFileName(self, "Nhạc nền", "", "Âm thanh (*.wav *.mp3 *.m4a)")
        if f:
            self.music.setText(f)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Thư mục ảnh / video sản phẩm")
        if d:
            self.lib.addItem(d)

    def add_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Ảnh / video", "", MEDIA_FILTER)
        for f in fs:
            self.lib.addItem(f)

    def approved(self) -> dict:
        prods = [{"code": x[0], "name": x[1] if len(x) > 1 else ""} for x in _lines(self.products.toPlainText()) if x[0]]
        prices = []
        for x in _lines(self.prices.toPlainText()):
            if len(x) < 2:
                raise ValueError(f"Dòng giá cần 'Nhãn | số tiền': {' | '.join(x)}")
            prices.append({"label": x[0], "amount": int("".join(ch for ch in x[1] if ch.isdigit()) or 0)})
        facts = [{"text": x[0], "keywords": [k.strip() for k in (x[1] if len(x) > 1 else x[0]).split(",") if k.strip()]}
                 for x in _lines(self.facts.toPlainText())]
        return {"brand": self.brand.text().strip(), "headline": self.headline.text().strip(),
                "logo": self.logo.text().strip() or None, "products": prods, "prices": prices, "facts": facts,
                "contact": {"hotline": self.hotline.text().strip(), "website": self.website.text().strip()}}

    def set_approved(self, a: dict):
        self.brand.setText(a.get("brand") or "")
        self.headline.setText(a.get("headline") or "")
        self.logo.setText(a.get("logo") or "")
        self.products.setPlainText("\n".join(f"{p['code']} | {p.get('name', '')}" for p in a.get("products") or []))
        self.prices.setPlainText("\n".join(f"{p['label']} | {p['amount']}" for p in a.get("prices") or []))
        self.facts.setPlainText("\n".join(f"{f['text']} | {', '.join(f.get('keywords') or [])}" for f in a.get("facts") or []))
        c = a.get("contact") or {}
        self.hotline.setText(c.get("hotline", ""))
        self.website.setText(c.get("website", ""))

    def load_approved_json(self):
        f, _ = QFileDialog.getOpenFileName(self, "Dữ liệu đã duyệt", "", "JSON (*.json)")
        if f:
            try:
                self.set_approved(json.loads(Path(f).read_text(encoding="utf-8-sig")))
            except Exception as e:
                QMessageBox.warning(self, "Dữ liệu đã duyệt", f"Không đọc được: {e}")

    # ------------------------------------------------------------------ các bước
    def make_plan(self):
        try:
            ap = self.approved()
        except ValueError as e:
            QMessageBox.warning(self, "Dữ liệu đã duyệt", str(e))
            return
        args = {"script": self.script.toPlainText(), "library": [self.lib.item(i).text() for i in range(self.lib.count())],
                "approved": ap, "preset": self.preset.currentData(), "captions": self.captions.isChecked()}
        if self.r_v2.isChecked():
            args["voice_mode"] = "voice_v2"
        else:
            args["voice"] = self.voice.text().strip()
        if self.music.text().strip():
            args["music"] = self.music.text().strip()
        pl = self._plan()
        if pl and QMessageBox.question(self, "Phân cảnh", "Dự án đã có kế hoạch cảnh. Lập lại (bỏ các lựa chọn media cũ)?") \
                != QMessageBox.StandardButton.Yes:
            return

        def done(r):
            col = ST_COLOR["FAIL"] if r["fail"] else ST_COLOR["NEEDS_REVIEW"] if r["needs_review"] else ST_COLOR["PASS"]
            al = r.get("alignment") or {}
            extra = f" · căn lời {al.get('matched')}/{al.get('total')} chữ" if al else ""
            vs = r.get("voice_synth") or {}
            extra += f" · giọng: tạo {vs['generated']} câu, dùng lại {vs['reused']}" if vs else ""
            self.state.setText(f"Đã chia <b>{r['scenes']}</b> cảnh ({r['duration']:.1f}s){extra} · "
                               f"<span style='color:{col}'>{r['check']}</span> · {r['seconds']}s")
        self._exec("scene_plan_create", args, "phân cảnh (nghe giọng để căn mốc từng chữ)", done)

    def _cell_clicked(self, r, c):
        if c != 6:
            return
        sid = self.table.item(r, 0).text()
        pl = self._plan()
        sc = next((x for x in (pl or {}).get("scenes", []) if x["id"] == sid), None)
        if sc is not None:
            self._exec("scene_plan_set", {"scene": sid, "approved": not sc.get("approved")})

    def change_media(self):
        sid = self._row_scene()
        if not sid:
            return
        f, _ = QFileDialog.getOpenFileName(self, f"Media cho cảnh {sid}", "", MEDIA_FILTER)
        if f:
            self._exec("scene_plan_set", {"scene": sid, "media": f, "approved": True}, f"đổi media cảnh {sid}")

    def edit_text(self):
        sid = self._row_scene()
        pl = self._plan()
        sc = next((x for x in (pl or {}).get("scenes", []) if x["id"] == sid), None)
        if not sc:
            return
        t, ok = QInputDialog.getMultiLineText(self, f"Lời cảnh {sid}", "Lời mới (chỉ tạo lại giọng câu này):", sc["text"])
        if ok and t.strip() and t.strip() != sc["text"]:
            self._exec("scene_plan_set", {"scene": sid, "text": t.strip()}, f"tạo lại giọng cảnh {sid}",
                       lambda r: self.state.setText(f"Giọng: tạo lại {len(r['voice_regenerated'])} câu, "
                                                    f"dùng lại {r['voice_reused']} câu."))

    def regen_voice(self):
        sid = self._row_scene()
        if sid:
            from ..voice_v2 import new_seed
            self._exec("scene_plan_set", {"scene": sid, "seed": new_seed()}, f"tạo lại giọng cảnh {sid}",
                       lambda r: self.state.setText(f"Giọng: tạo lại {len(r['voice_regenerated'])} câu, "
                                                    f"dùng lại {r['voice_reused']} câu."))

    def check(self):
        s = self._sess()
        self._run("kiểm trước dựng", lambda: s.execute("scene_check"), self._show_check)

    def _show_check(self, r):
        rows = [f"<span style='color:{ST_COLOR[i['status']]}'><b>{i['status']}</b></span> "
                f"{i['scene'] or ''} {i['check']}: {i['detail']}" for i in r["items"] if i["status"] != "PASS"][:40]
        col = ST_COLOR["PASS"] if r["ready"] else ST_COLOR["FAIL"]
        self.check_view.setText(f"<b style='color:{col}'>{r['summary']}</b>"
                                f" · {r['fail']} lỗi · {r['needs_review']} cần xem<br>" + "<br>".join(rows))

    def build(self):
        def done(r):
            self.state.setText(f"Timeline: dựng {len(r['rebuilt'])} cảnh, giữ {len(r['kept'])} cảnh"
                               f"{', đặt lại giọng' if r['voice_replaced'] else ', giọng giữ nguyên'} · {r['duration']:.1f}s"
                               " — sửa tay thoải mái, Ctrl+Z để hoàn tác.")
        self._exec("scene_build", {}, "tạo timeline", done)

    def export(self, draft: bool):
        s = self._sess()
        if s is None:
            return
        out = s.dir / "exports" / time.strftime(f"smart_scene_{'nhap' if draft else 'chinh'}_%Y%m%d_%H%M%S.mp4")

        def work():
            e = s.execute("scene_export", {"out": str(out), "draft": draft})
            q = s.execute("qc_run", {"video": str(out), "draft": draft})
            return {"export": e, "qc": q}
        self._run(f"xuất {'bản nháp' if draft else 'video chính'} rồi QC", work, self._show_qc)

    def qc_pick(self):
        s = self._sess()
        if s is None:
            return
        f, _ = QFileDialog.getOpenFileName(self, "Video đã xuất", str(s.dir / "exports"), "MP4 (*.mp4)")
        if f:
            draft = "nhap" in Path(f).name
            self._run("QC", lambda: {"qc": s.execute("qc_run", {"video": f, "draft": draft})}, self._show_qc)

    def _show_qc(self, r):
        q = r["qc"]
        self.last_report = q["report"]
        c = q["counts"]
        probs = "<br>".join(f"<span style='color:{ST_COLOR[i['status']]}'>{i['status']}</span> "
                            f"{i.get('scene') or ''} {_tm(i.get('time'))} {i['check']}: {i['detail']}"
                            for i in q["problems"][:12])
        ex = r.get("export") or {}
        head = f"Đã xuất {ex.get('out')} ({ex.get('resolution')}, {ex.get('seconds')}s)<br>" if ex else ""
        self.state.setText(f"{head}QC: <b style='color:{ST_COLOR[q['status']]}'>{q['status']}</b> · PASS {c['PASS']} · "
                           f"FAIL {c['FAIL']} · NEEDS_REVIEW {c['NEEDS_REVIEW']}<br>{probs}")
        self._sync()

    def open_report(self):
        if self.last_report:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_report))

    # ------------------------------------------------------------------ hiển thị
    def refresh(self):
        pl = self._plan()
        self.table.setRowCount(0)
        if pl:
            if not self.script.toPlainText().strip():
                self.script.setPlainText(pl.get("script", ""))
                self.set_approved(pl.get("approved") or {})
                if pl["voice"]["mode"] == "file":
                    self.voice.setText(pl["voice"].get("path") or "")
                    self.r_file.setChecked(True)
                else:
                    self.r_v2.setChecked(True)
                self.lib.clear()
                for x in pl.get("library_inputs") or []:
                    self.lib.addItem(x)
            for sc in pl["scenes"]:
                r = self.table.rowCount()
                self.table.insertRow(r)
                m = sc.get("media") or {}
                ov = ", ".join(o.get("text", "logo").replace("\n", " · ") for o in sc["overlays"]
                               if o["type"] not in (sc.get("overlays_off") or []))
                vals = [sc["id"], f"{sc['start']:.2f}–{sc['end']:.2f}", sc["text"], m.get("name") or "— chưa có —", ov,
                        f"{m.get('confidence', '')}: {m.get('reason', '')}", "✔" if sc.get("approved") else "☐"]
                for c, val in enumerate(vals):
                    it = QTableWidgetItem(str(val))
                    if c == 5 and m.get("confidence") in ("thấp", "thiếu"):
                        it.setForeground(Qt.GlobalColor.darkYellow)
                    self.table.setItem(r, c, it)
        self._sync()

    def showEvent(self, e):
        self.refresh()
        super().showEvent(e)
