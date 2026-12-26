"""Cửa sổ "KLACUT Voice V2 – Fine-tune" (mở từ Voice Studio): nhập lời thoại -> tạo giọng trên máy phụ -> nghe thử ->
tạo lại (seed mới) -> đưa vào Timeline tại đầu phát. Không đổi giọng mặc định, không đụng LoRA 120 / TTS cũ."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAVE_MM = True
except Exception:                       # thiếu QtMultimedia -> mở bằng trình phát mặc định
    HAVE_MM = False

from .audio_device import ensure_default, follow_default
from .. import voice_v2 as V2
from ..util import home_dir


class _Bridge(QObject):
    done = Signal(object, object)
    progress = Signal(str)


def find_main_window(w):
    """Cửa sổ KLACUT chính (có Session + timeline) để đưa clip vào; None nếu Voice Studio mở độc lập."""
    while w is not None:
        if all(hasattr(w, a) for a in ("sess", "timeline", "run_async", "reload")):
            return w
        w = w.parent()
    from PySide6.QtWidgets import QApplication
    for t in QApplication.topLevelWidgets():
        if all(hasattr(t, a) for a in ("sess", "timeline", "run_async", "reload")):
            return t
    return None


class VoiceV2Dialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(V2.NAME)
        self.resize(720, 460)
        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)
        self.bridge.progress.connect(lambda s: self.state.setText(s))
        self.busy = False
        self.cur: dict | None = None            # bản vừa tạo: {"path", "meta"}
        self.player = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio)
        v = QVBoxLayout(self)
        head = QLabel(f"<b>{V2.NAME}</b> — VoxCPM2 + LoRA fine-tune (bước 126) + câu tham chiếu s0522, chạy qua AI "
                      "Render Server (máy này hoặc máy phụ). Từ điển phát âm (KLACUT, Comfort, mã, size) áp tự động.")
        head.setWordWrap(True)
        v.addWidget(head)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("Máy chạy AI"))
        self.render_mode = QComboBox()
        for k, n in V2.MODES.items():
            self.render_mode.addItem(n, k)
        self.render_mode.setCurrentIndex(max(0, self.render_mode.findData(V2.settings()["mode"])))
        self.render_mode.currentIndexChanged.connect(lambda *_: self._mode_changed())
        mrow.addWidget(self.render_mode)
        mrow.addStretch(1)
        v.addLayout(mrow)
        self.server = QLabel("Máy render: chưa kiểm tra")
        self.server.setObjectName("hint")
        self.server.setWordWrap(True)
        v.addWidget(self.server)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Nhập lời thoại (tối đa 1000 ký tự)…")
        self.text.textChanged.connect(self._text_changed)
        v.addWidget(self.text, 1)
        self.tts_view = QLabel("")
        self.tts_view.setObjectName("hint")
        self.tts_view.setWordWrap(True)
        v.addWidget(self.tts_view)
        row = QHBoxLayout()
        self.b_gen = self._btn("Tạo giọng", lambda: self.generate(False), True)
        self.b_regen = self._btn("Tạo lại (seed mới)", lambda: self.generate(True))
        self.b_play = self._btn("Nghe thử", self.play)
        self.b_add = self._btn("Đưa vào Timeline", self.add_to_timeline)
        self.b_check = self._btn("Kiểm tra máy render", self.check)
        for b in (self.b_gen, self.b_regen, self.b_play, self.b_add):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_check)
        v.addLayout(row)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        v.addWidget(self.state)
        self._sync()
        self.check()

    @staticmethod
    def _btn(text, fn, primary=False):
        b = QPushButton(text)
        if primary:
            b.setObjectName("primary")
        b.clicked.connect(lambda checked=False: fn())
        return b

    # ------------------------------------------------------------------ trạng thái
    def _main(self):
        m = find_main_window(self.parent())
        return m if m is not None and getattr(m, "sess", None) is not None else None

    def _out_dir(self) -> Path:
        m = self._main()
        return (m.sess.assets / "voice_v2") if m else (home_dir() / "voice_v2_cache")

    def _sync(self):
        has_text = bool(self.text.toPlainText().strip())
        same = bool(self.cur) and self.cur["meta"]["text"] == self.text.toPlainText().strip()
        self.b_gen.setEnabled(not self.busy and has_text)
        self.b_regen.setEnabled(not self.busy and has_text)
        self.b_play.setEnabled(bool(self.cur))
        self.b_add.setEnabled(not self.busy and same and self._main() is not None)
        self.b_add.setToolTip("" if self._main() else "Mở dự án trong KLACUT để đưa vào Timeline")

    def _text_changed(self):
        t = self.text.toPlainText().strip()
        try:
            self.tts_view.setText(("Chữ gửi engine (sau từ điển): " + V2.to_tts(t)[0]) if t else "")
        except Exception as e:
            self.tts_view.setText(f"Từ điển phát âm lỗi: {e}")
        self._sync()

    def _mode_changed(self):
        try:
            V2.set_mode(self.render_mode.currentData())
        except Exception as e:  # noqa: BLE001 — báo lỗi ghi cấu hình lên giao diện
            QMessageBox.warning(self, V2.NAME, f"Không đổi được máy chạy AI: {e}")
            return
        self.check()

    def check(self):
        st = V2.settings()
        self.server.setText(f"{st['mode_name']}: đang kiểm tra {st['url']}…")
        self._run(V2.status, kind="status")

    # ------------------------------------------------------------------ chạy nền
    def _run(self, fn, kind):
        def work():
            try:
                self.bridge.done.emit((kind, fn()), None)
            except Exception as e:
                self.bridge.done.emit((kind, None), e)
        threading.Thread(target=work, daemon=True).start()

    def generate(self, new_seed: bool):
        text = self.text.toPlainText().strip()
        if not text or self.busy:
            return
        seed = None
        if not new_seed and self.cur and self.cur["meta"]["text"] == text:
            seed = self.cur["meta"]["seed"]          # cùng lời: Tạo giọng = lấy lại bản cũ (cache)
        if seed is None:
            seed = V2.new_seed()
        self.busy = True
        self._sync()
        self.state.setText(f"Đang tạo giọng trên {V2.where()}… (lần đầu nạp model ~15–40 giây)")
        out = self._out_dir()
        self._run(lambda: V2.synthesize(text, out, seed=seed, progress=self.bridge.progress.emit), kind="tts")

    def _done(self, res, err):
        kind, val = res
        if kind == "status":
            who = (val or {}).get("mode_name") or V2.settings()["mode_name"]
            if err or not val.get("ok"):
                self.server.setText(f"{who}: CHƯA SẴN SÀNG — {err or val.get('error')}")
            else:
                eng = (val["health"].get("tts_engine") or {})
                loaded = "đã nạp" if eng.get("running") else "chưa nạp (tự nạp khi tạo)"
                self.server.setText(f"{who}: sẵn sàng — {eng.get('name')} · LoRA {str(eng.get('lora_sha256'))[:8]}"
                                    f" · tham chiếu {eng.get('ref')} · model {loaded}")
            return
        self.busy = False
        if err:
            self.state.setText(f"Lỗi: {err}")
            QMessageBox.warning(self, V2.NAME, str(err))
        else:
            self.cur = val
            m = val["meta"]
            tr = m.get("trim") or {}
            cut = f" · đã cắt lặng đầu {tr.get('start_s', 0):.2f}s" if tr.get("trimmed") else ""
            self.state.setText(f"Xong: {m.get('seconds') or 0:.2f}s · seed {m['seed']}"
                               f"{' · dùng lại bản đã tạo' if val.get('cached') else ''}{cut}")
            self.play()
        self._sync()

    # ------------------------------------------------------------------ nghe / timeline
    def play(self):
        if not self.cur:
            return
        url = QUrl.fromLocalFile(str(self.cur["path"]))
        if self.player:
            self.player.stop()
            self.player.setSource(url)
            self.player.play()
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(url)

    def add_to_timeline(self):
        m = self._main()
        if not m or not self.cur:
            return
        meta = self.cur["meta"]
        args = {"text": meta["text"], "seed": meta["seed"], "file": str(self.cur["path"]),
                "start": round(float(m.timeline.playhead), 3)}
        self.state.setText("Đang đưa vào Timeline…")

        def cb(r, e):
            if e:
                QMessageBox.warning(self, V2.NAME, str(e))
                self.state.setText(f"Lỗi: {e}")
            else:
                self.state.setText(f"Đã đặt lên {r['track']} tại {r['start']:.2f}s – {r['end']:.2f}s "
                                   "(Ctrl+Z để hoàn tác)")
            m.reload()
        m.run_async(lambda: m.sess.execute("voice_v2_add", args, actor="user"), cb)

    def closeEvent(self, ev):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())         # nhả file để có thể xóa / ghi lại
        super().closeEvent(ev)
