"""Điều khiển xem trước thời gian thực trong cửa sổ chính (không chặn giao diện) — V3.

- Mỗi lần timeline đổi (gộp các lần sửa sát nhau trong 0,15 s): lập lại kế hoạch đoạn; Engine HỦY việc của phiên bản
  cũ không còn cần, chỉ dựng các đoạn có khóa mới (bộ đệm theo nội dung).
- Đầu phát / Play / tua -> đoạn quanh đầu phát được dựng trước; bấm Play phát ngay khi đoạn tại đầu phát + tiếng sẵn
  sàng (tiếng chưa xong thì dựng nhanh tiếng 8 s quanh đó), phần sau nối dần.
- Kết quả gắn mã phiên bản (rev): giao diện không bao giờ dùng bản của phiên bản cũ như bản mới.
- Việc nặng ở luồng nền; kết quả về luồng giao diện qua Signal."""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .. import preview as PV
from .. import project as P
from ..util import home_dir

PREFS = "ui_prefs.json"


def load_quality() -> str:
    f = home_dir() / PREFS
    try:
        q = json.loads(f.read_text(encoding="utf-8")).get("preview_quality", "vua")
    except (OSError, ValueError):
        q = "vua"
    return q if q in PV.QUALITY else "vua"


def save_quality(q: str) -> None:
    f = home_dir() / PREFS
    try:
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        data = {}
    data["preview_quality"] = q
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def cache_dir_for(project_dir: str | Path) -> Path:
    h = hashlib.sha256(str(Path(project_dir).resolve()).lower().encode()).hexdigest()[:16]
    return home_dir() / "cache" / "preview" / h


class PreviewController(QObject):
    progress = Signal(int, int, bool)        # đã xong, tổng, đang chờ để phát
    ready = Signal(dict, bool)               # file phát được (đầy đủ hoặc một đoạn liền), phát ngay?
    failed = Signal(str)
    _evt = Signal(dict)
    _win = Signal(int, object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.quality = load_quality()
        self.cache: Path | None = None
        self.engine: PV.Engine | None = None
        self.proj: dict | None = None
        self.rev = -1
        self.plan_rev = -1
        self.plan: dict | None = None
        self.current: dict | None = None      # bản ĐẦY ĐỦ khớp phiên bản hiện tại
        self.enabled = True
        self._wait_t: float | None = None     # đang chờ để phát từ giây này
        self._win_job = 0
        self._win_busy = False
        self._win_again = False
        self.timing: dict = {}                # mốc thời gian để đo (giây)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._apply)
        self._evt.connect(self._on_event)
        self._win.connect(self._on_window)

    # ------------------------------------------------------------ dự án / phiên bản
    def set_project_dir(self, d: str | Path | None) -> None:
        self.cancel()
        if self.engine is not None:
            self.engine.shutdown()
            self.engine = None
        self.cache = cache_dir_for(d) if d else None
        self.current, self.proj, self.plan = None, None, None
        self.rev = self.plan_rev = -1
        self._wait_t = None

    def _eng(self) -> PV.Engine | None:
        if self.engine is None and self.cache is not None:
            self.engine = PV.Engine(self.cache, on_event=self._evt.emit)
        return self.engine

    def update(self, proj: dict) -> None:
        """Gọi sau mỗi lần nạp lại dự án."""
        if proj.get("revision") == self.rev and self.proj is not None:
            return
        self.proj = P.deep(proj)
        self.rev = proj.get("revision", -1)
        if self.current and self.current.get("rev") != self.rev:
            self.current = None
        if self.enabled and any(t["clips"] for t in self.proj["tracks"]):
            self._timer.start()

    def _apply(self) -> None:
        eng = self._eng()
        if eng is None or self.proj is None:
            return
        t0 = time.time()
        self.plan = eng.set_project(self.proj, self.quality)
        self.plan_rev = self.rev
        self.timing["plan_s"] = round(time.time() - t0, 4)
        self._emit_progress()
        self._try_window()
        self._check_full()

    def _ensure_plan(self) -> bool:
        """Kế hoạch phải khớp phiên bản hiện tại trước khi dùng (áp ngay, không chờ hẹn giờ)."""
        if not self.enabled or self.proj is None:
            return False
        if self.plan_rev != self.rev or self.plan is None:
            self._timer.stop()
            self._apply()
        return self.plan is not None

    def set_quality(self, q: str) -> None:
        if q not in PV.QUALITY or q == self.quality:
            return
        self.quality = q
        save_quality(q)
        self.current = None
        if self.proj is not None:
            self.plan_rev = -1
            self._timer.start()

    # ------------------------------------------------------------ trạng thái
    def is_current(self) -> bool:
        return bool(self.current and self.current.get("rev") == self.rev and Path(self.current["path"]).exists())

    def busy(self) -> bool:
        if self.engine is None or self.plan is None:
            return False
        n, tot = self.engine.ready(self.plan)
        # còn đoạn chưa xong, kế hoạch chưa khớp phiên bản, hoặc đã đủ đoạn nhưng chưa ghép xong bản đầy đủ
        return n < tot or self.plan_rev != self.rev or (not self.is_current() and not self.engine.failed)

    def stats(self) -> dict:
        return dict(self.engine.stats) if self.engine is not None else {}

    def cancel(self) -> None:
        self._timer.stop()
        self._wait_t = None
        if self.engine is not None:
            self.engine.set_urgent(False)

    def cancel_play(self) -> None:
        """Người dùng bấm dừng khi đang chờ phát: thôi ưu tiên, các đoạn còn lại dựng bình thường."""
        self._wait_t = None
        if self.engine is not None:
            self.engine.set_urgent(False)

    def shutdown(self) -> None:
        self.cancel()
        if self.engine is not None:
            self.engine.shutdown()

    def focus(self, t: float) -> None:
        if self.engine is not None:
            self.engine.set_focus(t)

    # ------------------------------------------------------------ phát
    def request_play(self, t: float) -> None:
        """Muốn phát (hoặc phát tiếp) từ giây t với phiên bản HIỆN TẠI: dựng ưu tiên quanh t, có là phát."""
        if not self._ensure_plan():
            return
        self._wait_t = float(t)
        self.timing["request_t"] = time.time()
        eng = self.engine
        eng.set_focus(t)
        eng.request_quick_audio(t)
        eng.set_urgent(True)
        self._try_window()

    def rebuild_now(self, play: bool = False, t: float = 0.0) -> None:
        if not self._ensure_plan():
            return
        if self.engine is not None:
            with self.engine.cv:
                self.engine.failed.clear()
                self.engine.cv.notify_all()
        if play:
            self.request_play(t)
        else:
            self._check_full()

    def _try_window(self) -> None:
        if self._wait_t is None or self.engine is None or self.plan is None:
            return
        if self._win_busy:
            self._win_again = True
            return
        self._win_busy = True
        self._win_job += 1
        job, t, pl, rev, eng = self._win_job, self._wait_t, self.plan, self.plan_rev, self.engine

        def work():
            try:
                r = eng.window(t, pl)
                if r is not None:
                    r["rev"], r["quality"] = rev, pl["quality"]
                self._win.emit(job, r, True)
            except Exception as e:  # lỗi ghép file: báo lên giao diện
                self._win.emit(job, {"error": str(e)}, True)
        threading.Thread(target=work, daemon=True, name="klacut-pv-window").start()

    def _check_full(self) -> None:
        if self.engine is None or self.plan is None or self.is_current():
            return
        n, tot = self.engine.ready(self.plan)
        if n < tot:
            return
        pl, rev, eng = self.plan, self.plan_rev, self.engine

        def work():
            try:
                r = eng.full(pl)
                if r is not None:
                    r["rev"], r["quality"] = rev, pl["quality"]
                self._win.emit(-1, r, False)
            except Exception as e:
                self._win.emit(-1, {"error": str(e)}, False)
        threading.Thread(target=work, daemon=True, name="klacut-pv-full").start()

    def _on_window(self, job: int, res, play_now: bool) -> None:
        if job >= 0:
            self._win_busy = False
        if res and res.get("error"):
            print(f"[klacut] xem trước: {res['error']}", file=sys.stderr)
            self.failed.emit(res["error"])
            return
        if job >= 0 and self._win_again:
            self._win_again = False
            if res is None:
                self._try_window()
                return
        if res is None:
            return
        if res.get("rev") != self.rev:
            return                                # kết quả của phiên bản cũ: bỏ, không bao giờ dùng như bản mới
        if res.get("full"):
            self.current = res
            if self.cache is not None and self.plan is not None:
                keep = {Path(res["path"]).name} | {f"{s['key']}.mp4" for s in self.plan["segments"]} | {
                    f"{self.plan['audio_key']}.m4a"}
                try:
                    PV.prune(self.cache, keep=keep)
                except OSError as e:
                    print(f"[klacut] dọn bộ đệm xem trước: {e}", file=sys.stderr)
        if job >= 0:
            if self._wait_t is None:
                return
            self.timing["window_ready_s"] = round(time.time() - self.timing.get("request_t", time.time()), 3)
            self._wait_t = None
            if self.engine is not None:
                self.engine.set_urgent(False)          # đã phát được: các đoạn còn lại dựng tiếp
            self.ready.emit(res, True)
        else:
            self.ready.emit(res, False)

    def _on_event(self, ev: dict) -> None:
        if self.plan is None or ev.get("plan_key") != self.plan["key"]:
            return                                # sự kiện của kế hoạch cũ
        if ev.get("error"):
            self.cancel_play()
            self.failed.emit(ev["error"])
        self._emit_progress()
        if self._wait_t is not None:
            self._try_window()
        self._check_full()

    def _emit_progress(self) -> None:
        if self.engine is None or self.plan is None:
            return
        n, tot = self.engine.ready(self.plan)
        self.progress.emit(n, tot, self._wait_t is not None)
