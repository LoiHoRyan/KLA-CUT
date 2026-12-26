"""Bộ đệm ảnh thu nhỏ + dạng sóng cho giao diện; tạo ở luồng nền, đổi sang QPixmap ở luồng giao diện."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QPixmap

N_WORKERS = 2            # trước: mỗi file 1 luồng không giới hạn -> dự án nhiều video dài làm CPU đầy, giao diện giật


class MediaCache(QObject):
    updated = Signal()
    _done = Signal()

    def __init__(self):
        super().__init__()
        self._paths: dict[str, list] = {}
        self._pix: dict[str, list] = {}
        self._waves: dict[str, object] = {}
        self._busy: set[str] = set()
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._jobs: list[tuple[int, int, str, object]] = []     # (ưu tiên, thứ tự, khóa, hàm)
        self._seq = 0
        self._workers: list[threading.Thread] = []
        # gộp nhiều lần "xong" liên tiếp thành 1 lần vẽ lại (mỗi 250 ms)
        self._emit_timer = QTimer(self)
        self._emit_timer.setSingleShot(True)
        self._emit_timer.setInterval(250)
        self._emit_timer.timeout.connect(self.updated.emit)
        self._done.connect(self._schedule_emit)

    def _schedule_emit(self) -> None:
        if not self._emit_timer.isActive():
            self._emit_timer.start()

    def _worker(self) -> None:
        while True:
            with self._cv:
                while not self._jobs:
                    self._cv.wait()
                self._jobs.sort()
                _pri, _n, _key, fn = self._jobs.pop(0)
            try:
                fn()
            except Exception as e:                       # 1 file lỗi không làm dừng hàng đợi
                print(f"[KLACUT] media cache: {e}")
            self._done.emit()

    def _spawn(self, key: str, fn) -> None:
        """Xếp việc nền: ảnh thu nhỏ (t:) trước dạng sóng (w:); tối đa N_WORKERS việc chạy cùng lúc, ưu tiên thấp."""
        with self._cv:
            if key in self._busy:
                return
            self._busy.add(key)
            self._seq += 1
            self._jobs.append((0 if key.startswith("t:") else 1, self._seq, key, fn))
            if len(self._workers) < N_WORKERS:
                th = threading.Thread(target=self._worker, daemon=True, name=f"klacut-bg-cache{len(self._workers)}")
                self._workers.append(th)
                th.start()
            self._cv.notify()

    def thumbs_for(self, m: dict):
        path = m.get("path")
        if not path:
            return None
        if path in self._pix:
            return self._pix[path]
        if path in self._paths:
            pms = [QPixmap(str(f)) for f in self._paths[path]]
            pms = [x for x in pms if not x.isNull()]
            self._pix[path] = pms
            return pms

        def gen():
            from ..thumbs import strip
            self._paths[path] = strip(path, float(m.get("duration") or 1.0), m.get("kind", "video"))
        self._spawn("t:" + path, gen)
        return None

    def first_thumb(self, m: dict):
        pms = self.thumbs_for(m)
        if pms:
            return pms[min(len(pms) - 1, len(pms) // 3)]
        return None

    def wave_for(self, m: dict):
        path = m.get("path")
        if not path or not m.get("has_audio"):
            return None
        if path in self._waves:
            return self._waves[path]

        def gen():
            from ..thumbs import waveform
            self._waves[path] = waveform(path)
        self._spawn("w:" + path, gen)
        return None
