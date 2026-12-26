"""Gắn bộ gõ Telex dựng sẵn vào mọi ô chữ của KLACUT (QLineEdit / QPlainTextEdit / QTextEdit).

Dùng khi Unikey/EVKey không gõ được trong KLACUT. Bật/tắt: menu Sửa → "Bộ gõ Telex có sẵn" hoặc nút VI/EN dưới
thanh trạng thái. Nếu Unikey vẫn chạy được thì 2 bộ gõ không đè nhau (Unikey đã đổi chữ trước khi tới đây).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QTextCursor

from .. import telex


def _word_before(text: str, pos: int) -> str:
    i = pos
    while i > 0 and text[i - 1].isalpha():
        i -= 1
    return text[i:pos]


class TelexFilter(QObject):
    def __init__(self, enabled: bool = True, parent=None):
        super().__init__(parent)
        self.enabled = enabled

    def eventFilter(self, obj, ev):
        if not self.enabled or ev.type() != QEvent.Type.KeyPress:
            return False
        mods = ev.modifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier |
                   Qt.KeyboardModifier.MetaModifier):
            return False
        ch = ev.text()
        if len(ch) != 1 or not ch.isascii() or not ch.isalpha():
            return False
        try:
            if obj.property("noTelex"):           # ô gõ tên font… : giữ chữ Latin
                return False
            if obj.inherits("QLineEdit"):
                if obj.isReadOnly() or obj.hasSelectedText() or obj.echoMode() != obj.EchoMode.Normal:
                    return False
                pos = obj.cursorPosition()
                word = _word_before(obj.text(), pos)
                new = telex.apply(word, ch) if word else None
                if new is None:
                    return False
                obj.setSelection(pos - len(word), len(word))
                obj.insert(new)
                return True
            if obj.inherits("QPlainTextEdit") or obj.inherits("QTextEdit"):
                if obj.isReadOnly():
                    return False
                cur = obj.textCursor()
                if cur.hasSelection():
                    return False
                word = _word_before(cur.block().text(), cur.positionInBlock())
                new = telex.apply(word, ch) if word else None
                if new is None:
                    return False
                cur.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(word))
                cur.insertText(new)
                obj.setTextCursor(cur)
                return True
        except Exception:
            return False
        return False
