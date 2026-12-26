"""Công cụ TTS chung (nút "TTS" trên thanh công cụ): chọn model giọng -> nhập lời -> Tạo giọng / Nghe thử / Tạo lại /
Lưu âm thanh / Đưa vào Timeline. Chia câu + tạo lại riêng từng câu; danh sách các bản đã tạo (lưu trong dự án).

Mọi việc tạo giọng đi qua lệnh tts_generate (tts_hub gọi lại engine có sẵn) — cửa sổ này không có logic tạo giọng riêng.
ElevenLabs: hỏi xác nhận (số ký tự, hạn mức, nội dung gửi lên cloud) trước MỖI lần gọi tính phí.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
                               QSizePolicy, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAVE_MM = True
except Exception:                       # thiếu QtMultimedia -> mở bằng trình phát mặc định
    HAVE_MM = False

from .audio_device import ensure_default, follow_default
from .. import tts_hub as H

STYLE_ENGINES = ("voice_v4",)          # engine chọn kiểu giọng bằng nút tròn
STATE_COLOR = {"ready": "#2e9e5b", "not_connected": "#9aa0a6", "loading": "#c98a1b", "error": "#d64545"}


class _Bridge(QObject):
    done = Signal(object, object, object)       # (tag, result, error)
    progress = Signal(str)


def _btn(text, fn, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setToolTip(tip)
    b.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)     # không co nhỏ hơn chữ (không cắt chữ)
    b.clicked.connect(lambda checked=False: fn())
    return b


def _fit_buttons(root: QWidget):
    """Bề rộng tối thiểu mỗi nút = chữ thật (theo font sau khi áp giao diện) + lề — chữ không bao giờ bị cắt."""
    for b in root.findChildren(QPushButton):
        b.ensurePolished()
        b.setMinimumWidth(max(b.minimumWidth(), b.fontMetrics().horizontalAdvance(b.text()) + 28))


class ElevenLabsSettings(QDialog):
    """Cài đặt ElevenLabs: API key lưu bằng Windows DPAPI (không vào dự án / log / Git), kiểm tra kết nối (miễn phí)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from ..tts_hub import elevenlabs as EL
        self.EL = EL
        self.setWindowTitle("Cài đặt ElevenLabs")
        self.resize(520, 220)
        v = QVBoxLayout(self)
        info = QLabel("API key được mã hóa bằng tài khoản Windows (DPAPI) và lưu riêng trên máy này — không ghi vào dự "
                      "án, nhật ký hay Git. Kiểm tra kết nối chỉ đọc thông tin tài khoản (không tính phí).")
        info.setWordWrap(True)
        info.setObjectName("hint")
        v.addWidget(info)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Dán API key ElevenLabs (xi-api-key)…" if not EL.has_key() else
                                    "Đã lưu key — dán key mới để thay")
        v.addWidget(self.key)
        r = QHBoxLayout()
        r.addWidget(_btn("Lưu key", self.save, True))
        r.addWidget(_btn("Kiểm tra kết nối", self.check))
        r.addWidget(_btn("Xóa key", self.clear))
        r.addStretch(1)
        v.addLayout(r)
        self.state = QLabel("Đã có key" if EL.has_key() else "Chưa có key")
        self.state.setWordWrap(True)
        v.addWidget(self.state)
        _fit_buttons(self)

    def save(self):
        try:
            self.EL.save_key(self.key.text())
        except Exception as e:
            QMessageBox.warning(self, "ElevenLabs", str(e))
            return
        self.key.clear()
        self.state.setText("Đã lưu key (mã hóa DPAPI). Bấm Kiểm tra kết nối.")

    def check(self):
        st = H.ENGINES["elevenlabs"].check()
        self.state.setText(f"{H.STATES[st['state']]} — {st.get('detail', '')}")

    def clear(self):
        if QMessageBox.question(self, "ElevenLabs", "Xóa API key đã lưu trên máy này?") == QMessageBox.StandardButton.Yes:
            self.EL.clear_key()
            H.ENGINES["elevenlabs"]._cache.clear()
            self.state.setText("Đã xóa key")


class TTSWindow(QDialog):
    def __init__(self, main):
        super().__init__(main if isinstance(main, QWidget) else None)
        self.main = main
        self.setWindowTitle("TTS — Tạo giọng đọc")
        # không đặt cỡ tối thiểu cứng: Qt lấy cỡ tối thiểu của layout -> thu nhỏ cửa sổ không làm nút / chữ bị cắt
        self.resize(980, 760)
        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)
        self.bridge.progress.connect(lambda s: self.state.setText(s))
        self.busy = False
        self.statuses: dict = {}
        self.group = None                       # nhóm câu của đoạn đang tạo
        self.sentences: list[str] = []
        self.player = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        # ---- model + giọng
        top = QGridLayout()
        top.setHorizontalSpacing(8)
        self.engine = QComboBox()
        self.engine.setMinimumWidth(180)
        self.engine.currentIndexChanged.connect(lambda *_: self._engine_changed())
        self.voice = QComboBox()
        self.voice.setMinimumWidth(150)
        self.model = QComboBox()
        self.model.setMinimumWidth(140)
        self.model.currentIndexChanged.connect(lambda *_: self._cost())
        self.eng_state = QLabel("")
        self.eng_state.setWordWrap(True)
        self.eng_state.setObjectName("hint")
        top.addWidget(QLabel("Model giọng"), 0, 0)
        top.addWidget(self.engine, 0, 1)
        self.voice_lab = QLabel("Giọng")
        top.addWidget(self.voice_lab, 0, 2)
        top.addWidget(self.voice, 0, 3)
        self.model_lab = QLabel("Model")
        top.addWidget(self.model_lab, 1, 2)
        top.addWidget(self.model, 1, 3)
        top.addWidget(self.eng_state, 1, 0, 1, 2)
        bt = QVBoxLayout()
        # máy chạy AI Render Server cho KLACUT Voice V2/V3/V4 (ghi render_server_mode; cấu hình hai bên giữ nguyên)
        from .. import voice_v2 as V2
        self.render_mode = QComboBox()
        for k, n in V2.MODES.items():
            self.render_mode.addItem(n, k)
        self.render_mode.setCurrentIndex(max(0, self.render_mode.findData(V2.settings()["mode"])))
        self.render_mode.setToolTip("Máy chạy KLACUT Voice V2/V3/V4. Máy này = AI Render Server local 127.0.0.1; "
                                    "Máy phụ = AI Render Server trong mạng LAN (dự phòng).")
        self.render_mode.currentIndexChanged.connect(lambda *_: self._render_mode_changed())
        bt.addWidget(QLabel("Máy chạy AI"))
        bt.addWidget(self.render_mode)
        bt.addWidget(_btn("Làm mới", self.refresh, tip="Kiểm tra lại trạng thái các model (không tính phí)"))
        self.b_el = _btn("Cài đặt ElevenLabs…", self.el_settings)
        bt.addWidget(self.b_el)
        top.addLayout(bt, 0, 4, 2, 1)
        top.setColumnStretch(1, 1)
        top.setColumnStretch(3, 1)
        v.addLayout(top)

        # ---- kiểu giọng (engine có kiểu giọng, vd. V4): nút tròn — chọn nút = chọn đúng mục trong ô Giọng
        self.style_box = QGroupBox("Chọn một kiểu giọng")
        self.style_lay = QGridLayout(self.style_box)
        self.style_grp = QButtonGroup(self)
        self.style_grp.setExclusive(True)
        self.style_grp.idClicked.connect(lambda i: self.voice.setCurrentIndex(i))
        self.style_box.setVisible(False)
        v.addWidget(self.style_box)

        # ---- tham số (chỉ những gì engine thật sự hỗ trợ)
        self.params_box = QWidget()
        pf = QGridLayout(self.params_box)               # lưới 3 cột: cửa sổ hẹp vẫn không tràn
        pf.setContentsMargins(0, 0, 0, 0)
        pf.setHorizontalSpacing(12)
        self.p_seed = QSpinBox()
        self.p_seed.setRange(0, 2_000_000_000)
        self.p_seed.setSpecialValueText("tự động")
        self.p_seed.setToolTip("Seed (0 = tự động). Cùng seed + cùng lời = dùng lại bản cũ")
        self.p_speed = QDoubleSpinBox()
        self.p_speed.setRange(0.0, 1.25)
        self.p_speed.setSingleStep(0.05)
        self.p_speed.setSpecialValueText("mặc định")
        self.p_speed.setToolTip("Tốc độ do engine tạo (không kéo giãn file sau khi tạo) — 'mặc định' = theo giọng")
        self.p_stab, self.p_sim, self.p_style = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for w, val, tip in ((self.p_stab, 0.5, "stability"), (self.p_sim, 0.75, "similarity_boost"),
                            (self.p_style, 0.0, "style")):
            w.setRange(0.0, 1.0)
            w.setSingleStep(0.05)
            w.setValue(val)
            w.setToolTip(f"ElevenLabs voice_settings.{tip}")
        self.p_boost = QCheckBox("Speaker boost")
        self.p_boost.setChecked(True)
        self.p_lex = QCheckBox("Từ điển KLACUT")
        self.p_lex.setChecked(True)
        self.p_lex.setToolTip("Áp từ điển phát âm (KLACUT, Comfort, mã, size). Voice V2 / LoRA luôn áp sẵn bên trong.")
        self.p_trim = QCheckBox("Cắt lặng đầu")
        self.p_trim.setChecked(True)
        self.p_trim.setToolTip("Cắt khoảng lặng đầu/cuối có chừa đệm (Voice V2 / LoRA luôn cắt sẵn)")
        self._pw = {}
        cells = []
        for lab, w in (("Seed", self.p_seed), ("Tốc độ", self.p_speed), ("Ổn định", self.p_stab),
                       ("Giống giọng", self.p_sim), ("Phong cách", self.p_style)):
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(QLabel(lab))
            h.addWidget(w)
            self._pw[lab] = box
            cells.append(box)
        for w in (self.p_boost, self.p_lex, self.p_trim):
            self._pw[w.text()] = w
            cells.append(w)
        for i, w in enumerate(cells):
            pf.addWidget(w, i // 3, i % 3)
        pf.setColumnStretch(3, 1)
        v.addWidget(self.params_box)

        split = QSplitter(Qt.Orientation.Vertical)
        # ---- lời thoại + câu
        tw = QWidget()
        tv = QVBoxLayout(tw)
        tv.setContentsMargins(0, 0, 0, 0)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Nhập lời thoại… (bôi đen một đoạn để chỉ tạo đoạn đó)")
        self.text.textChanged.connect(self._text_changed)
        tv.addWidget(self.text, 1)
        info = QHBoxLayout()
        self.split_cb = QCheckBox("Chia câu (tạo / tạo lại riêng từng câu)")
        self.split_cb.setChecked(True)
        self.split_cb.toggled.connect(lambda *_: self._text_changed())
        info.addWidget(self.split_cb)
        self.count = QLabel("")
        self.count.setObjectName("hint")
        info.addWidget(self.count, 1)
        tv.addLayout(info)
        self.preview = QLabel("")
        self.preview.setObjectName("hint")
        self.preview.setWordWrap(True)
        tv.addWidget(self.preview)
        br = QHBoxLayout()
        self.b_gen = _btn("Tạo giọng", lambda: self.generate(False), True, "Tạo cả đoạn / đoạn đang bôi đen")
        self.b_regen = _btn("Tạo lại", lambda: self.generate(True), tip="Tạo bản mới (seed mới) — bản cũ vẫn giữ")
        self.b_play = _btn("Nghe thử", self.play_selected)
        self.b_save = _btn("Lưu âm thanh…", self.save_audio)
        self.b_add = _btn("Đưa vào Timeline", self.add_to_timeline, True, "Đặt tại đầu phát; Ctrl+Z để hoàn tác")
        for b in (self.b_gen, self.b_regen, self.b_play, self.b_save, self.b_add):
            br.addWidget(b)
        self.cap_cb = QCheckBox("Tự tạo phụ đề")
        self.cap_cb.setChecked(True)
        self.cap_cb.setToolTip("Khi đưa vào Timeline: tạo phụ đề đúng lời thoại, chạy theo giọng (kiểu phụ đề đang chọn "
                               "ở tab Phụ đề). Phụ đề cũ trong đoạn đó được thay; Ctrl+Z hoàn tác cả hai.")
        br.addWidget(self.cap_cb)
        br.addStretch(1)
        tv.addLayout(br)
        split.addWidget(tw)
        # ---- danh sách câu
        sw = QWidget()
        sv = QVBoxLayout(sw)
        sv.setContentsMargins(0, 0, 0, 0)
        self.sent = QTableWidget(0, 3)
        self.sent.setHorizontalHeaderLabels(["#", "Câu", "Bản đang chọn"])
        self.sent.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sent.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = self.sent.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.sent.verticalHeader().setVisible(False)
        self.sent.cellDoubleClicked.connect(lambda r, c: self.play_sentence(r))
        sv.addWidget(self.sent, 1)
        sr = QHBoxLayout()
        sr.addWidget(_btn("Tạo lại câu", self.regen_sentence, tip="Chỉ tạo lại câu đang chọn"))
        sr.addWidget(_btn("Nghe câu", lambda: self.play_sentence(self.sent.currentRow())))
        sr.addStretch(1)
        sv.addLayout(sr)
        split.addWidget(sw)
        # ---- các bản đã tạo
        kw = QWidget()
        kv = QVBoxLayout(kw)
        kv.setContentsMargins(0, 0, 0, 0)
        kv.addWidget(QLabel("Các bản đã tạo (lưu trong dự án)"))
        self.takes = QTableWidget(0, 6)
        self.takes.setHorizontalHeaderLabels(["★", "Lời", "Model / giọng", "Dài", "Tạo lúc", "Mã"])
        self.takes.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.takes.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        th = self.takes.horizontalHeader()
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3, 4, 5):
            th.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.takes.verticalHeader().setVisible(False)
        self.takes.cellDoubleClicked.connect(lambda r, c: self.play_selected())
        kv.addWidget(self.takes, 1)
        kr = QHBoxLayout()
        kr.addWidget(_btn("Chọn làm bản tốt nhất", self.mark_best))
        kr.addWidget(_btn("Ẩn bản", self.hide_take))
        kr.addStretch(1)
        kv.addLayout(kr)
        split.addWidget(kw)
        split.setSizes([300, 180, 220])
        v.addWidget(split, 1)
        foot = QHBoxLayout()
        self.prog = QProgressBar()
        self.prog.setRange(0, 0)
        self.prog.setVisible(False)
        self.prog.setFixedWidth(140)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        foot.addWidget(self.prog)
        foot.addWidget(self.state, 1)
        v.addLayout(foot)
        for eid, e in H.ENGINES.items():
            self.engine.addItem(e.name, eid)
        self.engine.setCurrentIndex(list(H.ENGINES).index(H.default_engine()))
        _fit_buttons(self)
        self._engine_changed()
        self.refresh()
        self.load_takes()

    # ------------------------------------------------------------------ tiện ích
    def _sess(self):
        return getattr(self.main, "sess", None)

    def _eid(self) -> str:
        return self.engine.currentData()

    def _bg(self, tag, fn):
        def work():
            try:
                self.bridge.done.emit(tag, fn(), None)
            except Exception as e:  # noqa: BLE001 — chuyển lỗi lên giao diện
                self.bridge.done.emit(tag, None, e)
        threading.Thread(target=work, daemon=True).start()

    def _set_busy(self, on: bool, msg: str = ""):
        self.busy = on
        self.prog.setVisible(on)
        for b in (self.b_gen, self.b_regen, self.b_add):
            b.setEnabled(not on)
        if msg:
            self.state.setText(msg)

    def _params(self) -> dict:
        eid = self._eid()
        p = {"lexicon": self.p_lex.isChecked(), "trim": self.p_trim.isChecked()}
        if self.p_seed.value():
            p["seed"] = int(self.p_seed.value())
        if eid == "lora120" and self.p_speed.value():
            p["speed"] = round(self.p_speed.value(), 2)
        if eid == "elevenlabs":
            p["model_id"] = self.model.currentData()
            vs = {"stability": self.p_stab.value(), "similarity_boost": self.p_sim.value(),
                  "use_speaker_boost": self.p_boost.isChecked()}
            if self.p_style.value():
                vs["style"] = self.p_style.value()
            if self.p_speed.value():
                vs["speed"] = round(self.p_speed.value(), 2)
            p["voice_settings"] = vs
        return p

    def _engine_changed(self):
        eid = self._eid()
        el = eid == "elevenlabs"
        show = {"Seed": eid in ("voice_v2", "voice_v3", "voice_v4", "elevenlabs"), "Tốc độ": eid in ("lora120", "elevenlabs"),
                "Ổn định": el, "Giống giọng": el, "Phong cách": el, "Speaker boost": el, "Từ điển KLACUT": el,
                "Cắt lặng đầu": el}
        for k, w in self._pw.items():
            w.setVisible(show.get(k, False))
        self.model.setVisible(el)
        self.model_lab.setVisible(el)
        self.b_el.setVisible(el)
        self._show_state()
        self.voice.clear()
        if el:
            self._load_el_lists()
        else:
            for vo in H.engine(eid).voices():
                self.voice.addItem(vo["name"], vo["id"])
        self._fill_styles(eid in STYLE_ENGINES)
        self._text_changed()

    def _fill_styles(self, on: bool):
        """Nút tròn kiểu giọng = các mục của ô Giọng (cùng nguồn H.engine().voices(), không có lựa chọn riêng)."""
        for b in self.style_grp.buttons():
            self.style_grp.removeButton(b)
            self.style_lay.removeWidget(b)
            b.deleteLater()
        self.style_box.setVisible(on)
        self.voice.setVisible(not on)
        self.voice_lab.setVisible(not on)
        if not on:
            return
        for i in range(self.voice.count()):
            b = QRadioButton(self.voice.itemText(i))
            self.style_grp.addButton(b, i)
            self.style_lay.addWidget(b, i // 3, i % 3)                 # 3 cột: vừa màn hình nhỏ
            b.setChecked(i == self.voice.currentIndex())

    def _show_state(self):
        eid = self._eid()
        st = self.statuses.get(eid)
        if not st:
            self.eng_state.setText("Đang kiểm tra…")
            return
        col = STATE_COLOR.get(st["state"], "#9aa0a6")
        where = H.engine(eid).where
        cloud = " · lời được xử lý trên cloud ElevenLabs" if eid == "elevenlabs" else ""
        self.eng_state.setText(f"<span style='color:{col}'>●</span> <b>{H.STATES[st['state']]}</b> · {where}{cloud}"
                               f"<br>{st.get('detail', '')}")

    def _render_mode_changed(self):
        from .. import voice_v2 as V2
        mode = self.render_mode.currentData()
        try:
            st = V2.set_mode(mode)
        except Exception as e:  # noqa: BLE001 — báo lỗi ghi cấu hình lên giao diện
            QMessageBox.warning(self, "Máy chạy AI", f"Không đổi được máy chạy AI: {e}")
            return
        self.state.setText(f"Máy chạy AI: {st['mode_name']} — {st['url']}")
        self.refresh()

    def refresh(self):
        self.statuses = {k: {"state": "loading", "detail": "Đang kiểm tra…"} for k in H.ENGINES}
        self._show_state()

        def work():
            return {k: e.status() for k, e in H.ENGINES.items()}
        self._bg("status", work)

    def _load_el_lists(self):
        if not self.statuses.get("elevenlabs", {}).get("state") == "ready":
            return
        el = H.ENGINES["elevenlabs"]
        self.state.setText("Đang lấy danh sách voice / model từ tài khoản ElevenLabs (không tính phí)…")
        self._bg("el_lists", lambda: {"voices": el.voices(), "models": el.models(), "check": el.check()})

    def _text_changed(self):
        t = self._target_text()
        self.sentences = H.split_sentences(t) if self.split_cb.isChecked() else ([t.strip()] if t.strip() else [])
        n = len(t)
        self.count.setText(f"{n} ký tự · {len(self.sentences)} câu" if t.strip() else "")
        if self._eid() == "elevenlabs" and self.p_lex.isChecked() and t.strip():
            try:
                self.preview.setText("Chữ gửi engine: " + H.text_for("elevenlabs", t, True))
            except Exception as e:
                self.preview.setText(f"Từ điển lỗi: {e}")
        else:
            self.preview.setText("")
        self._cost()
        self._fill_sentences()

    def _cost(self):
        if self._eid() != "elevenlabs":
            return
        t = " ".join(self.sentences)
        if not t:
            return
        try:
            est = H.ENGINES["elevenlabs"].estimate(H.text_for("elevenlabs", t, self.p_lex.isChecked()),
                                                   self.model.currentData())
        except Exception:
            return
        parts = [f"{est['chars']} ký tự"]
        if est.get("charged_chars") is not None:
            parts.append(f"≈ {est['charged_chars']} ký tự bị trừ (hệ số {est['multiplier']})")
        if est.get("remaining") is not None:
            parts.append(f"còn {est['remaining']:,} ký tự")
        self.count.setText(" · ".join(parts) + f" · {len(self.sentences)} câu")

    def _target_text(self) -> str:
        c = self.text.textCursor()
        return c.selectedText().replace(" ", "\n") if c.hasSelection() else self.text.toPlainText()

    def _takes(self) -> list[dict]:
        s = self._sess()
        if s is None:
            return []
        try:
            return s.execute("tts_takes")["takes"]
        except Exception:
            return []

    def _slot_take(self, takes, idx) -> dict | None:
        cand = [t for t in takes if self.group and t.get("group") == self.group and t.get("index") == idx]
        best = [t for t in cand if t.get("best")]
        return (best or cand or [None])[0]

    def _fill_sentences(self, takes=None):
        takes = takes if takes is not None else self._takes()
        self.sent.setRowCount(0)
        for i, s in enumerate(self.sentences):
            r = self.sent.rowCount()
            self.sent.insertRow(r)
            t = self._slot_take(takes, i)
            vals = [str(i + 1), s, (f"{'★ ' if t.get('best') else ''}{t['id']} · {t.get('seconds') or 0:.2f}s"
                                    if t else "chưa tạo")]
            for c, val in enumerate(vals):
                self.sent.setItem(r, c, QTableWidgetItem(val))

    def load_takes(self):
        takes = self._takes()
        self.takes.clearSelection()
        self.takes.setRowCount(0)
        for t in takes:
            r = self.takes.rowCount()
            self.takes.insertRow(r)
            vals = ["★" if t.get("best") else "", t["text"], f"{t['engine']} / {t.get('voice') or '—'}",
                    f"{t.get('seconds') or 0:.2f}s", (t.get("created") or "")[11:19], t["id"]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if not t.get("exists", True):
                    it.setForeground(Qt.GlobalColor.red)
                    it.setToolTip("Thiếu file âm thanh")
                self.takes.setItem(r, c, it)
        self._fill_sentences(takes)

    def _sel_take(self) -> dict | None:
        r = self.takes.currentRow()
        if r < 0:
            return None
        tid = self.takes.item(r, 5).text()
        return next((t for t in self._takes() if t["id"] == tid), None)

    # ------------------------------------------------------------------ tạo giọng
    def _paid_task(self, texts: list[str]):
        """Mốc 5: thông tin cho hộp thoại duyệt chi phí chung (hiện trước khi gửi, Hủy = không gửi)."""
        from ..ai_hub import cost
        el = H.ENGINES["elevenlabs"]
        sent = [H.text_for("elevenlabs", t, self.p_lex.isChecked()) for t in texts]
        est = el.estimate(" ".join(sent), self.model.currentData())
        n = sum(len(x) for x in sent)
        extra = f" · hạn mức còn {est['remaining']:,} ký tự" if est.get("remaining") is not None else ""
        return cost.PaidTask("elevenlabs", self.model.currentData() or "?", "Tạo giọng đọc ElevenLabs",
                             f"{len(sent)} câu lời thoại ({n} ký tự), voice {self.voice.currentText()} — chỉ gửi chữ",
                             f"{n} ký tự{extra}",
                             estimate=(f"≈ {est['charged_chars']:,} ký tự (credit) trừ vào gói (hệ số {est['multiplier']})"
                                       if est.get("charged_chars") is not None else None),
                             warning=None if est.get("charged_chars") is not None else
                             "Chưa có hệ số tính phí của model — bấm Kiểm tra kết nối để tải",
                             max_requests=len(sent))

    def _check_ready(self) -> bool:
        if self._sess() is None:
            QMessageBox.information(self, "TTS", "Mở hoặc tạo dự án trước — các bản âm thanh được lưu trong dự án.")
            return False
        st = self.statuses.get(self._eid(), {})
        if st.get("state") not in ("ready",):
            QMessageBox.information(self, "TTS", f"{H.engine(self._eid()).name}: {H.STATES.get(st.get('state'), '?')} — "
                                                 f"{st.get('detail', '')}")
            return False
        if self._eid() != "voice_v2" and not self.voice.currentData():
            QMessageBox.information(self, "TTS", "Chọn giọng trước.")
            return False
        return True

    def generate(self, regen: bool, only: list[int] | None = None):
        if self.busy or not self._check_ready():
            return
        texts = self.sentences
        if not texts:
            return
        if not self.group or only is None:
            self.group = "g" + time.strftime("%Y%m%d%H%M%S")
        idxs = only if only is not None else list(range(len(texts)))
        eid, voice, params = self._eid(), self.voice.currentData(), self._params()
        task = None
        if eid == "elevenlabs":
            task = self._paid_task([texts[i] for i in idxs])
            params["confirm_paid"] = True
        s = self._sess()
        group = self.group

        def work():
            import contextlib
            from ..ai_hub import cost
            with (cost.ensure(task) if task is not None else contextlib.nullcontext()):
                return _gen()

        def _gen():
            out = []
            for k, i in enumerate(idxs):
                self.bridge.progress.emit(f"Đang tạo câu {k + 1}/{len(idxs)} ({H.engine(eid).name})…")
                out.append(s.execute("tts_generate", {"engine": eid, "text": texts[i], "voice": voice,
                                                      "params": dict(params), "regen": regen, "group": group,
                                                      "index": i}, actor="user"))
            return out
        self._set_busy(True, "Đang tạo giọng…")
        self._bg("gen", work)

    def regen_sentence(self):
        r = self.sent.currentRow()
        if r >= 0:
            self.generate(True, only=[r])

    def _done(self, tag, res, err):
        if tag == "status":
            if res:
                self.statuses = res
            self._show_state()
            if self._eid() == "elevenlabs" and self.voice.count() == 0:
                self._load_el_lists()
            return
        if tag == "el_lists":
            if err:
                self.state.setText(f"ElevenLabs: {err}")
                return
            self.voice.clear()
            for vo in res["voices"]:
                self.voice.addItem(f"{vo['name']} ({vo.get('category') or ''})", vo["id"])
            self.model.clear()
            for m in res["models"]:
                self.model.addItem(m["name"], m["id"])
            self.statuses["elevenlabs"] = res["check"]
            self._show_state()
            self.state.setText(f"ElevenLabs: {len(res['voices'])} voice, {len(res['models'])} model (theo tài khoản)")
            return
        if tag == "gen":
            self._set_busy(False)
            if err:
                self.state.setText(f"<span style='color:#d64545'>Lỗi: {err}</span>")
                QMessageBox.warning(self, "TTS", str(err))
            else:
                new = sum(1 for r in res if not r["reused"])
                tot = sum(float(r["take"].get("seconds") or 0) for r in res)
                self.state.setText(f"Xong {len(res)} câu ({new} bản mới, {len(res) - new} dùng lại) · tổng {tot:.2f}s")
                if len(res) == 1:
                    self._play(res[0]["take"])
            if hasattr(self.main, "reload"):
                self.main.reload()
            self.load_takes()
            return
        if tag == "place":
            self._set_busy(False)
            if err:
                QMessageBox.warning(self, "TTS", str(err))
                self.state.setText(f"Lỗi: {err}")
            else:
                cap = res.get("captions")
                extra = (f" + {cap['items']} dòng phụ đề ({'căn theo giọng' if 'whisper' in cap['timing'] else 'chia đều'})"
                         if cap and cap.get("items") else "")
                self.state.setText(f"Đã đưa {len(res['clips'])} bản lên {res['track']} "
                                   f"({res['start']:.2f}–{res['end']:.2f}s){extra} — Ctrl+Z để hoàn tác")
            if hasattr(self.main, "reload"):
                self.main.reload()
            if not err and (res.get("captions") or {}).get("ai_pending") and hasattr(self.main, "_ai_cards_bg"):
                self.main._ai_cards_bg()          # chữ 2 tầng: AI chia thẻ ở nền

    # ------------------------------------------------------------------ nghe / chọn / lưu / timeline
    def _path(self, t: dict) -> Path:
        p = Path(t["path"])
        return p if p.is_absolute() else self._sess().dir / p

    def _play(self, t: dict | None):
        if not t:
            return
        url = QUrl.fromLocalFile(str(self._path(t)))
        if self.player:
            self.player.stop()
            self.player.setSource(url)
            self.player.play()
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(url)
        self.state.setText(f"Đang phát {t['id']} · {t.get('seconds') or 0:.2f}s")

    def play_selected(self):
        t = self._sel_take()
        if t is None:
            takes = self._takes()
            t = takes[0] if takes else None
        self._play(t)

    def play_sentence(self, row):
        if row >= 0:
            self._play(self._slot_take(self._takes(), row))

    def mark_best(self):
        t = self._sel_take()
        if t:
            self._sess().execute("tts_take_set", {"take": t["id"], "best": True}, actor="user")
            self.load_takes()

    def hide_take(self):
        t = self._sel_take()
        if t:
            self._sess().execute("tts_take_set", {"take": t["id"], "hidden": True}, actor="user")
            self.load_takes()

    def save_audio(self):
        t = self._sel_take() or (self._takes() or [None])[0]
        if not t:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Lưu âm thanh", f"{t['id']}.wav", "WAV (*.wav);;MP3 (*.mp3)")
        if not f:
            return
        src = self._path(t)
        try:
            if f.lower().endswith(".mp3"):
                from ..util import find_binary
                subprocess.run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", str(src), "-c:a", "libmp3lame",
                                "-b:a", "192k", f], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                shutil.copy2(src, f)
            self.state.setText(f"Đã lưu {f}")
        except Exception as e:
            QMessageBox.warning(self, "Lưu âm thanh", str(e))

    def add_to_timeline(self):
        s = self._sess()
        if s is None or self.busy:
            return
        takes = self._takes()
        rows = sorted({i.row() for i in self.takes.selectedIndexes()})
        if rows:                                   # bản chọn trong danh sách (theo thứ tự đang hiện)
            ids = [self.takes.item(r, 5).text() for r in rows]
        else:
            slots = [self._slot_take(takes, i) for i in range(len(self.sentences))]
            if not slots or any(x is None for x in slots):
                QMessageBox.information(self, "TTS", "Còn câu chưa tạo giọng — bấm Tạo giọng trước "
                                                     "(hoặc chọn 1 bản trong danh sách các bản đã tạo).")
                return
            ids = [x["id"] for x in slots]
        tl = getattr(self.main, "timeline", None)
        start = round(float(getattr(tl, "playhead", 0.0) or 0.0), 3)
        self._set_busy(True, "Đang đưa vào Timeline…")
        caps = bool(self.cap_cb.isChecked()) if hasattr(self, "cap_cb") else True
        if caps:
            self._set_busy(True, "Đang đưa vào Timeline + tạo phụ đề theo giọng…")
        self._bg("place", lambda: s.execute("tts_take_place", {"takes": ids, "start": start, "captions": caps},
                                            actor="user"))

    def el_settings(self):
        ElevenLabsSettings(self).exec()
        H.ENGINES["elevenlabs"]._cache.pop("check", None)
        self.refresh()

    def closeEvent(self, ev):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(ev)
