"""Cửa sổ AI & CHI PHÍ (Mốc 5): 1 cửa sổ duy nhất, 3 tab.
1. Nguồn AI: 14 nguồn thật, trạng thái, model, tác vụ, Local/Cloud, giới hạn, giá (chỉ khi xác minh được);
   quản lý API key (nhập / thay / kiểm tra / thu hồi) — chỉ hiện 4 ký tự cuối.
2. Tác vụ → Nguồn AI: chọn nguồn mặc định từng tác vụ (Local mặc định; cloud vẫn hỏi phí từng lần), thời gian chờ.
3. Sổ chi phí: từng tác vụ cloud — duyệt / từ chối / chặn, dự kiến, thực tế (nếu nhà cung cấp trả), kết quả; lọc + chi tiết.
Không nút nào gọi API tạo nội dung. 'Kiểm tra kết nối' chỉ liệt kê model / hạn mức và luôn hỏi trước."""
from __future__ import annotations

import json
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

COLORS = {"ready": "#3DDC84", "unchecked": "#F2B155", "no_key": "#98A3B3", "not_connected": "#F25555",
          "error": "#F25555", "missing": "#98A3B3"}
WHERE = {"local": "Máy này", "ai_server": "Máy AI", "cloud": "Cloud"}
EVENT = {"approved": "Đã duyệt", "denied": "Từ chối", "blocked": "Bị chặn", "blocked_no_ui": "Bị chặn",
         "processing": "Đang xử lý", "completed": "Hoàn thành", "error": "Lỗi", "unknown": "Không rõ (đã gửi)",
         "finished": "Kết thúc"}
BTN_W = 170


def _btn(text, fn, tip=""):
    b = QPushButton(text)
    b.setMinimumWidth(BTN_W)
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


def _item(text, color=None):
    it = QTableWidgetItem("" if text is None else str(text))
    if color:
        it.setForeground(QColor(color))
    return it


class _Bridge(QObject):
    done = Signal(str, object, object)


class AIHubWindow(QDialog):
    def __init__(self, main=None):
        super().__init__(main)
        self.setWindowTitle("AI & Chi phí – nguồn AI Local / Cloud")
        self.resize(1240, 760)
        self.setModal(False)
        self.br = _Bridge()
        self.br.done.connect(self._done)
        self.rows: list = []
        self.tasks: list = []
        v = QVBoxLayout(self)
        note = QLabel("Mặc định chạy <b>AI LOCAL</b> (không phí). Cloud chỉ dùng khi bạn chọn, và MỖI tác vụ có thể tính "
                      "phí đều hỏi duyệt riêng (đóng hộp thoại = Hủy). Local lỗi: báo nguyên nhân + gợi ý, không tự gọi cloud.")
        note.setWordWrap(True)
        v.addWidget(note)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("color:#F2B155")
        self.banner.setVisible(False)
        v.addWidget(self.banner)
        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        self._tab_sources()
        self._tab_routing()
        self._tab_ledger()
        h = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        h.addWidget(self.status, 1)
        self.b_refresh = _btn("Làm mới trạng thái", self.refresh, "Đọc trạng thái — không gọi API tính phí")
        h.addWidget(self.b_refresh)
        v.addLayout(h)
        self.refresh()

    # ------------------------------------------------------------------ tab 1
    def _tab_sources(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        sp = QSplitter(Qt.Orientation.Vertical)
        self.tbl = QTableWidget(0, 8)
        self.tbl.setHorizontalHeaderLabels(["Nguồn AI", "Ở đâu", "Phí", "Trạng thái", "Tác vụ thật sự làm được",
                                            "Model", "Giới hạn · thời gian chờ · hủy", "Giá / chi phí"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.setWordWrap(True)
        hh = self.tbl.horizontalHeader()
        hh.setStretchLastSection(True)
        for i, wd in enumerate((190, 70, 45, 130, 220, 160, 200)):
            self.tbl.setColumnWidth(i, wd)
        self.tbl.itemSelectionChanged.connect(self._selected)
        sp.addWidget(self.tbl)
        box = QGroupBox("Nguồn đang chọn")
        bl = QHBoxLayout(box)
        self.detail = QLabel("Chọn 1 dòng.")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        bl.addWidget(self.detail, 1)
        col = QVBoxLayout()
        self.b_check = _btn("Kiểm tra kết nối", self.check_selected,
                            "Local: đọc lại trạng thái. Cloud: chỉ liệt kê model / hạn mức (hỏi trước khi gửi key)")
        self.b_key = _btn("Nhập / thay API key…", self.set_key, "Lưu mã hóa Windows DPAPI, chỉ hiện 4 ký tự cuối")
        self.b_revoke = _btn("Thu hồi API key…", self.revoke_key, "Xóa key khỏi KLACUT (cần xác nhận)")
        self.b_migrate = _btn("Mã hóa key cũ", self.migrate_keys,
                              "Chuyển key đang lưu chữ thường trong config.json sang file mã hóa DPAPI")
        for b in (self.b_check, self.b_key, self.b_revoke, self.b_migrate):
            col.addWidget(b)
        col.addStretch(1)
        bl.addLayout(col)
        sp.addWidget(box)
        sp.setSizes([470, 190])
        lay.addWidget(sp)
        self.tabs.addTab(w, "Nguồn AI")

    # ------------------------------------------------------------------ tab 2
    def _tab_routing(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.route = QTableWidget(0, 4)
        self.route.setHorizontalHeaderLabels(["Tác vụ", "Nguồn mặc định", "Local đáp ứng?", "Cloud có thể chọn"])
        self.route.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.route.setWordWrap(True)
        self.route.horizontalHeader().setStretchLastSection(True)
        for i, wd in enumerate((230, 300, 380)):
            self.route.setColumnWidth(i, wd)
        lay.addWidget(self.route, 1)
        box = QGroupBox("Thời gian chờ và hủy tác vụ")
        f = QFormLayout(box)
        self.to_spin = {}
        for pid, label, lo, hi in (("vl", "Qwen3-VL (Ollama, máy này)", 30, 900),
                                   ("gemini", "Google Gemini (cloud)", 30, 1800),
                                   ("anthropic", "Anthropic Claude (cloud)", 30, 1800),
                                   ("openai", "OpenAI (cloud)", 30, 1800)):
            s = QSpinBox()
            s.setRange(lo, hi)
            s.setSuffix(" giây")
            s.setMinimumWidth(120)
            self.to_spin[pid] = s
            f.addRow(label, s)
        hint = QLabel("Hủy: tác vụ Local / máy AI hủy được (nút Hủy, hàng đợi GPU). Request cloud đã gửi thì không hủy "
                      "được — chỉ hủy trước khi bấm Đồng ý. Hết thời gian chờ: KLACUT KHÔNG tự gửi lại. "
                      "ElevenLabs dùng thời gian chờ cố định 120 giây và tra lịch sử thay vì gửi lại.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#98A3B3")
        f.addRow(hint)
        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(_btn("Lưu nguồn mặc định và thời gian chờ", self.save_routing))
        f.addRow(h)
        lay.addWidget(box)
        self.tabs.addTab(w, "Tác vụ → Nguồn AI")

    # ------------------------------------------------------------------ tab 3
    def _tab_ledger(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        fr = QHBoxLayout()
        self.f_prov = QComboBox()
        self.f_prov.setMinimumWidth(160)
        self.f_state = QComboBox()
        self.f_state.setMinimumWidth(160)
        self.f_text = QLineEdit()
        self.f_text.setPlaceholderText("Tìm theo mục đích / model…")
        for wdg in (self.f_prov, self.f_state):
            wdg.currentIndexChanged.connect(lambda *_: self._fill_ledger())
        self.f_text.textChanged.connect(lambda *_: self._fill_ledger())
        fr.addWidget(QLabel("Nhà cung cấp"))
        fr.addWidget(self.f_prov)
        fr.addWidget(QLabel("Trạng thái"))
        fr.addWidget(self.f_state)
        fr.addWidget(self.f_text, 1)
        lay.addLayout(fr)
        sp = QSplitter(Qt.Orientation.Vertical)
        self.led = QTableWidget(0, 8)
        self.led.setHorizontalHeaderLabels(["Thời gian", "Tác vụ", "Nhà cung cấp", "Model", "Phê duyệt",
                                            "Dự kiến (ước tính)", "Thực tế (nhà cung cấp báo)", "Kết quả / lý do"])
        self.led.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.led.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.led.setWordWrap(True)
        self.led.horizontalHeader().setStretchLastSection(True)
        for i, wd in enumerate((135, 220, 95, 120, 90, 190, 150)):
            self.led.setColumnWidth(i, wd)
        self.led.itemSelectionChanged.connect(self._ledger_detail)
        sp.addWidget(self.led)
        self.led_detail = QPlainTextEdit()
        self.led_detail.setReadOnly(True)
        self.led_detail.setPlaceholderText("Chọn 1 tác vụ để xem chi tiết (không có API key, không có nội dung gửi đi).")
        sp.addWidget(self.led_detail)
        sp.setSizes([430, 170])
        lay.addWidget(sp, 1)
        self.tabs.addTab(w, "Sổ chi phí")

    # ------------------------------------------------------------------ dữ liệu
    def _bg(self, tag, fn):
        def run():
            try:
                self.br.done.emit(tag, fn(), None)
            except Exception as e:                # báo lỗi lên giao diện
                self.br.done.emit(tag, None, e)
        th = threading.Thread(target=run, daemon=True)
        self._threads = [t for t in getattr(self, "_threads", []) if t.is_alive()] + [th]
        th.start()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """Chờ các luồng nền đọc trạng thái xong (đóng ứng dụng / kiểm thử)."""
        import time as _t
        end = _t.time() + timeout
        for th in getattr(self, "_threads", []):
            th.join(max(0.0, end - _t.time()))
        return not any(t.is_alive() for t in getattr(self, "_threads", []))

    def refresh(self, keep_msg: bool = False):
        self.b_refresh.setEnabled(False)
        if not keep_msg:
            self.status.setText("Đang đọc trạng thái…")

        def work():
            from ..ai_hub import keys as K
            from ..ai_hub import providers as PV
            from ..ai_hub import router as RT
            from ..commands_aihub import ai_usage
            from ..util import load_config
            provs = PV.all_providers()
            cfg = load_config()
            return {"providers": [p.row() for p in provs], "routing": RT.plan_table(provs),
                    "defaults": {t: RT.default_for(t) for t in PV.TASKS}, "usage": ai_usage(None, 2000)["rows"],
                    "keys": {k["provider"]: k for k in K.all_status()}, "plain": K.plaintext_in_config(),
                    "backups": K.plaintext_backups(), "timeouts": cfg.get("ai_timeouts") or {},
                    "vl_timeout": ((cfg.get("quick_edit") or {}).get("vl_timeout") or 180)}
        self._bg("refresh", work)

    def _done(self, tag, res, err):
        self.b_refresh.setEnabled(True)
        self.b_check.setEnabled(True)
        if err:
            self.status.setText(f"Lỗi: {err}")
            return
        if tag == "refresh":
            self.data = res
            self._fill_sources()
            self._fill_routing()
            self._fill_ledger()
            self._banner()
            self.status.setText("Đã đọc trạng thái (không gọi API tính phí).")
        elif tag == "check":
            self.status.setText(f"{res.get('name')}: {res.get('state_label')} — {res.get('detail')}"
                                + (f" ({res.get('skipped')})" if res.get("skipped") else ""))
            self.refresh(keep_msg=True)

    def _banner(self):
        d = self.data
        msg = []
        if d["plain"]:
            msg.append("Key đang lưu dạng CHỮ THƯỜNG trong config.json: " + ", ".join(d["plain"])
                       + " — bấm 'Mã hóa key cũ' (tab Nguồn AI) để chuyển sang file mã hóa DPAPI.")
        if d["backups"]:
            msg.append("File sao lưu cấu hình cũ còn key chữ thường (KLACUT không tự xóa): "
                       + ", ".join(b["file"] for b in d["backups"]) + ". Bạn có thể tự xóa sau khi đã mã hóa key.")
        self.banner.setText("\n".join(msg))
        self.banner.setVisible(bool(msg))
        self.b_migrate.setEnabled(bool(d["plain"]))

    def _fill_sources(self):
        from ..ai_hub.providers import TASKS
        self.rows = self.data["providers"]
        keys = self.data["keys"]
        self.tbl.setRowCount(len(self.rows))
        for r, p in enumerate(self.rows):
            k = keys.get(p["id"])
            state = p["state_label"] + (f"\nkey {k['masked']}" if k and k.get("masked") else "")
            vals = [p["name"], WHERE.get(p["where"], p["where"]), "Có" if p["paid"] else "Không", state,
                    "\n".join(f"• {TASKS.get(t, t)}" for t in p["tasks"]), "\n".join(map(str, p["models"])) or "—",
                    "\n".join(x for x in (p["limits"], f"chờ {int(p['timeout_s'])} s" if p["timeout_s"] else "",
                                          f"hủy: {p['cancellable']}" if p["cancellable"] else "") if x),
                    p["cost"] or "—"]
            for c, val in enumerate(vals):
                self.tbl.setItem(r, c, _item(val, COLORS.get(p["state"]) if c == 3 else None))
        self.tbl.resizeRowsToContents()
        self._selected()

    def _cur(self) -> dict | None:
        r = self.tbl.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _selected(self):
        p = self._cur()
        cloud_key = bool(p and p["id"] in ("gemini", "anthropic", "openai", "elevenlabs"))
        self.b_key.setEnabled(cloud_key)
        self.b_revoke.setEnabled(cloud_key and bool((self.data["keys"].get(p["id"]) or {}).get("source")))
        self.b_check.setEnabled(p is not None)
        if not p:
            self.detail.setText("Chọn 1 dòng.")
            return
        from ..ai_hub.providers import TASKS
        k = self.data["keys"].get(p["id"]) or {}
        src = {"dpapi": "file mã hóa Windows DPAPI (~/.klacut/secrets)", "plaintext_config":
               "config.json dạng CHỮ THƯỜNG — nên mã hóa", None: "chưa có"}.get(k.get("source"), k.get("source"))
        self.detail.setText(
            f"<b>{p['name']}</b> · {WHERE.get(p['where'])} · {'có thể tính phí' if p['paid'] else 'không tính phí'}<br>"
            f"Trạng thái: {p['state_label']} — {p['detail']}"
            + (f"<br>Kiểm tra lúc: {p['checked']}" if p.get("checked") else "")
            + "<br>Tác vụ: " + "; ".join(f"{TASKS.get(t, t)} ({d})" for t, d in p["tasks"].items())
            + (f"<br>API key: {k.get('masked') or ''} · lưu ở: {src}" if cloud_key else "")
            + (f"<br><span style='color:#F25555'>{k['error']}</span>" if k.get("error") else "")
            + f"<br>Xác thực: {p['auth']}<br>Chi phí: {p['cost']}")

    def _fill_routing(self):
        from ..ai_hub.providers import TASKS
        self.route.setRowCount(len(TASKS))
        self.tasks = list(TASKS)
        for r, t in enumerate(self.tasks):
            rt = next(x for x in self.data["routing"] if x["task"] == t)
            self.route.setItem(r, 0, _item(TASKS[t]))
            cb = QComboBox()
            cb.setMinimumWidth(280)
            cand = [p for p in self.rows if t in p["tasks"]]
            cb.addItem("Tự động: Local theo thứ tự ưu tiên", None)
            for p in cand:
                cb.addItem(p["name"] + ("  (cloud – hỏi phí mỗi lần)" if p["paid"] else ""), p["id"])
            if not cand:
                cb.setEnabled(False)
                cb.setToolTip("Chưa có nguồn AI nào trong KLACUT làm được tác vụ này")
            cur = self.data["defaults"].get(t)
            cb.setCurrentIndex(max(cb.findData(cur), 0))
            self.route.setCellWidget(r, 1, cb)
            ok = rt["local"] or ("Chưa có nguồn Local" if not rt["local_problem"] else rt["local_problem"])
            self.route.setItem(r, 2, _item(ok, "#3DDC84" if rt["local"] else "#F2B155"))
            self.route.setItem(r, 3, _item(", ".join(rt["cloud"]) or "—"))
        self.route.resizeRowsToContents()
        to = self.data["timeouts"]
        from ..ai_hub.cost import DEFAULT_TIMEOUTS
        self.to_spin["vl"].setValue(int(self.data["vl_timeout"]))
        for pid in ("gemini", "anthropic", "openai"):
            self.to_spin[pid].setValue(int(to.get(pid) or DEFAULT_TIMEOUTS[pid]))

    def save_routing(self):
        from ..ai_hub import router as RT
        from ..util import load_config, save_config
        try:
            for r, t in enumerate(self.tasks):
                cb = self.route.cellWidget(r, 1)
                if cb is not None and cb.isEnabled():
                    if cb.currentData() != self.data["defaults"].get(t):
                        RT.set_default(t, cb.currentData())
            cfg = load_config()
            cfg["ai_timeouts"] = {pid: self.to_spin[pid].value() for pid in ("gemini", "anthropic", "openai")}
            cfg.setdefault("quick_edit", {})["vl_timeout"] = self.to_spin["vl"].value()
            save_config(cfg)
        except Exception as e:
            QMessageBox.warning(self, "Lưu", str(e))
            return
        self.status.setText("Đã lưu nguồn mặc định và thời gian chờ. Cloud mặc định vẫn hỏi duyệt phí từng lần.")
        self.refresh(keep_msg=True)

    # ------------------------------------------------------------------ sổ chi phí
    def _tasks_from_ledger(self) -> list:
        by: dict = {}
        order = []
        for x in self.data["usage"]:
            tid = x.get("id") or f"_{len(order)}"
            if tid not in by:
                by[tid] = {"id": tid, "t": x.get("t"), "purpose": x.get("purpose"), "provider": x.get("provider"),
                           "model": x.get("model"), "units": x.get("units"), "estimate": x.get("estimate"),
                           "approval": None, "result": None, "reason": None, "actual": None, "events": []}
                order.append(tid)
            d = by[tid]
            d["events"].append({k: v for k, v in x.items() if k not in ("data",)})
            ev = x.get("event")
            if ev in ("approved", "denied", "blocked", "blocked_no_ui"):
                d["approval"] = ev
                if ev != "approved":
                    d["reason"] = x.get("reason") or d["reason"]
            if ev in ("completed", "error", "unknown", "finished"):
                d["result"] = ev
                d["actual"] = x.get("actual")
                d["reason"] = x.get("reason") or d["reason"]
            if ev == "processing" and not d["result"]:
                d["result"] = "processing"
        return [by[t] for t in reversed(order)]

    def _fill_ledger(self):
        if not hasattr(self, "data"):
            return
        rows = self._tasks_from_ledger()
        provs = sorted({r["provider"] for r in rows if r["provider"]})
        for cb, items in ((self.f_prov, provs), (self.f_state, ["approved", "denied", "blocked", "completed", "error",
                                                                 "unknown", "processing"])):
            cur = cb.currentData()
            cb.blockSignals(True)
            cb.clear()
            cb.addItem("Tất cả", None)
            for x in items:
                cb.addItem(EVENT.get(x, x), x)
            cb.setCurrentIndex(max(cb.findData(cur), 0))
            cb.blockSignals(False)
        fp, fs, ft = self.f_prov.currentData(), self.f_state.currentData(), self.f_text.text().strip().lower()
        sel = [r for r in rows if (not fp or r["provider"] == fp) and (not fs or fs in (r["approval"], r["result"]))
               and (not ft or ft in f"{r['purpose']} {r['model']}".lower())]
        self.led_rows = sel
        self.led.setRowCount(len(sel))
        for i, r in enumerate(sel):
            act = r["actual"]
            act_s = ", ".join(f"{k} {v:,}" for k, v in act.items()) if isinstance(act, dict) and act else "—"
            res = EVENT.get(r["result"], r["result"] or "—") + (f": {r['reason']}" if r.get("reason") else "")
            col = {"approved": "#3DDC84", "denied": "#98A3B3", "blocked": "#F25555"}.get(r["approval"])
            vals = [r["t"], r["purpose"], r["provider"], r["model"], EVENT.get(r["approval"], r["approval"] or "—"),
                    (r["units"] or "") + (f"\n{r['estimate']}" if r.get("estimate") else "\n(không quy ra tiền)"),
                    act_s, res]
            for c, val in enumerate(vals):
                self.led.setItem(i, c, _item(val, col if c == 4 else None))
        self.led.resizeRowsToContents()

    def _ledger_detail(self):
        r = self.led.currentRow()
        if 0 <= r < len(getattr(self, "led_rows", [])):
            self.led_detail.setPlainText(json.dumps(self.led_rows[r]["events"], ensure_ascii=False, indent=1))

    # ------------------------------------------------------------------ hành động
    def check_selected(self):
        p = self._cur()
        if not p:
            QMessageBox.information(self, "Kiểm tra", "Chọn 1 dòng nguồn AI trước.")
            return
        net = False
        if p["where"] == "cloud" and p["paid"]:
            if p["state"] == "no_key":
                QMessageBox.information(self, "Kiểm tra", f"{p['name']}: chưa có API key.")
                return
            box = QMessageBox(QMessageBox.Icon.Question, "Kiểm tra kết nối cloud",
                              f"Kiểm tra {p['name']}: KLACUT gửi API key tới nhà cung cấp để LIỆT KÊ model / hạn mức "
                              "(không tạo nội dung). Đây là lệnh đọc danh sách — không phải lệnh tạo nội dung tính theo "
                              "token / ký tự; KLACUT chưa xác minh được trang giá chính thức của mọi nhà cung cấp, nên "
                              "hỏi bạn trước. Tiếp tục?",
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return
            net = True
        self.b_check.setEnabled(False)
        self.status.setText(f"Đang kiểm tra {p['name']}…")

        def work():
            from ..commands_aihub import ai_provider_check
            return ai_provider_check(None, p["id"], network=net)
        self._bg("check", work)

    def set_key(self):
        p = self._cur()
        if not p:
            return
        key, ok = QInputDialog.getText(self, f"API key – {p['name']}", "Dán API key (không hiện lại sau khi lưu):",
                                       QLineEdit.EchoMode.Password)
        if not ok or not key.strip():
            return
        from ..ai_hub import keys as K
        try:
            st = K.set_key(p["id"], key)
        except Exception as e:
            QMessageBox.warning(self, "API key", str(e))
            return
        self.status.setText(f"Đã lưu key {p['name']} {st.get('masked')} (mã hóa). Bấm 'Kiểm tra kết nối' để xác minh.")
        self.refresh(keep_msg=True)

    def revoke_key(self):
        p = self._cur()
        if not p:
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "Thu hồi API key",
                          f"Xóa API key {p['name']} khỏi KLACUT?\nKey vẫn còn hiệu lực ở phía nhà cung cấp cho tới khi "
                          "bạn xóa nó trên trang quản lý của họ.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        from ..ai_hub import keys as K
        r = K.revoke(p["id"])
        extra = (" Vẫn còn trong biến môi trường: " + ", ".join(r["still_in_env"])) if r["still_in_env"] else ""
        self.status.setText(f"Đã xóa key {p['name']} khỏi KLACUT ({', '.join(r['removed']) or 'không có'}).{extra}")
        self.refresh(keep_msg=True)

    def migrate_keys(self):
        from ..ai_hub import keys as K
        box = QMessageBox(QMessageBox.Icon.Question, "Mã hóa key cũ",
                          "Chuyển key đang lưu chữ thường trong config.json sang file mã hóa Windows DPAPI.\n"
                          "Thứ tự: mã hóa → đọc lại khớp → lưu bản khôi phục (mã hóa) → mới xóa bản chữ thường. "
                          "Lỗi ở bước nào thì config giữ nguyên. Tiếp tục?",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            r = K.migrate()
        except Exception as e:
            QMessageBox.warning(self, "Mã hóa key", str(e))
            return
        self.status.setText(f"Đã mã hóa: {', '.join(r['migrated']) or 'không có'}. Bản khôi phục: {r.get('recovery')}")
        self.refresh(keep_msg=True)
