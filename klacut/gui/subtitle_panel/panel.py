"""SubtitleVoicePanel — tab "Phụ đề & giọng" thiết kế lại: danh sách phụ đề là trung tâm, xem trước dọc bên phải,
thanh phân tầng T1/T2 (bôi đen cụm rồi gán, không gõ * ** /), vùng kiểu chữ ở dưới, giọng đọc (TTS) gọn dưới cùng.

Ghép từ: SubtitleToolbar, SubtitleListView, SubtitlePreviewPane, SubtitleLayerToolbar, SubtitleStylePanel, TTSMiniPanel.
Nói chuyện với phần còn lại của KLACUT qua `backend` (MainBackend / MockBackend) và `actions` (các hàm của cửa sổ chính)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

from ... import subtitle_tiers as ST
from .. import theme as T
from ..icons import icon
from .find_replace import FindReplaceDialog
from .flow import FlowLayout
from .list_view import SubtitleListView
from .preview import SubtitlePreviewPane
from .style_panel import SubtitleStylePanel
from .toolbars import SubtitleLayerToolbar, SubtitleToolbar
from .tts_mini import TTSMiniPanel

NARROW = 900            # rộng hơn mức này: danh sách | xem trước đặt cạnh nhau; hẹp hơn: xếp dọc

PANEL_QSS = """
QWidget#subtitlePanel {{ background: {bg0}; }}
QWidget#subtitlePanel QLabel#headDim {{ color: {dim}; background: transparent; }}
QWidget#subtitlePanel QLabel#hint {{ color: {dim}; background: transparent; font-size: 8.5pt; }}
QFrame#layerBar, QFrame#ttsMini, QFrame#tierBox {{ background: {bg1}; border: 1px solid {line}; border-radius: 8px; }}
QFrame#layerBar QLabel, QFrame#ttsMini QLabel {{ background: transparent; }}
QWidget#subtitleToolbar {{ background: transparent; }}
QTableWidget#subtitleTable {{ background: {bg1}; alternate-background-color: {bg1}; border: 1px solid {line};
    border-radius: 8px; gridline-color: {line}; selection-background-color: {sel}; }}
QTableWidget#subtitleTable QHeaderView::section {{ background: {bg2}; color: {dim}; border: none;
    border-bottom: 1px solid {line}; padding: 5px 6px; font-weight: 600; }}
QPushButton#tier1Btn {{ background: {bg2}; border: 1px solid {line}; border-radius: 6px; padding: 6px 12px; font-weight: 600; }}
QPushButton#tier1Btn:hover {{ border-color: {accent2}; }}
QPushButton#tier2Btn {{ background: #3B3200; color: #FFE600; border: 1px solid #FFE600; border-radius: 6px;
    padding: 6px 12px; font-weight: 700; }}
QPushButton#tier2Btn:hover {{ background: #4D4100; }}
QPushButton#tier1Btn:disabled, QPushButton#tier2Btn:disabled {{ color: {faint}; border-color: {line}; background: {bg2}; }}
QPushButton#subTab {{ background: transparent; border: none; border-bottom: 2px solid transparent; padding: 6px 10px;
    color: {dim}; }}
QPushButton#subTab:checked {{ color: {text}; border-bottom: 2px solid {accent}; font-weight: 600; }}
QPushButton#segBtn {{ background: {bg2}; border: 1px solid {line}; padding: 5px 14px; }}
QPushButton#segBtn:checked {{ background: {accent}; border-color: {accent}; color: #FFFFFF; font-weight: 600; }}
QPushButton#aiBtn {{ border: 1px solid #7656C2; }}
QPushButton#aiBtn:hover {{ background: #2A2150; }}
"""


def default_style_path() -> Path:
    from ...util import home_dir
    return home_dir() / "caption_default_style.json"


class _Split(QSplitter):
    def minimumSizeHint(self):
        h = super().minimumSizeHint()
        return QSize(min(h.width(), 320), h.height())


class SubtitleVoicePanel(QWidget):
    statusMessage = Signal(str)

    def __init__(self, backend, actions: dict | None = None, run_async=None, background=None, parent=None):
        """backend: MainBackend | MockBackend.
        actions: {"generate","import","export","align","effects","clear","tts"(text, voice)} — các hàm của cửa sổ chính.
        run_async(fn, cb): chạy nền (mặc định chạy ngay). background(t, cb): lấy ảnh nền xem trước tại giờ t."""
        super().__init__(parent)
        self.setObjectName("subtitlePanel")
        self.be = backend
        self.actions = actions or {}
        self._run_async = run_async or (lambda fn, cb: _sync(fn, cb))
        self._background = background
        self._key = None
        self._style_key = None
        self._busy_bg = False
        self._items: list[dict] = []
        self._cs: dict = {}
        self._last_tier = 2
        self._sync = True
        self._srt_dirty = False
        self.setStyleSheet(PANEL_QSS.format(**T.C))
        self._build()
        self._wire()
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.refresh(force=True)

    # ================================================================ dựng giao diện
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)
        # ---- A. hàng nút chính
        top = FlowLayout(None, 0, 6, 6)
        self.top_btns: dict[str, QPushButton] = {}
        for key, lab, ic, obj, tip in [
                ("generate", "Tạo từ giọng nói", "mic", "primary", "Nhận dạng giọng nói (Whisper) rồi tạo phụ đề"),
                ("import", "Nhập SRT", "import", None, "Nhập file .srt"),
                ("export", "Xuất SRT", "export", None, "Xuất .srt (đủ chữ, không kèm ký hiệu phân tầng)"),
                ("align", "Căn theo kịch bản", "captions", None, "Căn kịch bản có sẵn vào giọng nói"),
                ("effects", "Kiểu có hiệu ứng", "sparkle", None, "Mẫu phụ đề 2 tầng có hiệu ứng"),
                ("clear", "Xóa phụ đề", "trash", None, "Xóa toàn bộ phụ đề (Hoàn tác được)")]:
            b = QPushButton(" " + lab)
            try:
                b.setIcon(icon(ic))
            except Exception:
                pass
            if obj:
                b.setObjectName(obj)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self._top_action(k))
            self.top_btns[key] = b
        self._top_lay = top
        for b in self.top_btns.values():
            top.addWidget(b)
        root.addLayout(top)
        # ---- B. trung tâm
        self.toolbar = SubtitleToolbar()
        self.list = SubtitleListView()
        self.srt_edit = QPlainTextEdit()
        self.srt_edit.setStyleSheet(f"font-family:{T.FONT_MONO}; font-size:9pt;")
        self.srt_edit.setPlaceholderText("Dạng SRT thô (sửa tay rồi bấm \"Áp dụng văn bản\"). Dùng  /  ngắt thẻ, *chữ to*, ** chỉ chữ nhỏ.")
        self.srt_apply = QPushButton("Áp dụng văn bản")
        self.srt_apply.setObjectName("primary")
        self.srt_reload = QPushButton("Nạp lại từ dự án")
        srt_page = QWidget()
        sv = QVBoxLayout(srt_page)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.addWidget(self.srt_edit, 1)
        sr = QHBoxLayout()
        sr.addWidget(self.srt_reload)
        sr.addStretch(1)
        sr.addWidget(self.srt_apply)
        sv.addLayout(sr)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list)
        self.stack.addWidget(srt_page)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        lv.addWidget(self.toolbar)
        lv.addWidget(self.stack, 1)
        self.preview = SubtitlePreviewPane()
        self.preview.setMinimumWidth(190)
        self.split = _Split(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(left)
        self.split.addWidget(self.preview)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setMinimumHeight(300)
        root.addWidget(self.split, 1)
        # ---- C. thanh phân tầng
        self.layer = SubtitleLayerToolbar()
        root.addWidget(self.layer)
        # ---- D. kiểu chữ
        self.style_panel = SubtitleStylePanel()
        root.addWidget(self.style_panel)
        # ---- E. TTS
        self.tts = TTSMiniPanel()
        root.addWidget(self.tts)
        self.layer.set_enabled_for(False)

    def _wire(self) -> None:
        tb, lv = self.toolbar, self.list
        tb.viewModeChanged.connect(self._view_mode)
        tb.searchChanged.connect(self._search)
        tb.undoClicked.connect(self._undo)
        tb.redoClicked.connect(self._redo)
        tb.splitClicked.connect(self._split)
        tb.mergeClicked.connect(self._merge)
        tb.replaceClicked.connect(self._replace)
        tb.spellClicked.connect(self._spell)
        lv.rowClicked.connect(self._row_clicked)
        lv.rowsSelected.connect(self._rows_selected)
        lv.contentEdited.connect(self._content_edited)
        lv.timeEdited.connect(self._time_edited)
        lv.invalidInput.connect(lambda m: self.statusMessage.emit(m))
        lv.textSelectionChanged.connect(self._sel_changed)
        ly = self.layer
        ly.tier1Clicked.connect(lambda: self._set_tier(1))
        ly.tier2Clicked.connect(lambda: self._set_tier(2))
        ly.autoClicked.connect(self._auto)
        ly.previewClicked.connect(self._preview_selected)
        ly.aiCardsClicked.connect(lambda: self._top_action("ai_cards"))
        ly.keywordsClicked.connect(lambda: self._top_action("keywords"))
        ly.rowsClicked.connect(lambda: self._top_action("rows"))
        ly.applyAllClicked.connect(self._apply_all)
        sp = self.style_panel
        sp.styleChanged.connect(self._style_edited)
        sp.applyClicked.connect(self._apply_style)
        sp.defaultClicked.connect(self._save_default)
        sp.syncToggled.connect(lambda on: setattr(self, "_sync", bool(on)))
        pv = self.preview
        pv.playToggled.connect(self.be.toggle_play)
        pv.seekRequested.connect(self.be.jump)
        pv.backgroundWanted.connect(self._want_bg)
        self.srt_apply.clicked.connect(self._srt_apply)
        self.srt_reload.clicked.connect(lambda: self._fill_srt(force=True))
        self.srt_edit.textChanged.connect(lambda: setattr(self, "_srt_dirty", True))
        self.tts.createClicked.connect(self._tts_create)

    # ================================================================ làm mới từ dự án
    def refresh(self, force: bool = False) -> None:
        """Gọi sau mỗi lần dự án đổi (reload). Chỉ vẽ lại phần thật sự đổi."""
        has = self.be.has_project()
        for k in ("export", "clear", "align", "effects", "generate"):
            self.top_btns[k].setEnabled(has)
        items = self.be.items() if has else []
        cs = self.be.style() if has else {}
        key = json.dumps([[it.get("start"), it.get("end"), it.get("text"), it.get("cards")] for it in items],
                         sort_keys=True, default=str)
        skey = json.dumps(cs, sort_keys=True, default=str)
        self._items, self._cs = items, cs
        redo_list = force or key != self._key or skey != self._style_key      # kiểu đổi -> màu chữ T2 trong bảng đổi theo
        if force or skey != self._style_key:
            self._style_key = skey
            self.style_panel.load_style(cs)
        if redo_list:
            if self.list.is_editing():
                self.list.flush_deferred()
            self._key = key
            self.list.set_items(items, cs, keep_selection=True)
            self._fill_srt(force=False)
        self._update_preview()
        self._update_buttons()

    def _fill_srt(self, force: bool) -> None:
        if not force and (self.srt_edit.hasFocus() or self._srt_dirty):
            return
        from ...caption_cards import to_markup
        from ...subtitles import to_srt
        self.srt_edit.blockSignals(True)
        self.srt_edit.setPlainText(to_srt([dict(it, text=to_markup(it)) for it in self._items]) if self._items else "")
        self.srt_edit.blockSignals(False)
        self._srt_dirty = False

    def _update_buttons(self) -> None:
        rows = self.list.selected_rows()
        self.layer.set_enabled_for(bool(rows))
        self.toolbar.set_list_actions_enabled(self.toolbar.view_mode() == "list")

    # ================================================================ nhịp: theo đầu phát
    def _tick(self) -> None:
        if not self.isVisible() or not self.be.has_project():
            return
        t = self.be.playhead()
        playing = self.be.is_playing()
        self.preview.set_position(t, self.be.duration(), playing)
        if self._sync:
            self.list.set_playhead(t, follow=True)
        self._update_preview(t)

    def _update_preview(self, t: float | None = None) -> None:
        if t is None:
            t = self.be.playhead() if self.be.has_project() else 0.0
        r = self.list.row_at(t)
        it = self._items[r] if 0 <= r < len(self._items) else None
        self.preview.set_content(it, self.style_panel.pending_style(), t, self.be.frame_size())

    def _want_bg(self, t: float) -> None:
        if self._background is None or self._busy_bg or not self.isVisible() or self.be.is_playing():
            return
        self._busy_bg = True

        def done(pm):
            self._busy_bg = False
            if pm is not None:
                self.preview.set_background(pm)
        try:
            self._background(t, done)
        except Exception:
            self._busy_bg = False

    # ================================================================ hàng nút trên
    def _top_action(self, key: str) -> None:
        fn = self.actions.get(key)
        if fn:
            fn()
        else:
            self.statusMessage.emit(f"(chưa nối chức năng \"{key}\")")

    # ================================================================ trái: danh sách
    def _view_mode(self, mode: str) -> None:
        if mode == "srt":
            self.list.flush_deferred()
            self._fill_srt(force=True)
        self.stack.setCurrentIndex(1 if mode == "srt" else 0)
        self._update_buttons()

    def _search(self, q: str) -> None:
        if not q.strip():
            self.list.apply_filter(None)
        else:
            self.list.apply_filter(set(ST.find_rows(self._items, q)))

    def _undo(self) -> None:
        self.list.flush_deferred()
        self.be.undo()

    def _redo(self) -> None:
        self.list.flush_deferred()
        self.be.redo()

    def _commit(self, items: list[dict], msg: str = "") -> None:
        self.be.set_items(items)
        self.refresh()
        if msg:
            self.statusMessage.emit(msg)

    def _row_clicked(self, r: int) -> None:
        if self._sync and 0 <= r < len(self._items):
            self.be.jump(float(self._items[r]["start"]) + 0.01)
        self._update_preview()

    def _rows_selected(self, rows: list) -> None:
        self._update_buttons()
        self._update_preview()

    def _content_edited(self, r: int, text: str) -> None:
        if not (0 <= r < len(self._items)):
            return
        new = copy.deepcopy(self._items)
        try:
            new[r] = ST.set_text(new[r], text)
        except ValueError as e:
            self.statusMessage.emit(str(e))
            self.list.set_items(self._items, self._cs)
            return
        self._commit(new)

    def _time_edited(self, r: int, s: float, e: float) -> None:
        if not (0 <= r < len(self._items)):
            return
        new = copy.deepcopy(self._items)
        try:
            new[r] = ST.set_times(new[r], s, e)
        except ValueError as ex:
            self.statusMessage.emit(str(ex))
            self.list.set_items(self._items, self._cs)
            return
        self._commit(new)

    def _split(self) -> None:
        rows = self.list.selected_rows()
        if len(rows) != 1:
            self.statusMessage.emit("Chọn 1 dòng (đặt con trỏ vào chỗ muốn tách) rồi bấm Tách câu.")
            return
        r = rows[0]
        toks = (self._items[r].get("text") or "").split()
        cur = self.list.cursor_position()
        if cur and cur[0] == r:
            text = self._items[r].get("text") or ""
            k, pos = 0, 0
            for m in __import__("re").finditer(r"\S+", text):
                if (m.start() + m.end()) / 2 < cur[1]:
                    k += 1
            k = max(1, min(len(toks) - 1, k))
        else:
            k = len(toks) // 2
        new = copy.deepcopy(self._items)
        try:
            a, b = ST.split_item(new[r], self._cs, k)
        except ValueError as e:
            QMessageBox.information(self, "Tách câu", str(e))
            return
        new[r:r + 1] = [a, b]
        self._commit(new, f"Đã tách dòng {r + 1} thành 2 câu.")
        self.list.select_row(r)

    def _merge(self) -> None:
        rows = self.list.selected_rows()
        if not rows:
            self.statusMessage.emit("Chọn dòng cần gộp (hoặc 1 dòng để gộp với dòng kế).")
            return
        if len(rows) == 1:
            rows = [rows[0], rows[0] + 1]
        if rows != list(range(rows[0], rows[-1] + 1)) or rows[-1] >= len(self._items):
            self.statusMessage.emit("Chỉ gộp được các dòng liền nhau.")
            return
        new = copy.deepcopy(self._items)
        cur = new[rows[0]]
        for i in rows[1:]:
            cur = ST.merge_items(cur, new[i], self._cs)
        new[rows[0]:rows[-1] + 1] = [cur]
        self._commit(new, f"Đã gộp {len(rows)} dòng.")
        self.list.select_row(rows[0])

    def _replace(self) -> None:
        sel = self.list.selected_rows()
        dlg = FindReplaceDialog(self, has_selection=len(sel) > 1)
        if not dlg.exec():
            return
        v = dlg.values()
        only = set(sel) if (v["only_selected"] and sel) else None
        try:
            new, n = ST.replace_all(self._items, v["find"], v["repl"], v["case_sensitive"], v["whole_word"], only)
        except ValueError as e:
            QMessageBox.information(self, "Tìm & thay thế", str(e))
            return
        if not n:
            self.statusMessage.emit("Không tìm thấy chữ cần thay.")
            return
        self._commit(new, f"Đã thay {n} chỗ.")

    def _spell(self) -> None:
        if not self._items:
            return
        from ... import caption_spell as CS
        snap = copy.deepcopy(self._items)
        sel = self.list.selected_rows()
        only = sel if len(sel) > 1 else None
        self.statusMessage.emit("AI đang soát chính tả…")
        self.toolbar.b_spell.setEnabled(False)

        def work():
            return CS.compute(snap, only=only)

        def done(res, err):
            self.toolbar.b_spell.setEnabled(True)
            if err:
                QMessageBox.warning(self, "Sửa chính tả AI", str(err))
                return
            new, stats = res
            if self._items != snap and json.dumps(self._items, sort_keys=True, default=str) != \
                    json.dumps(snap, sort_keys=True, default=str):
                self.statusMessage.emit("Phụ đề đã đổi trong lúc AI soát — bỏ kết quả, hãy chạy lại.")
                return
            if not stats.get("changed"):
                self.statusMessage.emit("AI không thấy lỗi cần sửa.")
                return
            self._commit(new, f"AI đã sửa {stats['changed']} dòng"
                              + (f" (bỏ {stats['rejected']} dòng đổi số từ)" if stats.get("rejected") else "") + ".")
        self._run_async(work, done)

    # ================================================================ phân tầng
    def _sel_changed(self) -> None:
        self._update_buttons()

    def _target_rows(self) -> list[int]:
        rows = self.list.selected_rows()
        sel = self.list.text_selection()
        if not rows and sel:
            rows = [sel[0]]
        return rows

    def _set_tier(self, tier: int) -> None:
        self._last_tier = tier
        rows = self._target_rows()
        if not rows:
            self.statusMessage.emit("Chọn dòng hoặc bôi đen cụm từ trong ô nội dung trước.")
            return
        sel = self.list.text_selection()
        new = copy.deepcopy(self._items)
        if sel and len(rows) == 1 and rows[0] == sel[0]:
            r, c0, c1 = sel
            rng = ST.char_range_to_words(new[r].get("text") or "", c0, c1)
            if rng:
                new[r] = ST.set_tier(new[r], self._cs, rng[0], rng[1], tier)
            else:
                new[r] = ST.set_row_tier(new[r], self._cs, tier)
        else:
            for r in rows:
                new[r] = ST.set_row_tier(new[r], self._cs, tier)
        self.list.clear_text_selection()
        self._commit(new, f"Đã đặt {'chữ LỚN (Tầng 2)' if tier == 2 else 'chữ nhỏ (Tầng 1)'} cho {len(rows)} dòng.")
        for r in rows[:1]:
            self.list.select_row(r)

    def _auto(self) -> None:
        rows = self._target_rows()
        if not rows:
            return
        new = copy.deepcopy(self._items)
        for r in rows:
            new[r] = ST.auto_tier(new[r])
        self._commit(new, f"Đã trả {len(rows)} dòng về tự động phân tầng.")

    def _apply_all(self) -> None:
        rows = self._target_rows()
        if not rows:
            self.statusMessage.emit("Bôi đen cụm từ (hoặc chọn dòng) để áp cho mọi chỗ xuất hiện.")
            return
        r = rows[0]
        text = self._items[r].get("text") or ""
        sel = self.list.text_selection()
        phrase = text[min(sel[1], sel[2]):max(sel[1], sel[2])].strip() if sel and sel[0] == r else text.strip()
        if not phrase:
            return
        new, hits, changed = ST.apply_phrase_everywhere(self._items, self._cs, phrase, self._last_tier)
        if not hits:
            self.statusMessage.emit("Không thấy cụm này ở dòng nào khác.")
            return
        self.list.clear_text_selection()
        self._commit(new, f"\"{phrase}\" → {'Tầng 2' if self._last_tier == 2 else 'Tầng 1'}: {hits} chỗ, {changed} câu đổi.")

    def _preview_selected(self) -> None:
        rows = self.list.selected_rows()
        if rows and 0 <= rows[0] < len(self._items):
            self.be.jump(float(self._items[rows[0]]["start"]) + 0.01)
        self._update_preview()

    # ================================================================ kiểu chữ
    def _style_edited(self) -> None:
        self._update_preview()

    def _apply_style(self) -> None:
        patch = self.style_panel.diff_patch()
        if not patch:
            self.statusMessage.emit("Kiểu chữ chưa đổi gì.")
            return
        self.be.set_style(patch)
        self.refresh(force=True)
        self.statusMessage.emit("Đã áp dụng kiểu chữ cho toàn bộ phụ đề.")

    def _save_default(self) -> None:
        try:
            p = default_style_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self.style_panel.full_patch(), ensure_ascii=False, indent=1), encoding="utf-8")
            self.statusMessage.emit(f"Đã lưu kiểu chữ mặc định: {p}")
        except OSError as e:
            QMessageBox.warning(self, "Đặt làm mặc định", str(e))

    # ================================================================ SRT thô + TTS
    def _srt_apply(self) -> None:
        from ...caption_cards import parse_markup
        from ...subtitles import parse_srt
        old = self._items
        items = []
        for it in parse_srt(self.srt_edit.toPlainText()):
            it["text"], spec = parse_markup(it["text"])
            keep = next((o for o in old if abs(o["start"] - it["start"]) < 0.01 and abs(o["end"] - it["end"]) < 0.01
                         and o["text"] == it["text"]), None)
            it["words"] = keep.get("words", []) if keep else []
            if spec:
                it["cards"] = spec
            items.append(it)
        self._srt_dirty = False
        self._commit(items, f"Đã áp dụng {len(items)} dòng từ ô SRT.")

    def _tts_create(self) -> None:
        text = self.tts.text.toPlainText().strip()
        if not text:
            return
        fn = self.actions.get("tts")
        if fn:
            fn(text, self.tts.voice.currentText())
        else:
            self.statusMessage.emit("(chưa nối chức năng tạo giọng)")

    # ================================================================ bố cục co giãn
    def resizeEvent(self, e):
        super().resizeEvent(e)
        want = Qt.Orientation.Horizontal if self.width() >= NARROW else Qt.Orientation.Vertical
        if self.split.orientation() != want:
            self.split.setOrientation(want)
            self.split.setMinimumHeight(300 if want == Qt.Orientation.Horizontal else 700)
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self) -> None:
        """Hàng nút tự xuống dòng làm cao hơn mức layout báo -> đặt chiều cao tối thiểu đúng theo độ rộng hiện tại
        (khung cuộn ngoài sẽ cuộn thay vì ép dẹt các khối)."""
        lay = self.layout()
        if lay is None or self.width() <= 0:
            return
        h = lay.minimumHeightForWidth(self.width())
        if h > 0 and h != self.minimumHeight():
            self.setMinimumHeight(h)

    def minimumSizeHint(self):
        h = super().minimumSizeHint()
        return QSize(min(h.width(), 340), h.height())

    def sizeHint(self):
        return QSize(1000, 900)


def _sync(fn, cb):
    try:
        cb(fn(), None)
    except Exception as e:      # noqa: BLE001
        cb(None, e)
