"""Tách / gắn panel kiểu Premiere: kéo thanh tiêu đề panel RA NGOÀI cửa sổ chính -> panel thành cửa sổ riêng
(kéo sang màn hình thứ 2); kéo thanh tiêu đề của cửa sổ riêng THẢ VÀO cửa sổ chính -> gắn lại đúng chỗ cũ.
Đóng cửa sổ riêng / nhấp đúp thanh tiêu đề cũng gắn lại. Vị trí cửa sổ riêng được nhớ (layout.json, không đụng config).

Không đổi cấu trúc cũ: panel vẫn là các card trong QSplitter; khi tách, chỗ cũ giữ 1 widget giữ chỗ ẨN (không chiếm
chỗ) nên chỉ số splitter / tỉ lệ không gian làm việc vẫn đúng."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QGuiApplication, QShortcut
from PySide6.QtWidgets import QFrame, QLabel, QSplitter, QVBoxLayout, QWidget

DRAG_PX = 14


class _Ghost(QLabel):
    """Nhãn mờ đi theo con trỏ khi kéo panel đang gắn."""

    def __init__(self, text: str):
        super().__init__(f"  ⧉  {text}  ")
        self.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setStyleSheet("background:#2563EB; color:white; font-weight:600; padding:6px 10px; border-radius:6px;")
        self.setWindowOpacity(0.85)


class _DropHint(QFrame):
    """Khung xanh phủ lên cửa sổ chính: thả vào đây để gắn lại."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background: rgba(37,99,235,40); border: 3px solid #3B82F6; border-radius: 8px;")
        lab = QLabel("Thả vào đây để GẮN LẠI panel", self)
        lab.setStyleSheet("background:#2563EB; color:white; font-weight:700; padding:8px 14px; border-radius:6px;")
        self.lab = lab
        self.hide()

    def show_over(self, r: QRect) -> None:
        self.setGeometry(r)
        self.lab.adjustSize()
        self.lab.move((r.width() - self.lab.width()) // 2, (r.height() - self.lab.height()) // 2)
        self.raise_()
        self.show()


class FloatWindow(QWidget):
    """Cửa sổ riêng chứa 1 panel đã tách (đi theo cửa sổ chính, phím tắt dùng chung)."""
    closing = Signal()

    def __init__(self, main: QWidget, title: str):
        super().__init__(main, Qt.WindowType.Window)
        self.main = main
        self.setWindowTitle(f"{title} — KLACUT")
        self.setWindowIcon(main.windowIcon())
        self.setObjectName("appBg")
        self.setStyleSheet(main.styleSheet())
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        self.lay = v
        self._docking = False
        for a in main.actions():                       # phím tắt menu (Ctrl+…) chạy cả khi cửa sổ riêng đang chọn
            if not a.shortcut().isEmpty():
                self.addAction(a)
        for sc in main.findChildren(QShortcut):        # F5, Ctrl+F…
            if sc.parent() is main and not sc.key().isEmpty():
                QShortcut(sc.key(), self, activated=sc.activated.emit)

    def keyPressEvent(self, e):                       # Space phát/dừng… như cửa sổ chính
        kp = getattr(self.main, "keyPressEvent", None)
        if kp is not None:
            kp(e)
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        if not self._docking:
            self.closing.emit()                        # đóng = gắn lại (không mất panel)
        super().closeEvent(e)


class _Slot:
    def __init__(self, name, title, card, splitter):
        self.name, self.title, self.card, self.splitter = name, title, card, splitter
        self.index = splitter.indexOf(card)
        self.holder: QWidget | None = None
        self.win: FloatWindow | None = None
        self.sizes: list[int] | None = None
        self.geom: list[int] | None = None


def grip(title: str) -> QLabel:
    """Tay nắm ⠿ đặt ở góc tab / thanh tiêu đề: kéo để tách panel."""
    g = QLabel(" ⠿ ")
    g.setObjectName("detachGrip")
    g.setCursor(Qt.CursorShape.OpenHandCursor)
    g.setStyleSheet("color:#8A94A6; font-size:13pt; padding:0 4px;")
    g.setToolTip(f"Tách «{title}» ra cửa sổ riêng")
    return g


class DetachManager(QObject):
    changed = Signal(str, bool)                        # (tên panel, đang tách?)

    def __init__(self, main: QWidget, store: Path | None = None):
        super().__init__(main)
        self.main = main
        self.store = Path(store) if store else None
        self.slots: dict[str, _Slot] = {}
        self._grips: dict[QObject, str] = {}
        self._press: QPoint | None = None
        self._drag: str | None = None
        self._off = QPoint()
        self._ghost: _Ghost | None = None
        self._hint: _DropHint | None = None
        self._saved = self._load()

    # ------------------------------------------------------------------ đăng ký
    def add(self, name: str, title: str, card: QWidget, splitter: QSplitter, grips: list[QWidget]) -> None:
        s = _Slot(name, title, card, splitter)
        if s.index < 0:
            raise ValueError(f"panel {name} không nằm trong splitter")
        g = (self._saved.get(name) or {}).get("geom")
        if isinstance(g, list) and len(g) == 4:
            s.geom = [int(x) for x in g]
        self.slots[name] = s
        for w in grips:
            if w is None:
                continue
            w.installEventFilter(self)
            self._grips[w] = name
            tip = w.toolTip()
            extra = "Kéo ra ngoài cửa sổ để tách panel (màn hình thứ 2); kéo về cửa sổ chính để gắn lại"
            if isinstance(w, QFrame):
                extra += " • nhấp đúp: tách / gắn lại"
            w.setToolTip(f"{tip}\n{extra}" if tip else extra)

    def is_floating(self, w_or_name) -> bool:
        s = self.slots.get(w_or_name) if isinstance(w_or_name, str) else next(
            (x for x in self.slots.values() if x.card is w_or_name), None)
        return bool(s and s.win is not None)

    # ------------------------------------------------------------------ tách / gắn
    def detach(self, name: str, pos: QPoint | None = None) -> FloatWindow:
        s = self.slots[name]
        if s.win is not None:
            return s.win
        sp = s.splitter
        s.sizes = sp.sizes()
        w0, h0 = max(s.card.width(), 360), max(s.card.height(), 260)
        s.holder = QWidget()
        s.holder.setObjectName(f"holder_{name}")
        sp.replaceWidget(s.index, s.holder)
        s.holder.hide()                                # giữ chỉ số splitter, không chiếm chỗ
        win = FloatWindow(self.main, s.title)
        win.lay.addWidget(s.card)
        s.card.show()
        win.closing.connect(lambda n=name: self.dock(n))
        s.win = win
        if pos is not None:
            win.resize(w0 + 12, h0 + 12)
            win.move(pos - QPoint(40, 16))
        elif s.geom:
            win.setGeometry(QRect(*s.geom))
        else:
            win.resize(w0 + 12, h0 + 12)
            win.move(self.main.frameGeometry().topRight() - QPoint(w0 // 2, -40))
        self._ensure_on_screen(win)
        win.show()
        win.raise_()
        self.changed.emit(name, True)
        self._save()
        return win

    def dock(self, name: str) -> None:
        s = self.slots[name]
        if s.win is None:
            return
        g = s.win.geometry()
        s.geom = [g.x(), g.y(), g.width(), g.height()]
        win, s.win = s.win, None
        s.splitter.replaceWidget(s.index, s.card)
        s.card.show()
        if s.holder is not None:
            s.holder.setParent(None)
            s.holder.deleteLater()
            s.holder = None
        if s.sizes and len(s.sizes) == s.splitter.count():
            s.splitter.setSizes(s.sizes)
        win._docking = True
        win.close()
        win.deleteLater()
        self.changed.emit(name, False)
        self._save()

    def toggle(self, name: str) -> None:
        self.dock(name) if self.slots[name].win is not None else self.detach(name)

    def dock_all(self) -> None:
        for n in list(self.slots):
            self.dock(n)

    def raise_if_floating(self, w) -> None:
        for s in self.slots.values():
            if s.card is w and s.win is not None:
                s.win.show()
                s.win.raise_()
                s.win.activateWindow()

    # ------------------------------------------------------------------ kéo thả
    def _main_rect(self) -> QRect:
        return self.main.frameGeometry()

    def eventFilter(self, obj, ev):
        name = self._grips.get(obj)
        if name is None:
            return False
        t = ev.type()
        if (t == QEvent.Type.MouseButtonDblClick and ev.button() == Qt.MouseButton.LeftButton
                and isinstance(obj, QFrame)):          # tay nắm ⠿ / thanh tiêu đề (không phải tab, thanh công cụ)
            self.toggle(name)
            return True
        if t == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
            self._press = ev.globalPosition().toPoint()
            self._drag = None
            s = self.slots[name]
            if s.win is not None:
                self._off = self._press - s.win.frameGeometry().topLeft()
            return False
        if t == QEvent.Type.MouseMove and self._press is not None and (ev.buttons() & Qt.MouseButton.LeftButton):
            gp = ev.globalPosition().toPoint()
            if self._drag is None and (gp - self._press).manhattanLength() >= DRAG_PX:
                self._drag = name
                if self.slots[name].win is None:
                    self._ghost = _Ghost(self.slots[name].title)
            if self._drag:
                self._drag_move(gp)
                return True
            return False
        if t == QEvent.Type.MouseButtonRelease and ev.button() == Qt.MouseButton.LeftButton:
            gp = ev.globalPosition().toPoint()
            was = self._drag
            self._press, self._drag = None, None
            if was:
                self._drag_end(was, gp)
                return True
        return False

    def _drag_move(self, gp: QPoint) -> None:
        s = self.slots[self._drag]
        inside = self._main_rect().contains(gp)
        if s.win is None:                               # panel đang gắn: nhãn mờ theo chuột
            if self._ghost is not None:
                self._ghost.adjustSize()
                self._ghost.move(gp + QPoint(14, 10))
                self._ghost.setVisible(not inside)
        else:                                           # cửa sổ riêng: kéo theo chuột, vào cửa sổ chính thì báo gắn
            s.win.move(gp - self._off)
            if self._hint is None:
                self._hint = _DropHint(self.main)
            if inside:
                self._hint.show_over(self.main.rect())
            else:
                self._hint.hide()

    def _drag_end(self, name: str, gp: QPoint) -> None:
        if self._ghost is not None:
            self._ghost.hide()
            self._ghost.deleteLater()
            self._ghost = None
        if self._hint is not None:
            self._hint.hide()
        s = self.slots[name]
        inside = self._main_rect().contains(gp)
        if s.win is None and not inside:
            self.detach(name, gp)
        elif s.win is not None and inside:
            self.dock(name)
        elif s.win is not None:
            self._save()

    # ------------------------------------------------------------------ màn hình / lưu
    @staticmethod
    def _ensure_on_screen(win: QWidget) -> None:
        g = win.frameGeometry()
        if any(sc.availableGeometry().intersects(g) for sc in QGuiApplication.screens()):
            return
        sc = QGuiApplication.primaryScreen()
        if sc is not None:
            win.move(sc.availableGeometry().center() - QPoint(g.width() // 2, g.height() // 2))

    def _load(self) -> dict:
        if not self.store or not self.store.exists():
            return {}
        try:
            d = json.loads(self.store.read_text(encoding="utf-8"))
            return d.get("panels", {}) if isinstance(d, dict) else {}
        except (OSError, ValueError) as e:
            print(f"[KLACUT] Bỏ qua layout.json hỏng: {e}")
            return {}

    def state(self) -> dict:
        out = {}
        for n, s in self.slots.items():
            if s.win is not None:
                g = s.win.geometry()
                s.geom = [g.x(), g.y(), g.width(), g.height()]
            out[n] = {"floating": s.win is not None, "geom": s.geom}
        return out

    def _save(self) -> None:
        if not self.store:
            return
        try:
            tmp = self.store.with_suffix(".tmp")
            tmp.write_text(json.dumps({"panels": self.state()}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.store)
        except OSError as e:
            print(f"[KLACUT] Không lưu được bố cục panel: {e}")

    def save(self) -> None:
        self._save()

    def shutdown(self) -> None:
        """Thoát phần mềm: lưu bố cục (panel nào đang tách) rồi đóng cửa sổ riêng KHÔNG gắn lại."""
        self._save()
        for s in self.slots.values():
            if s.win is not None:
                s.win._docking = True

    def restore(self) -> None:
        """Mở lại các panel đã tách lần trước (chỉ khi màn hình đó còn)."""
        for n, d in self._saved.items():
            if n in self.slots and isinstance(d, dict) and d.get("floating") and self.slots[n].geom:
                r = QRect(*self.slots[n].geom)
                if any(sc.availableGeometry().intersects(r) for sc in QGuiApplication.screens()):
                    self.detach(n)
