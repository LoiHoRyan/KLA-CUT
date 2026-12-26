"""Cầu nối giữa giao diện chỉnh phụ đề và phần còn lại của KLACUT.
MainBackend: nối vào cửa sổ chính (lệnh captions_set / captions_style, Hoàn tác, phát, nhảy giờ).
MockBackend: dữ liệu giả trong bộ nhớ — dùng cho kiểm thử và chạy thử giao diện riêng (python -m klacut.gui.subtitle_panel.demo)."""
from __future__ import annotations

import copy


class MainBackend:
    def __init__(self, main):
        self.m = main

    # ---- dữ liệu
    def items(self) -> list[dict]:
        p = getattr(self.m, "proj", None)
        return (p or {}).get("captions", {}).get("items") or []

    def style(self) -> dict:
        p = getattr(self.m, "proj", None)
        return (p or {}).get("captions", {}).get("style") or {}

    def frame_size(self) -> tuple[int, int]:
        p = getattr(self.m, "proj", None) or {}
        st = p.get("settings", {})
        return int(st.get("width", 1080)), int(st.get("height", 1920))

    def has_project(self) -> bool:
        return bool(getattr(self.m, "proj", None))

    # ---- ghi (mỗi lần = 1 bước Hoàn tác, qua phiên làm việc)
    def set_items(self, items: list[dict]):
        return self.m.run_cmd("captions_set", {"items": items})

    def set_style(self, patch: dict):
        return self.m.run_cmd("captions_style", patch)

    # ---- phát / giờ
    def playhead(self) -> float:
        return float(self.m.timeline.playhead)

    def duration(self) -> float:
        from ... import project as P
        try:
            return float(P.timeline_duration(self.m.proj))
        except Exception:
            return 0.0

    def jump(self, t: float) -> None:
        self.m.jump(max(0.0, float(t)))

    def is_playing(self) -> bool:
        try:
            return bool(self.m._pv_playing())
        except Exception:
            return False

    def toggle_play(self) -> None:
        self.m.toggle_play()

    def undo(self) -> None:
        self.m.undo()

    def redo(self) -> None:
        self.m.redo()


class MockBackend:
    """Bộ nhớ giả: đủ để dựng giao diện và chạy test mà không cần dự án / ffmpeg."""

    def __init__(self, items=None, style=None, size=(1080, 1920)):
        self._items = copy.deepcopy(items if items is not None else DEMO_ITEMS)
        self._style = dict(style if style is not None else {})
        self._size = size
        self._t = 0.0
        self._playing = False
        self._undo: list = []
        self._redo: list = []
        self.calls: list = []                          # nhật ký thao tác (để test)
        self.on_change = None                          # hàm gọi sau mỗi lần ghi (panel.refresh)

    def items(self):
        return self._items

    def style(self):
        return self._style

    def frame_size(self):
        return self._size

    def has_project(self):
        return True

    def _push(self):
        self._undo.append((copy.deepcopy(self._items), dict(self._style)))
        self._redo.clear()

    def _changed(self):
        if self.on_change:
            self.on_change()

    def set_items(self, items):
        self.calls.append(("set_items", len(items)))
        self._push()
        self._items = sorted(copy.deepcopy(items), key=lambda i: i["start"])
        self._changed()
        return {"ok": True}

    def set_style(self, patch):
        self.calls.append(("set_style", dict(patch)))
        self._push()
        self._style.update({k: v for k, v in patch.items() if v is not None})
        self._changed()
        return {"ok": True}

    def playhead(self):
        return self._t

    def duration(self):
        return max((float(i["end"]) for i in self._items), default=0.0)

    def jump(self, t):
        self.calls.append(("jump", round(float(t), 3)))
        self._t = float(t)

    def is_playing(self):
        return self._playing

    def toggle_play(self):
        self._playing = not self._playing
        self.calls.append(("toggle_play", self._playing))

    def undo(self):
        if self._undo:
            self._redo.append((copy.deepcopy(self._items), dict(self._style)))
            self._items, self._style = self._undo.pop()
            self._changed()

    def redo(self):
        if self._redo:
            self._undo.append((copy.deepcopy(self._items), dict(self._style)))
            self._items, self._style = self._redo.pop()
            self._changed()


def _w(text, s, step=0.3):
    out, t = [], s
    for w in text.split():
        out.append({"w": w, "s": round(t, 3), "e": round(t + step, 3)})
        t += step
    return out


_T = [("Miễn phí mà xài key?", 0.0, 1.86), ("Muốn lấy tiền mà sợ, bây đặt miễn phí", 1.86, 3.536),
      ("rồi key! Không có gì là free!", 3.563, 5.449), ("Đây là hai bình luận của một bạn", 5.74, 7.4),
      ("sau khi mình chia sẻ phần mềm KLACUT.", 7.4, 9.364), ("Thật ra, trước đây mình cũng vậy đó anh em", 9.64, 11.56),
      ("Mình cũng từng có những suy", 11.56, 13.22), ("nghĩ tiêu cực như vậy, rằng chẳng ai", 13.22, 15.48),
      ("tự nhiên cho không ai cái gì cả.", 15.48, 16.98), ("Nhưng sau bốn buổi học 0 đồng", 17.44, 19.12),
      ("mình lại có một cách nhìn khác", 19.12, 21.02), ("về việc chia sẻ giá trị cho cộng đồng.", 21.02, 22.76)]
DEMO_ITEMS = [{"start": s, "end": e, "text": t, "words": _w(t, s, (e - s) / max(1, len(t.split())))} for t, s, e in _T]
