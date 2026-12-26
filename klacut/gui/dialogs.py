"""Cac hop thoai: cai dat, phan tich rally, xuat, duyet ke hoach, du an moi."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..render import PRESETS
from ..util import fmt_time, load_config, save_config


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt")
        self.setMinimumWidth(520)
        self.cfg = load_config()
        f = QFormLayout(self)
        self.provider = QComboBox()
        self.provider.addItems(["anthropic", "openai", "gemini"])
        self.provider.setCurrentText(self.cfg["provider"])
        f.addRow("Nhà cung cấp AI (agent)", self.provider)
        self.ai_fallback = QLabel('Không tự chuyển nhà cung cấp: API lỗi thì báo lỗi, bạn tự chọn nhà cung cấp khác. '
                                  'Mỗi tác vụ cloud có thể tính phí đều hỏi duyệt riêng (Công cụ › AI & Chi phí).')
        self.ai_fallback.setWordWrap(True)
        f.addRow('Dự phòng API', self.ai_fallback)
        self.models = {}
        from ..ai_hub import keys as K
        for p in ("anthropic", "openai", "gemini"):
            m = QLineEdit(self.cfg["models"].get(p, ""))
            self.models[p] = m
            f.addRow(f"Model {p}", m)
            st = K.status(p)
            src = {"dpapi": "mã hóa", "plaintext_config": "CHỮ THƯỜNG — nên mã hóa"}.get(st.get("source"),
                                                                                   st.get("source") or "")
            lab = QLabel((f"{st['masked']} ({src})" if st.get("masked") else "chưa có")
                         + " — nhập / thay / thu hồi ở Công cụ › AI & Chi phí")
            lab.setWordWrap(True)
            f.addRow(f"API key {p}", lab)
        self.wmodel = QLineEdit(self.cfg["whisper_model"])
        self.wlang = QLineEdit(self.cfg["whisper_language"])
        f.addRow("Whisper model (RTX 4060 8GB: large-v3-turbo hoặc medium)", self.wmodel)
        f.addRow("Ngôn ngữ giọng nói (vi, en, auto)", self.wlang)
        self.tts_provider = QComboBox()
        self.tts_provider.addItems(["edge", "command"])
        self.tts_provider.setCurrentText(self.cfg["tts_provider"])
        self.tts_voice = QLineEdit(self.cfg["tts_voice"])
        self.tts_cmd = QLineEdit(self.cfg["tts_command"])
        self.tts_cmd.setPlaceholderText('lệnh TTS ngoài, dùng {text_file} {out} {voice}')
        f.addRow("TTS", self.tts_provider)
        f.addRow("Giọng mặc định", self.tts_voice)
        f.addRow("Lệnh TTS ngoài", self.tts_cmd)
        self.encoder = QComboBox()
        self.encoder.addItems(["auto", "nvenc", "x264"])
        self.encoder.setCurrentText(self.cfg["export_encoder"])
        f.addRow("Bộ mã hóa video", self.encoder)
        self.gpu_decode = QComboBox()
        self.gpu_decode.addItems(["Tự động (GPU nếu được)", "Tắt (luôn CPU)"])
        self.gpu_decode.setCurrentIndex(1 if str(self.cfg.get("gpu_decode", "auto")).lower() == "off" else 0)
        self.gpu_decode.setToolTip("Giải mã video bằng GPU NVIDIA (NVDEC) khi dựng xem trước. Lỗi GPU sẽ tự chuyển về CPU.")
        f.addRow("Tăng tốc GPU giải mã", self.gpu_decode)
        self.gpu_decode_export = QCheckBox("Dùng GPU giải mã cả khi xuất video")
        self.gpu_decode_export.setChecked(bool(self.cfg.get("gpu_decode_export", False)))
        f.addRow("", self.gpu_decode_export)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def save(self):
        c = self.cfg
        c["api_keys"] = load_config().get("api_keys") or {}   # không ghi đè trạng thái key mới nhất (vd. vừa mã hóa)
        c["provider"] = self.provider.currentText()
        for p in self.models:                      # Mốc 5: key KHÔNG lưu ở đây nữa (AI & Chi phí, mã hóa DPAPI)
            c["models"][p] = self.models[p].text().strip()
        c["whisper_model"] = self.wmodel.text().strip() or "large-v3-turbo"
        c["whisper_language"] = self.wlang.text().strip() or "vi"
        c["tts_provider"] = self.tts_provider.currentText()
        c["tts_voice"] = self.tts_voice.text().strip()
        c["tts_command"] = self.tts_cmd.text().strip()
        c["export_encoder"] = self.encoder.currentText()
        c["gpu_decode"] = "off" if self.gpu_decode.currentIndex() == 1 else "auto"
        c["gpu_decode_export"] = bool(self.gpu_decode_export.isChecked())
        save_config(c)
        self.accept()


# Mốc 6: hộp thoại Xuất video được MỞ RỘNG (đa tỷ lệ, hàng loạt, preflight QC) — cùng tên, giữ .preset/.encoder/.path
from .export_ui import ExportDialog  # noqa: E402,F401


class ApprovalDialog(QDialog):
    """Cong duyet ke hoach: agent gui ke hoach, nguoi dung duyet hoac yeu cau sua."""

    def __init__(self, parent, plan: str):
        super().__init__(parent)
        self.setWindowTitle("Duyệt kế hoạch dựng")
        self.setMinimumSize(560, 420)
        self.answer = "Chưa duyệt. Hãy hỏi lại tôi."
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Agent đề xuất kế hoạch sau. Duyệt để agent bắt đầu cắt:"))
        t = QPlainTextEdit(plan)
        t.setReadOnly(True)
        v.addWidget(t)
        self.fb = QLineEdit()
        self.fb.setPlaceholderText("Hoặc gõ yêu cầu chỉnh sửa rồi bấm 'Gửi chỉnh sửa'")
        v.addWidget(self.fb)
        row = QHBoxLayout()
        ok, edit = QPushButton("Duyệt"), QPushButton("Gửi chỉnh sửa")
        ok.clicked.connect(self._ok)
        edit.clicked.connect(self._edit)
        row.addStretch(1)
        row.addWidget(edit)
        row.addWidget(ok)
        v.addLayout(row)

    def _ok(self):
        self.answer = "approved"
        self.accept()

    def _edit(self):
        self.answer = "Chưa duyệt. Người dùng yêu cầu: " + (self.fb.text().strip() or "hãy đề xuất lại")
        self.accept()


class RallyDialog(QDialog):
    """Phan tich pha cau va cat tu dong. Nguoi dung chinh do nhay roi xem danh sach doan."""

    def __init__(self, parent, media_id: str, analyze_fn, apply_fn):
        super().__init__(parent)
        self.setWindowTitle(f"Phát hiện pha cầu — {media_id}")
        self.setMinimumSize(640, 520)
        self.media_id, self.analyze_fn, self.apply_fn = media_id, analyze_fn, apply_fn
        v = QVBoxLayout(self)
        f = QFormLayout()
        self.sens = QDoubleSpinBox(); self.sens.setRange(1.5, 12); self.sens.setValue(4.0); self.sens.setSingleStep(0.5)
        self.hits = QSpinBox(); self.hits.setRange(2, 30); self.hits.setValue(4)
        self.gap = QDoubleSpinBox(); self.gap.setRange(0.5, 8); self.gap.setValue(2.8); self.gap.setSingleStep(0.2)
        self.pre = QDoubleSpinBox(); self.pre.setRange(0, 5); self.pre.setValue(1.0); self.pre.setSingleStep(0.25)
        self.post = QDoubleSpinBox(); self.post.setRange(0, 5); self.post.setValue(1.5); self.post.setSingleStep(0.25)
        self.total = QDoubleSpinBox(); self.total.setRange(0, 600); self.total.setValue(55); self.total.setSuffix(" s (0 = không giới hạn)")
        self.order = QComboBox(); self.order.addItems(["score", "time"])
        self.fit = QComboBox(); self.fit.addItems(["blur", "cover", "contain"])
        self.clear = QCheckBox("Xóa clip hiện có trên V1 trước"); self.clear.setChecked(True)
        f.addRow("Độ nhạy tiếng cầu (giảm nếu bỏ sót)", self.sens)
        f.addRow("Số cú đánh tối thiểu / pha", self.hits)
        f.addRow("Khoảng cách tối đa giữa 2 cú (s)", self.gap)
        f.addRow("Thêm trước / sau (s)", self.pre)
        f.addRow("", self.post)
        f.addRow("Tổng độ dài tối đa", self.total)
        f.addRow("Sắp xếp", self.order)
        f.addRow("Khung 9:16", self.fit)
        f.addRow("", self.clear)
        v.addLayout(f)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Bắt đầu", "Kết thúc", "Cú đánh", "Chuyển động", "Điểm"])
        v.addWidget(self.table)
        self.info = QLabel("Bấm 'Phân tích' để xem các pha cầu tìm được.")
        v.addWidget(self.info)
        row = QHBoxLayout()
        self.b_an = QPushButton("Phân tích")
        self.b_cut = QPushButton("Cắt tự động vào timeline")
        self.b_cut.setEnabled(False)
        self.b_an.clicked.connect(self.analyze)
        self.b_cut.clicked.connect(self.apply)
        row.addStretch(1); row.addWidget(self.b_an); row.addWidget(self.b_cut)
        v.addLayout(row)

    def params(self) -> dict:
        return {"media": self.media_id, "sensitivity": self.sens.value(), "min_hits": self.hits.value(),
                "max_gap": self.gap.value(), "pre": self.pre.value(), "post": self.post.value()}

    def analyze(self):
        self.b_an.setEnabled(False)
        self.info.setText("Đang phân tích âm thanh…")
        self.analyze_fn(self.params(), self.show_result)

    def show_result(self, res, err):
        self.b_an.setEnabled(True)
        if err:
            self.info.setText(f"Lỗi: {err}")
            return
        segs = res["segments"]
        self.table.setRowCount(len(segs))
        for i, s in enumerate(segs):
            for j, val in enumerate([fmt_time(s["start"]), fmt_time(s["end"]), s["hits"], s.get("motion", "-"), s["score"]]):
                self.table.setItem(i, j, QTableWidgetItem(str(val)))
        self.info.setText(f"Tìm thấy {len(segs)} pha cầu ({res['total_hits']} cú đánh)." if segs else
                          f"Không có pha nào ({res['total_hits']} cú đánh rải rác). Thử giảm độ nhạy hoặc số cú tối thiểu.")
        self.b_cut.setEnabled(bool(segs))

    def apply(self):
        a = self.params()
        a.update(order=self.order.currentText(), fit=self.fit.currentText(), clear=self.clear.isChecked())
        if self.total.value() > 0:
            a["max_total"] = self.total.value()
        self.apply_fn(a)
        self.accept()


def text_dialog(parent, title: str, obj) -> None:
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.setMinimumSize(560, 420)
    v = QVBoxLayout(d)
    t = QPlainTextEdit(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2))
    t.setReadOnly(True)
    v.addWidget(t)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    bb.rejected.connect(d.reject)
    v.addWidget(bb)
    d.exec()


def form_dialog(parent, title: str, fields: list[tuple], note: str = "") -> dict | None:
    """Hộp thoại form chung. fields: (key, nhãn, kiểu, mặc định, tùy chọn)
    kiểu: str | text | float | int | bool | choice | color.  Trả về dict hoặc None nếu bấm Hủy."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog, QWidget
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.setMinimumWidth(480)
    v = QVBoxLayout(d)
    if note:
        lb = QLabel(note)
        lb.setWordWrap(True)
        v.addWidget(lb)
    f = QFormLayout()
    widgets: dict = {}
    for fd in fields:
        key, label, kind, default = fd[:4]
        opt = fd[4] if len(fd) > 4 else None
        if kind == "float":
            w = QDoubleSpinBox()
            lo, hi, step = opt or (-1e6, 1e6, 0.1)
            w.setRange(lo, hi)
            w.setSingleStep(step)
            w.setDecimals(2)
            w.setValue(float(default))
        elif kind == "int":
            w = QSpinBox()
            lo, hi = opt or (0, 100000)
            w.setRange(lo, hi)
            w.setValue(int(default))
        elif kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(default))
        elif kind == "choice":
            w = QComboBox()
            w.addItems([str(o) for o in opt])
            w.setCurrentText(str(default))
        elif kind == "text":
            w = QPlainTextEdit(str(default or ""))
            w.setMaximumHeight(90)
        elif kind == "color":
            box = QWidget()
            hl = QHBoxLayout(box)
            hl.setContentsMargins(0, 0, 0, 0)
            ed = QLineEdit(str(default or ""))
            bt = QPushButton("Chọn…")

            def pick(_=False, ed=ed):
                c = QColorDialog.getColor(QColor(ed.text() or "#FFD400"), d, "Chọn màu")
                if c.isValid():
                    ed.setText(c.name().upper())
            bt.clicked.connect(pick)
            hl.addWidget(ed, 1)
            hl.addWidget(bt)
            w, widgets[key] = box, ("color", ed)
            f.addRow(label, w)
            continue
        else:
            w = QLineEdit(str(default or ""))
        widgets[key] = (kind, w)
        f.addRow(label, w)
    v.addLayout(f)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    v.addWidget(bb)
    if d.exec() != QDialog.DialogCode.Accepted:
        return None
    out = {}
    for key, (kind, w) in widgets.items():
        if kind == "float":
            out[key] = w.value()
        elif kind == "int":
            out[key] = w.value()
        elif kind == "bool":
            out[key] = w.isChecked()
        elif kind == "choice":
            out[key] = w.currentText()
        elif kind == "text":
            out[key] = w.toPlainText().strip()
        else:
            out[key] = w.text().strip()
    return out
