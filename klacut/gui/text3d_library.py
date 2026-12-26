"""Thư viện CHỮ 3D PREMIUM: 30 mẫu (thumbnail vẽ thật bằng engine, chữ "200K"), tìm kiếm, lọc nhóm, Mẫu của tôi.
Nhấp 1 lần = chọn mẫu rồi nhấp / kéo vùng trên khung Chương trình để đặt (Esc hủy). Nhấp đúp = thêm giữa khung tại đầu
phát. Kéo ô thả vào khung Chương trình (đặt tại điểm thả) hoặc vào timeline (đặt tại thời điểm thả)."""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget)

from .. import text3d as T3
from .. import text3d_presets as PR
from . import theme as T
from .library import _LibList

CAT = "text3d"
TILE_W, TILE_H = 132, 80            # ô thumbnail (px logic); vẽ ở 2x để nét trên màn 125 % / 150 %
DPR = 2
THUMB_TEXT = "200K"

QSS = """
QListWidget#t3dList {{ background: {bg0}; border: none; outline: none; }}
QListWidget#t3dList::item {{ color: {text}; border: 1px solid transparent; border-radius: 10px; padding: 4px 2px; }}
QListWidget#t3dList::item:hover {{ background: {bg2}; border: 1px solid {line}; }}
QListWidget#t3dList::item:selected {{ background: {bg2}; border: 2px solid {accent}; color: {text}; }}
QPushButton#t3dChip {{ background: {bg2}; border: 1px solid {line}; border-radius: 12px; padding: 3px 10px; }}
QPushButton#t3dChip:checked {{ background: {accent}; border-color: {accent}; color: #FFFFFF; font-weight: 600; }}
QLabel#t3dTitle {{ font-size: 11pt; font-weight: 700; background: transparent; }}
QLabel#t3dBadge {{ color: {dim}; border: 1px solid {line}; border-radius: 10px; padding: 2px 8px; background: transparent; }}
"""


def thumb_dir() -> Path:
    from ..util import home_dir
    d = home_dir() / "cache" / "text3d_thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _params_for(key: str) -> dict:
    if key.startswith("my:"):
        from .. import text3d_clip as TC
        return T3.merge(T3.DEFAULTS, TC.load_my_presets().get(key[3:], {}))
    return PR.resolve(key)


def thumb_path(key: str) -> Path:
    p = _params_for(key)
    p["text"] = THUMB_TEXT
    h = hashlib.sha1(json.dumps(p, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
    safe = "".join(ch if ch.isalnum() else "_" for ch in key)[:40]
    return thumb_dir() / f"{safe}_v{T3.VERSION}_{h}.png"


def render_thumb(key: str) -> Path:
    """Ảnh thumbnail 2x: nền tối bo góc nhẹ + chữ 3D vẽ thật (không phải ảnh có sẵn)."""
    from PIL import Image, ImageDraw
    f = thumb_path(key)
    if f.exists():
        return f
    W, H = TILE_W * DPR, TILE_H * DPR
    bg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([1, 1, W - 2, H - 2], radius=10 * DPR, fill=(22, 28, 40, 255), outline=(48, 58, 76, 255),
                        width=1)
    p = _params_for(key)
    p["text"] = THUMB_TEXT
    im = T3.render(p, size=int(H * 0.42))
    s = min((W - 14 * DPR) / im.width, (H - 10 * DPR) / im.height, 1.0)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    bg.alpha_composite(im, ((W - im.width) // 2, (H - im.height) // 2))
    import os
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.{threading.get_ident()}.tmp.png")   # tên riêng: 2 luồng không giẫm nhau
    bg.save(tmp)
    try:
        tmp.replace(f)
    except OSError:                       # luồng khác vừa ghi xong cùng ảnh (Windows khóa file) -> dùng ảnh đó
        try:
            tmp.unlink()
        except OSError:
            pass
        if not f.exists():
            raise
    return f


def _placeholder() -> QIcon:
    pm = QPixmap(TILE_W * DPR, TILE_H * DPR)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(1, 1, pm.width() - 2, pm.height() - 2), 10 * DPR, 10 * DPR)
    p.fillPath(path, QColor(22, 28, 40))
    p.setPen(QPen(QColor(48, 58, 76), 1))
    p.drawPath(path)
    p.setPen(QColor(94, 106, 124))
    f = p.font()
    f.setPixelSize(13 * DPR)
    p.setFont(f)
    p.drawText(QRectF(0, 0, pm.width(), pm.height()), Qt.AlignmentFlag.AlignCenter, "đang vẽ…")
    p.end()
    pm.setDevicePixelRatio(DPR)
    return QIcon(pm)


class _Bridge(QObject):
    ready = Signal(str, str)            # (khóa mẫu, đường dẫn PNG)


class Text3DLibrary(QWidget):
    activated = Signal(str, str)        # (CAT, khóa) nhấp đúp
    clicked = Signal(str, str)          # (CAT, khóa) nhấp 1 lần -> chế độ đặt chữ

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(QSS.format(**T.C))
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 6)
        v.setSpacing(6)
        head = QHBoxLayout()
        tl = QLabel("Văn bản 3D")
        tl.setObjectName("t3dTitle")
        badge = QLabel(f"{len(PR.ORDER)} mẫu hiện đại, sang trọng")
        badge.setObjectName("t3dBadge")
        head.addWidget(tl)
        head.addWidget(badge)
        head.addStretch(1)
        v.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm mẫu: vàng, neon, pha lê, chrome…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        v.addWidget(self.search)
        from .subtitle_panel.flow import FlowLayout
        chips = QWidget()
        fl = FlowLayout(chips, 0, 5, 5)
        self._grp = QButtonGroup(self)
        self._grp.setExclusive(True)
        self.chips: dict[str, QPushButton] = {}
        for g in ["Tất cả"] + PR.GROUPS + ["Mẫu của tôi"]:
            b = QPushButton(g)
            b.setObjectName("t3dChip")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(self._filter)
            self._grp.addButton(b)
            fl.addWidget(b)
            self.chips[g] = b
        self.chips["Tất cả"].setChecked(True)
        v.addWidget(chips)
        self.list = _LibList(CAT)
        self.list.setObjectName("t3dList")
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(TILE_W, TILE_H))
        self.list.setGridSize(QSize(TILE_W + 12, TILE_H + 34))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)          # số cột tự đổi theo bề rộng bảng
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(lambda it: self.clicked.emit(CAT, it.data(Qt.ItemDataRole.UserRole)))
        self.list.itemDoubleClicked.connect(lambda it: self.activated.emit(CAT, it.data(Qt.ItemDataRole.UserRole)))
        v.addWidget(self.list, 1)
        hint = QLabel("Nhấp mẫu rồi nhấp / kéo vùng trên khung Chương trình • kéo thả mẫu vào khung hoặc timeline • "
                      "nhấp đúp: thêm giữa khung tại đầu phát • Esc: hủy")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self._bridge = _Bridge()
        self._bridge.ready.connect(self._set_icon)
        self._items: dict[str, QListWidgetItem] = {}
        self.reload()

    # ------------------------------------------------------------------ dữ liệu
    def keys(self) -> list[str]:
        from .. import text3d_clip as TC
        return list(PR.ORDER) + [f"my:{n}" for n in TC.load_my_presets()]

    def label(self, key: str) -> str:
        if key.startswith("my:"):
            return key[3:]
        return f"{key[1:]}. {PR.name(key)}"

    def reload(self) -> None:
        self.list.clear()
        self._items.clear()
        ph = _placeholder()
        todo = []
        for k in self.keys():
            it = QListWidgetItem(ph, self.label(k))
            it.setData(Qt.ItemDataRole.UserRole, k)
            it.setToolTip(self.label(k) + ("" if k.startswith("my:") else "  ·  " + ", ".join(PR.groups(k))))
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.list.addItem(it)
            self._items[k] = it
            f = thumb_path(k)
            if f.exists():
                self._set_icon(k, str(f))
            else:
                todo.append(k)
        if todo:
            threading.Thread(target=self._work, args=(todo,), daemon=True).start()
        self._filter()

    def _work(self, keys: list[str]) -> None:
        for k in keys:
            try:
                path = str(render_thumb(k))
            except Exception as e:  # noqa: BLE001
                print(f"[KLACUT] thumbnail chữ 3D {k}: {e}")
                continue
            try:
                self._bridge.ready.emit(k, path)
            except RuntimeError:          # thư viện đã đóng trong lúc vẽ nền -> thôi
                return

    def _set_icon(self, key: str, path: str) -> None:
        it = self._items.get(key)
        if it is None:
            return
        pm = QPixmap(path)
        if pm.isNull():
            return
        pm.setDevicePixelRatio(DPR)
        it.setIcon(QIcon(pm))

    def _filter(self, *_a) -> None:
        q = self.search.text()
        grp = next((g for g, b in self.chips.items() if b.isChecked()), "Tất cả")
        ok = set(PR.search(q, None if grp in ("Tất cả", "Mẫu của tôi") else grp))
        for k, it in self._items.items():
            if k.startswith("my:"):
                show = grp in ("Tất cả", "Mẫu của tôi") and (not q.strip() or PR._unaccent(q) in PR._unaccent(k))
            else:
                show = grp != "Mẫu của tôi" and k in ok
            it.setHidden(not show)

    def visible_keys(self) -> list[str]:
        return [k for k, it in self._items.items() if not it.isHidden()]
