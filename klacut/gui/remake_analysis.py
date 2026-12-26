"""Khu 7 của tab AI Remake — Phân tích video bằng AI chạy trên máy (Phase 2).

Nút chạy / hủy + thanh tiến độ, danh sách cảnh (ảnh, thời gian, lời nói, người/sản phẩm, độ khó), hộp thoại chi tiết
cảnh có vẽ khung người/sản phẩm và cho khoanh vùng sản phẩm bằng chuột. Mọi thao tác đi qua lệnh remake_* (Session).
Nhãn luôn nói rõ: AI THẬT chạy trên máy / phân tích cơ bản không AI / chưa chạy — không bao giờ trình bày như mock.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout)

COLORS = {"person": "#2FBF71", "manual_roi": "#FF4D4D", "coco": "#F0A030"}


def _fmt_t(t: float) -> str:
    m, s = divmod(max(0.0, float(t)), 60)
    return f"{int(m):02d}:{s:05.2f}"


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


def draw_boxes(pm: QPixmap, boxes: list[dict], frame_size, rois: set[str]) -> QPixmap:
    """Vẽ khung (px khung gốc) lên ảnh khóa đã thu nhỏ."""
    out = QPixmap(pm)
    if not boxes or not frame_size:
        return out
    sx, sy = out.width() / frame_size[0], out.height() / frame_size[1]
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    f = QFont()
    f.setPixelSize(max(11, out.height() // 40))
    f.setBold(True)
    p.setFont(f)
    for b in boxes:
        kind = "manual_roi" if b["track"] in rois else ("person" if b["label"] == "person" else "coco")
        c = QColor(COLORS[kind])
        p.setPen(QPen(c, max(2, out.width() // 160)))
        x1, y1, x2, y2 = b["box"]
        r = QRectF(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
        p.drawRect(r)
        tag = {"person": "người", "manual_roi": "SP khoanh tay"}.get(kind, f"{b['label']} (COCO)")
        p.fillRect(QRectF(r.x(), r.y(), min(r.width(), 9 * len(tag) + 10), f.pixelSize() + 6), QColor(0, 0, 0, 150))
        p.setPen(c)
        p.drawText(QPointF(r.x() + 4, r.y() + f.pixelSize() + 1), tag)
    p.end()
    return out


class RoiCanvas(QLabel):
    """Ảnh khóa; kéo chuột để khoanh vùng sản phẩm. Toạ độ trả về tỉ lệ 0..1 theo ảnh."""

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 200)
        self._pm: QPixmap | None = None
        self._a = self._b = None
        self.sel: list[float] | None = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def set_image(self, pm: QPixmap):
        self._pm = pm
        self.sel = None
        self._a = self._b = None
        self.update()

    def _img_rect(self) -> QRectF:
        if not self._pm or self._pm.isNull():
            return QRectF()
        s = min(self.width() / self._pm.width(), self.height() / self._pm.height())
        w, h = self._pm.width() * s, self._pm.height() * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, e):
        p = QPainter(self)
        r = self._img_rect()
        if self._pm and not r.isNull():
            p.drawPixmap(r.toRect(), self._pm)
        if self._a is not None and self._b is not None:
            p.setPen(QPen(QColor(COLORS["manual_roi"]), 2, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(self._a, self._b).normalized())
        p.end()

    def mousePressEvent(self, e):
        self._a = self._b = e.position()
        self.update()

    def mouseMoveEvent(self, e):
        if self._a is not None:
            self._b = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if self._a is None:
            return
        self._b = e.position()
        r = self._img_rect()
        q = QRectF(self._a, self._b).normalized().intersected(r)
        if r.isNull() or q.width() < 6 or q.height() < 6:
            self.sel = None
        else:
            self.sel = [round((q.left() - r.left()) / r.width(), 4), round((q.top() - r.top()) / r.height(), 4),
                        round((q.right() - r.left()) / r.width(), 4), round((q.bottom() - r.top()) / r.height(), 4)]
        self.update()

    def set_selection(self, box: list[float]):
        """Đặt vùng chọn theo tỉ lệ (dùng cho kiểm thử / sửa vùng cũ)."""
        r = self._img_rect()
        self.sel = list(box)
        if not r.isNull():
            self._a = QPointF(r.left() + box[0] * r.width(), r.top() + box[1] * r.height())
            self._b = QPointF(r.left() + box[2] * r.width(), r.top() + box[3] * r.height())
        self.update()


class SceneDialog(QDialog):
    def __init__(self, panel, scene_id: str, roi_mode: bool = False):
        super().__init__(panel)
        self.panel, self.sid = panel, scene_id
        self.setWindowTitle(f"Chi tiết cảnh {scene_id}")
        self.resize(1100, 760)
        r = panel.ex("remake_analysis", {"rid": panel.rid, "scene": scene_id})
        self.sc, self.fs, self.meta = r["scene"], r["frame_size"], r["analysis"]
        self.rois = {x["id"] for x in panel.ex("remake_product_roi", {"rid": panel.rid, "action": "list"})["rois"]}
        lay = QVBoxLayout(self)
        sc = self.sc
        head = QLabel(f"<b>{sc['id']}</b> · {_fmt_t(sc['start'])} → {_fmt_t(sc['end'])} ({sc['duration']:.2f}s) · "
                      f"{'cắt cảnh' if sc['boundary_in'] == 'cut' else 'đoạn của cảnh quay dài' if sc['boundary_in'] == 'split_long_shot' else 'đầu video'}"
                      f" · độ khó <b>{sc['difficulty']['score']}/100 ({sc['difficulty']['level']})</b>"
                      f" · <span style='color:#2FBF71'>AI THẬT chạy trên máy</span>")
        head.setWordWrap(True)
        lay.addWidget(head)
        body = QHBoxLayout()
        lay.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 3)
        self.kf_list = QListWidget()
        self.kf_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.kf_list.setIconSize(QSize(150, 220))
        self.kf_list.setFixedHeight(270)
        self.kf_list.setMovement(QListWidget.Movement.Static)
        self.kf_list.currentRowChanged.connect(self._show_kf)
        left.addWidget(self.kf_list)
        self.canvas = RoiCanvas()
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        left.addWidget(self.canvas, 1)
        roi_row = QHBoxLayout()
        self.roi_label = QLineEdit()
        self.roi_label.setPlaceholderText("Tên sản phẩm (vd: Túi Comfort tím)")
        roi_row.addWidget(QLabel("Kéo chuột trên ảnh để khoanh sản phẩm:"))
        roi_row.addWidget(self.roi_label, 1)
        roi_row.addWidget(_btn("Lưu vùng sản phẩm", self.save_roi, primary=True,
                               tip="AI chỉ biết vật thể chung (COCO), không nhận ra SKU — khoanh tay để bám đúng sản phẩm"))
        left.addLayout(roi_row)
        right = QVBoxLayout()
        body.addLayout(right, 2)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        right.addWidget(self.info, 1)
        self.roi_list = QListWidget()
        self.roi_list.setMaximumHeight(110)
        right.addWidget(QLabel("Vùng sản phẩm đã khoanh (cả video):"))
        right.addWidget(self.roi_list)
        rr = QHBoxLayout()
        rr.addWidget(_btn("Bỏ vùng đã chọn", self.remove_roi))
        rr.addWidget(_btn("Phân tích lại cảnh này", self.reanalyze, primary=True))
        right.addLayout(rr)
        self._fill()
        if roi_mode:
            self.roi_label.setFocus()

    def _boxes_for(self, kf) -> list[dict]:
        bp = next((x for x in self.sc["segmentation_prep"]["box_prompts"] if abs(x["t"] - kf["t"]) < 1e-3), None)
        return bp["boxes"] if bp else []

    def _fill(self):
        self.kf_list.clear()
        self._pms = []
        for kf in self.sc["keyframes"]:
            pm = QPixmap(kf["path"])
            drawn = draw_boxes(pm, self._boxes_for(kf), self.fs, self.rois) if not pm.isNull() else pm
            self._pms.append((pm, drawn, kf))
            it = QListWidgetItem(QIcon(drawn), f"{ {'start': 'đầu', 'mid': 'giữa', 'end': 'cuối'}.get(kf['role'], kf['role'])} · {_fmt_t(kf['t'])}")
            self.kf_list.addItem(it)
        if self._pms:
            self.kf_list.setCurrentRow(len(self._pms) // 2)
        sc = self.sc
        lines = [f"Lời nói ({sc['transcript']['status']}): {sc['transcript']['text'] or '— không có / chưa nhận dạng —'}", ""]
        lines.append("Âm thanh: " + ", ".join(f"{'tiếng' if a['type'] == 'sound' else 'im lặng'} {a['start']:.2f}-{a['end']:.2f}"
                                             for a in sc["audio_segments"]))
        lines.append("")
        lines.append(f"Người ({len(sc['persons'])}): " + "; ".join(
            f"{p['id']} {p['start']:.2f}-{p['end']:.2f}s, tin cậy {p['mean_score']}" for p in sc["persons"]) or "Người: không thấy")
        lines.append("Sản phẩm: " + ("; ".join(
            f"{p['id']} [{'khoanh tay' if p['source'] == 'manual_roi' else 'COCO: ' + p['label']}] {p['label_vi'] if p['source'] != 'manual_roi' else p['label']}"
            for p in sc["products"]) or "chưa có — AI chỉ biết vật thể chung; hãy khoanh tay"))
        if sc.get("other_objects"):
            lines.append("Vật thể khác (COCO): " + ", ".join(sc["other_objects"]))
        mo = sc["motion"]
        if mo.get("person"):
            m = mo["person"]
            lines.append(f"Chuyển động người: tốc độ {m['speed']}, lớn nhất {m['max_speed']} (đường chéo/giây), "
                         f"đổi cỡ ×{m['scale_change']}, {'CHUYỂN ĐỘNG LỚN' if m['large_motion'] else 'bình thường'}"
                         f"{', đổi góc/khoảng cách' if m['viewpoint_change'] else ''}")
        lines.append(f"Máy quay: dịch {mo['camera']['mean_shift']} khung/giây (heuristic)")
        lines.append("")
        lines.append("Cảnh báo:" if sc["warnings"] else "Cảnh báo: không có")
        lines += [f" ⚠ {w['msg']}" for w in sc["warnings"]]
        lines.append("")
        lines.append(f"Độ khó {sc['difficulty']['score']}/100 ({sc['difficulty']['level']}): "
                     + (", ".join(sc["difficulty"]["reasons"]) or "không có yếu tố khó"))
        lines.append("Phương pháp gợi ý:")
        lines += [f" • {m}" for m in sc["suggested_methods"]]
        if sc.get("requires"):
            lines.append("Cần thêm:")
            lines += [f" • {m}" for m in sc["requires"]]
        lines.append("")
        lines.append("Ghi chú: độ khó/che khuất/phương pháp là heuristic từ số đo; phát hiện vật thể là COCO chung, "
                     "không nhận thương hiệu/SKU.")
        self.info.setPlainText("\n".join(lines))
        self.roi_list.clear()
        for r in self.panel.ex("remake_product_roi", {"rid": self.panel.rid, "action": "list"})["rois"]:
            it = QListWidgetItem(f"{r['id']} · {r['label']} · tại {_fmt_t(r['t'])}")
            it.setData(Qt.ItemDataRole.UserRole, r["id"])
            self.roi_list.addItem(it)

    def _show_kf(self, row: int):
        if 0 <= row < len(self._pms):
            self.canvas.set_image(self._pms[row][1])

    def current_kf(self):
        row = self.kf_list.currentRow()
        return self._pms[row][2] if 0 <= row < len(self._pms) else None

    def save_roi(self):
        kf = self.current_kf()
        if kf is None or not self.canvas.sel:
            QMessageBox.information(self, "Khoanh vùng", "Chọn ảnh khóa rồi kéo chuột quanh sản phẩm trước.")
            return
        try:
            r = self.panel.ex("remake_product_roi", {"rid": self.panel.rid, "action": "add", "t": kf["t"],
                                                     "box": self.canvas.sel, "label": self.roi_label.text()})
        except Exception as e:
            QMessageBox.warning(self, "Khoanh vùng", str(e))
            return
        self.rois.add(r["added"]["id"])
        self.panel.status.setText(f"Đã lưu vùng {r['added']['label']} — bấm 'Phân tích lại cảnh' để bám vị trí.")
        self._fill()

    def remove_roi(self):
        it = self.roi_list.currentItem()
        if it:
            try:
                self.panel.ex("remake_product_roi", {"rid": self.panel.rid, "action": "remove",
                                                     "id": it.data(Qt.ItemDataRole.UserRole)})
            except Exception as e:
                QMessageBox.warning(self, "Khoanh vùng", str(e))
            self._fill()

    def reanalyze(self):
        self.panel.analysis.run(scene_id=self.sid)
        self.accept()


class AnalysisSection:
    """Dựng + cập nhật khu 7 (gắn vào RemakePanel)."""

    def __init__(self, panel):
        self.panel = panel
        self._sig = None
        self._fetching = None
        g = self.group = QGroupBox("7 · Phân tích video bằng AI (trên máy)")
        v = QVBoxLayout(g)
        self.badge = QLabel("Chưa phân tích")
        self.badge.setWordWrap(True)
        self.badge.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.badge)
        self.env = QLabel("")
        self.env.setWordWrap(True)
        self.env.setObjectName("hint")
        v.addWidget(self.env)
        r = QHBoxLayout()
        self.run_btn = _btn("Phân tích video bằng AI local", self.run, primary=True,
                            tip="Cảnh + lời nói (Whisper) + người/vật thể (YOLOX-s) + chuyển động. Không gửi gì ra ngoài.")
        r.addWidget(self.run_btn)
        self.cancel_btn = _btn("Hủy phân tích", self.cancel, tip="Dừng lượt phân tích AI đang chạy (giải phóng GPU)")
        r.addWidget(self.cancel_btn)
        self.fetch_btn = _btn("Tải YOLOX-s (35 MB)", self.fetch_model,
                              tip="Mô hình nhỏ đã được duyệt; kiểm SHA-256 trước khi dùng")
        r.addWidget(self.fetch_btn)
        v.addLayout(r)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(True)
        self.bar.setFormat("—")
        v.addWidget(self.bar)
        t = self.table = QTableWidget(0, 7)
        t.setHorizontalHeaderLabels(["Ảnh", "Cảnh", "Thời gian", "Lời nói", "Người / sản phẩm", "Độ khó", "Gợi ý"])
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setIconSize(QSize(56, 96))
        t.verticalHeader().setDefaultSectionSize(100)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        t.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate((70, 50, 120, 220, 170, 90)):
            t.setColumnWidth(i, w)
        t.setMinimumHeight(260)
        t.cellDoubleClicked.connect(lambda *_: self.detail())
        v.addWidget(t)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("Xem chi tiết cảnh", self.detail))
        r2.addWidget(_btn("Khoanh vùng sản phẩm…", lambda: self.detail(roi_mode=True)))
        r2.addWidget(_btn("Phân tích lại cảnh", self.reanalyze_selected))
        v.addLayout(r2)

    # ---------------------------------------------------------------- hành động
    def _jobs(self):
        from ..remake.jobs import JobManager
        from ..remake.store import RemakeProject
        p = self.panel
        return JobManager(RemakeProject.open(p.main.sess.dir, p.rid))

    def running_job(self):
        if not self.panel.rid or not self.panel.main.sess:
            return None
        try:
            jobs = [j for j in self._jobs().list() if j["kind"] == "analyze_full"]
        except Exception:
            return None
        live = [j for j in jobs if j["state"] in ("pending", "validating", "ready", "analyzing")]
        return live[-1] if live else (jobs[-1] if jobs else None)

    def run(self, scene_id: str | None = None):
        p = self.panel
        if not p._need():
            return
        cur = self.running_job()
        if cur and cur["state"] in ("validating", "ready", "analyzing") and (cur.get("pid") or cur["state"] == "analyzing"):
            QMessageBox.information(p, "AI Remake", "Đang có lượt phân tích chạy. Đợi xong hoặc bấm Hủy phân tích.")
            return
        params = {"scene_id": scene_id} if scene_id else {}
        r = p._try("remake_job_submit", {"rid": p.rid, "kind": "analyze_full", "provider": "local_vision",
                                         "params": params, "run": True})
        if r:
            p.status.setText(f"Phân tích {'cảnh ' + scene_id if scene_id else 'cả video'}: {r['state_label']} — "
                             f"{r.get('message') or ''}")

    def cancel(self):
        j = self.running_job()
        if j and j["state"] not in ("preview_ready", "failed", "cancelled", "approved", "applied"):
            self.panel._try("remake_job_control", {"rid": self.panel.rid, "job": j["id"], "action": "cancel"},
                            "Đã yêu cầu hủy phân tích")

    def fetch_model(self):
        if self._fetching and self._fetching.is_alive():
            return
        res = {}

        def work():
            try:
                res["r"] = self.panel.ex("remake_model", {"action": "fetch"})
            except Exception as e:
                res["e"] = str(e)
        self._fetch_res = res
        self._fetching = threading.Thread(target=work, daemon=True)
        self._fetching.start()
        self.env.setText("Đang tải YOLOX-s (35 MB) từ GitHub và kiểm SHA-256…")

    def selected_scene(self) -> str | None:
        row = self.table.currentRow()
        it = self.table.item(row, 1) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def detail(self, roi_mode: bool = False):
        sid = self.selected_scene()
        if not sid:
            QMessageBox.information(self.panel, "AI Remake", "Chọn 1 cảnh trong danh sách (cần phân tích AI trước).")
            return
        d = self.panel.data() or {}
        if not d.get("analysis"):
            QMessageBox.information(self.panel, "AI Remake", "Danh sách hiện là phân tích cơ bản (không AI). "
                                    "Bấm 'Phân tích video bằng AI local' trước.")
            return
        try:
            dlg = SceneDialog(self.panel, sid, roi_mode)
        except Exception as e:
            QMessageBox.warning(self.panel, "AI Remake", f"Không mở được chi tiết cảnh: {e}")
            return
        self.last_dialog = dlg
        dlg.show()

    def reanalyze_selected(self):
        sid = self.selected_scene()
        if sid:
            self.run(scene_id=sid)

    # ---------------------------------------------------------------- hiển thị
    def env_text(self) -> str:
        from ..remake import sysinfo
        from ..remake.analysis import models
        st = models.verify()
        g = sysinfo.gpu_info()
        self.fetch_btn.setVisible(not st["ok"])
        try:
            from ..util import load_config
            wm = load_config().get("whisper_model") or "large-v3-turbo"
        except Exception:
            wm = "large-v3-turbo"
        gpu = f"GPU {g['name']} · trống {g['free_mb']} MB" if g else "không thấy GPU NVIDIA → chạy CPU (chậm hơn)"
        mdl = "YOLOX-s ✔ (SHA-256 đúng)" if st["ok"] else f"YOLOX-s ✖ {st['reason']}"
        return f"{mdl} · Whisper {wm} (chỉ dùng nếu đã có sẵn trong máy) · {gpu}"

    def refresh(self, d: dict | None, jobs: list[dict]) -> str:
        if self._fetching is not None and not self._fetching.is_alive():
            res = getattr(self, "_fetch_res", {})
            self._fetching = None
            self._env_t = 0
            if res.get("e"):
                QMessageBox.warning(self.panel, "Tải mô hình", res["e"])
        import time as _time
        if self._fetching is None and _time.time() - getattr(self, "_env_t", 0) > 10:   # nvidia-smi chậm -> 10 s/lần
            self._env_t = _time.time()
            try:
                self.env.setText(self.env_text())
            except Exception as e:
                self.env.setText(f"Không kiểm tra được môi trường: {e}")
        if not d:
            self.table.setRowCount(0)
            self.badge.setText("Chưa phân tích")
            self.bar.setValue(0)
            self.bar.setFormat("—")
            return "Chưa bắt đầu"
        aj = [j for j in jobs if j["kind"] == "analyze_full"]
        last = aj[-1] if aj else None
        if last:
            from ..remake.jobs import STATE_LABELS
            self.bar.setValue(int(float(last.get("progress") or 0) * 1000))
            msg = (last.get("error") or {}).get("msg") or last.get("message") or ""
            self.bar.setFormat(f"{STATE_LABELS[last['state']]} · %p% · {msg[:90]}")
        else:
            self.bar.setValue(0)
            self.bar.setFormat("Chưa chạy")
        a = d.get("analysis")
        scenes = d.get("scenes") or []
        if a:
            parts = a.get("ai_parts", {})
            vr = a.get("vram") or {}
            sp = a.get("speed") or {}
            ai = []
            ai.append("Lời nói: Whisper ✔" if parts.get("asr") else "Lời nói: chưa nhận dạng")
            ai.append("Người/vật thể: YOLOX-s ✔" if parts.get("detection") else "Người/vật thể: chưa chạy")
            vtxt = (f" · VRAM +{vr.get('peak_delta_mb')} MB ({vr.get('gpu')})" if vr.get("available") else "")
            self.badge.setText(f"<span style='background:#1E5B3A;color:#fff;padding:2px 6px'>AI THẬT · chạy trên máy</span>"
                               f" &nbsp;{' · '.join(ai)} · {sp.get('video_seconds')}s video / {sp.get('total_seconds')}s"
                               f"{vtxt} · {a.get('version', '')[-11:]}")
        elif scenes:
            self.badge.setText("<span style='background:#5A6070;color:#fff;padding:2px 6px'>Phân tích cơ bản — KHÔNG AI</span>"
                               " &nbsp;chỉ có điểm cắt cảnh. Bấm 'Phân tích video bằng AI local' để có lời nói, người, sản phẩm.")
        else:
            self.badge.setText("Chưa phân tích")
        sig = (a or {}).get("dir"), len(scenes), tuple(s.get("id") for s in scenes)
        if sig != self._sig:
            self._sig = sig
            self._fill_table(scenes, bool(a))
        if last and last["state"] == "analyzing":
            return f"Đang phân tích · {int(float(last.get('progress') or 0) * 100)}%"
        if a:
            return f"AI thật · {len(scenes)} cảnh"
        return "Phân tích cơ bản (không AI)" if scenes else "Chưa phân tích"

    def _fill_table(self, scenes: list[dict], is_ai: bool):
        sel = self.selected_scene()
        t = self.table
        t.setRowCount(len(scenes))
        for row, s in enumerate(scenes):
            thumb = QTableWidgetItem()
            if s.get("thumb") and Path(s["thumb"]).exists():
                pm = QPixmap(s["thumb"])
                if not pm.isNull():
                    thumb.setIcon(QIcon(pm.scaled(56, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)))
            cells = [thumb, QTableWidgetItem(s["id"]),
                     QTableWidgetItem(f"{_fmt_t(s['start'])} → {_fmt_t(s['end'])}\n{s.get('duration', s['end'] - s['start']):.2f}s"
                                      + ("\n(đoạn của cảnh dài)" if s.get("boundary_in") == "split_long_shot" else "")),
                     QTableWidgetItem((s.get("transcript") or ("—" if is_ai else "chưa phân tích AI"))[:160]),
                     QTableWidgetItem((f"{s.get('persons', 0)} người" + (f" · SP: {', '.join(s['products'])}"
                                                                           if s.get("products") else " · chưa có SP"))
                                      if is_ai else "—"),
                     QTableWidgetItem(f"{s['difficulty']}/100\n{s['level']}" if is_ai and "difficulty" in s else "—"),
                     QTableWidgetItem((s.get("method") or "") + (f"\n⚠ {s['warnings']} cảnh báo" if s.get("warnings") else "")
                                      if is_ai else s.get("status", ""))]
            for c, it in enumerate(cells):
                it.setData(Qt.ItemDataRole.UserRole, s["id"])
                it.setToolTip(it.text())
                t.setItem(row, c, it)
            if s["id"] == sel:
                t.setCurrentCell(row, 1)
