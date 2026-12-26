"""Voice Studio — ĐÁNH GIÁ GIỌNG SAU HUẤN LUYỆN (Phase 3a.1-C). Chỉ nghe / so sánh / chấm — KHÔNG đụng dựng video, timeline,
xuất video hay AI Remake; KHÔNG tự đổi giọng lồng tiếng đang dùng.

- Chọn giọng: thật (câu đã thu gần nhất) · clone tức thì (như Phase 3a) · clone + từ điển · LoRA + từ điển (chọn checkpoint)
- Gõ câu bất kỳ -> tạo giọng ở tiến trình riêng (môi trường vieneu / voicetrain, ngoại tuyến), xem thời gian tạo, RTF,
  thuật ngữ đã áp + phiên âm
- So sánh A/B 2 bản đã tạo: cân âm lượng (một hệ số, không méo), nghe mù tùy chọn — chỉ ghi nhật ký
- Từ điển phát âm: sửa, lưu phiên bản mới, hoàn tác
- Trạng thái LoRA: xem chỉ số + checkpoint; "đã nghiệm thu" / "quay lại giọng cũ" chỉ đổi sổ đăng ký, lồng tiếng CHƯA đọc nó
- Chọn giọng A/B/C: nghe cùng câu ở clone + từng checkpoint LoRA (đã tạo sẵn bằng `ckpt-eval`), cân âm lượng, nghe mù,
  có giọng thật làm mốc; phiếu chọn lưu cạnh âm thanh — KHÔNG đổi giọng mặc định
"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    HAVE_MM = True
except Exception:
    HAVE_MM = False

from .audio_device import ensure_default, follow_default
from ..util import home_dir
from ..voicestudio import audio_qc as Q
from ..voicestudio import lexicon as LX
from ..voicestudio import quality as QL
from ..voicestudio import store as VS
from ..voicestudio import vi_text as V

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "tools" / "voicetrain" / "zt_preview_worker.py"
MODES = {"real": "Giọng THẬT (câu đã thu gần nhất)", "clone_nolex": "Clone tức thì (hiện tại, Phase 3a)",
         "clone": "Clone tức thì + từ điển phát âm", "lora": "LoRA + từ điển phát âm"}
SAMPLE = "Áo KLACUT Comfort mã ZT012 size L đang giảm còn một trăm năm mươi nghìn, cả nhà chốt sớm nha."


def _btn(text, fn, tip=""):
    b = QPushButton(text)
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: fn())
    return b


def env_python(name: str) -> str:
    o = os.environ.get("KLACUT_PREVIEW_PYTHON")                      # chỉ dùng cho KIỂM THỬ (worker giả có nhãn rõ)
    if o:
        return o
    return str(home_dir() / "envs" / name / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


def worker_script() -> str:
    return os.environ.get("KLACUT_PREVIEW_WORKER") or str(WORKER)


def training_dir(vp: VS.VoiceProfile) -> Path:
    return vp.dir / "training"


def runs(vp: VS.VoiceProfile) -> dict:
    f = training_dir(vp) / "runs.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"runs": {}, "active": None, "history": []}


def adapters(vp: VS.VoiceProfile) -> list[tuple[str, str]]:
    """[(nhãn, thư mục adapter)] của các lượt KHÔNG bị bỏ: best / final / từng checkpoint."""
    out = []
    for rid, r in sorted(runs(vp)["runs"].items(), reverse=True):
        if r.get("discarded"):
            continue
        d = Path(r["dir"])
        st = json.loads((d / "state.json").read_text(encoding="utf-8")) if (d / "state.json").exists() else {}
        name = r.get("name") or rid
        best = (st.get("best") or {})
        if (d / "best_adapter" / "adapter_config.json").exists():
            out.append((f"{name} · TỐT NHẤT (bước {best.get('step')}, val {best.get('val_loss')})", str(d / "best_adapter")))
        if (d / "final_adapter" / "adapter_config.json").exists():
            out.append((f"{name} · cuối (bước {st.get('step')})", str(d / "final_adapter")))
        for c in sorted((d / "checkpoints").glob("ckpt-*")):
            if (c / "COMPLETE").exists():
                out.append((f"{name} · {c.name}", str(c)))
    return out


def nearest_real(vp: VS.VoiceProfile, text: str) -> tuple[str, str, float] | None:
    d, best = vp.data(), None
    for s in vp.script():
        e = d["sentences"].get(s["id"]) or {}
        if not e.get("chosen"):
            continue
        sim = V.similar(text, s["text"])
        if best is None or sim > best[2]:
            best = (s["id"], e["chosen"], sim)
    return best


class VoiceEvalDialog(QDialog):
    def __init__(self, vp: VS.VoiceProfile, parent=None):
        super().__init__(parent)
        self.vp = vp
        self.setWindowTitle("Đánh giá giọng AI sau huấn luyện — chỉ nghe thử, không đổi video / lồng tiếng")
        self.resize(1200, 780)
        self.clips: list[dict] = []
        self.proc: QProcess | None = None
        self.player = self.audio_out = None
        if HAVE_MM:
            self.player = QMediaPlayer(self)
            self.audio_out = follow_default(QAudioOutput(self))
            self.player.setAudioOutput(self.audio_out)
        self.out_dir = training_dir(vp) / "eval" / "nghe_thu"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.lexstore = LX.Store(home_dir() / "voice_lexicon")
        self.lexstore.ensure()
        root = QVBoxLayout(self)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        root.addWidget(self.banner)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)
        tabs.addTab(self._tab_listen(), "Nghe thử & so sánh")
        tabs.addTab(self._tab_lexicon(), "Từ điển phát âm")
        tabs.addTab(self._tab_abc(), "Chọn giọng tốt nhất (A/B/C)")
        tabs.addTab(self._tab_lora(), "LoRA: chỉ số & quay lại")
        self.refresh_status()

    # ------------------------------------------------------------ tab nghe thử
    def _tab_listen(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Câu cần đọc (gõ tùy ý):"))
        self.text = QPlainTextEdit(SAMPLE)
        self.text.setMaximumHeight(90)
        v.addWidget(self.text)
        r = QHBoxLayout()
        self.mode = QComboBox()
        for k, lab in MODES.items():
            self.mode.addItem(lab, k)
        r.addWidget(self.mode)
        self.adapter = QComboBox()
        self.adapter.setMinimumWidth(420)
        r.addWidget(QLabel("Checkpoint LoRA:"))
        r.addWidget(self.adapter, 1)
        self.b_gen = _btn("Tạo / phát giọng này", self.generate)
        r.addWidget(self.b_gen)
        r.addWidget(_btn("Tạo cả 4 giọng", self.generate_all, "Thật · clone · clone+từ điển · LoRA cho cùng câu"))
        v.addLayout(r)
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentRowChanged.connect(lambda *_: self.show_clip())
        sp.addWidget(self.list)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        sp.addWidget(self.detail)
        sp.setSizes([560, 600])
        v.addWidget(sp, 1)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("▶ Nghe bản chọn", self.play_selected))
        r2.addWidget(_btn("■ Dừng", self.stop))
        self.blind = QCheckBox("Nghe mù (ẩn tên giọng)")
        r2.addWidget(self.blind)
        r2.addWidget(_btn("So sánh A/B 2 bản đã chọn (cân âm lượng)", self.ab))
        r2.addStretch(1)
        self.status = QLabel("")
        r2.addWidget(self.status)
        v.addLayout(r2)
        return w

    def _fill_adapters(self):
        self.adapter.clear()
        act = (runs(self.vp).get("active") or {}).get("adapter")
        for lab, path in adapters(self.vp):
            self.adapter.addItem(lab + (" · ✔ ĐÃ NGHIỆM THU" if act and path == act else ""), path)
        if act and self.adapter.findData(act) >= 0:                  # mặc định chọn bản đã nghiệm thu
            self.adapter.setCurrentIndex(self.adapter.findData(act))
        if not self.adapter.count():
            self.adapter.addItem("(chưa có LoRA nào — chưa huấn luyện)", "")

    def _request(self, mode: str, text: str) -> dict:
        lexv = self.lexstore.active_version()
        return {"mode": mode, "text": text, "training_dir": str(training_dir(self.vp)), "profile_id": self.vp.id,
                "lexicon": str(self.lexstore.path(lexv)) if mode != "clone_nolex" else None, "lexicon_version": lexv,
                "adapter": self.adapter.currentData() if mode == "lora" else None, "seed": 1234,
                "out": str(self.out_dir / f"{time.strftime('%H%M%S')}_{mode}_{len(self.clips) + 1}.wav")}

    def generate(self, mode: str | None = None, queue: list | None = None):
        mode = mode or self.mode.currentData()
        text = self.text.toPlainText().strip()
        if not text:
            return
        self._queue = queue or []
        if mode == "real":
            self._add_real(text)
            return self._next()
        if mode == "lora" and not self.adapter.currentData():
            QMessageBox.information(self, "LoRA", "Chưa có checkpoint LoRA nào.")
            return self._next()
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.information(self, "Đang tạo giọng", "Đang tạo một bản — chờ xong nhé.")
            return
        req = self._request(mode, text)
        rf = self.out_dir / f"req_{len(self.clips) + 1}.json"
        rf.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
        env = QProcessEnvironment.systemEnvironment()
        for k, val in (("HF_HOME", str(home_dir() / "models" / "hf")), ("HF_HUB_OFFLINE", "1"), ("TRANSFORMERS_OFFLINE", "1"),
                       ("PYTHONUTF8", "1"), ("PYTHONIOENCODING", "utf-8"), ("KLACUT_HOME", str(home_dir()))):
            env.insert(k, val)
        p = QProcess(self)
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(str(WORKER.parent))
        p.finished.connect(lambda code, _st, p=p, req=req: self._done(p, code, req))
        self.proc = p
        self._t0 = time.time()
        self.status.setText(f"Đang tạo: {MODES[mode]}…")
        p.start(env_python("voicetrain" if mode == "lora" else "vieneu"), ["-X", "utf8", worker_script(), str(rf)])

    def generate_all(self):
        self.generate("real", ["clone_nolex", "clone", "lora"])

    def _next(self):
        if getattr(self, "_queue", None):
            m = self._queue.pop(0)
            self.generate(m, self._queue)

    def _done(self, p: QProcess, code: int, req: dict):
        out = bytes(p.readAllStandardOutput()).decode("utf-8", "replace")
        err = bytes(p.readAllStandardError()).decode("utf-8", "replace")
        res = next((json.loads(l) for l in reversed(out.strip().splitlines()) if l.strip().startswith("{")), None)
        if code != 0 or not res or not res.get("ok"):
            self.status.setText("Lỗi tạo giọng")
            QMessageBox.warning(self, "Tạo giọng lỗi", ((res or {}).get("error") or err[-1500:] or f"mã {code}"))
            return self._next()
        clip = {**res, "mode": req["mode"], "text": req["text"], "wall_seconds": round(time.time() - self._t0, 1),
                "lexicon_version": req["lexicon_version"] if req["mode"] != "clone_nolex" else None}
        self._add_clip(clip)
        self.status.setText(f"Xong: {MODES[req['mode']]} · tạo {res['gen_seconds']}s cho {res['seconds']}s âm thanh")
        self._next()

    def _add_real(self, text: str):
        nr = nearest_real(self.vp, text)
        if not nr:
            QMessageBox.information(self, "Giọng thật", "Chưa có câu nào đã duyệt.")
            return
        sid, tid, sim = nr
        path = self.vp.export_take_temp(sid, tid)
        self._add_clip({"mode": "real", "out": str(path), "text": self.vp.sentence(sid)["text"], "sid": sid,
                        "similarity_to_input": round(sim, 3), "seconds": round(self.vp.take(sid, tid)["metrics"]["duration"], 2)})

    def _add_clip(self, clip: dict):
        self.clips.append(clip)
        it = QListWidgetItem(self._label(len(self.clips) - 1))
        it.setData(Qt.ItemDataRole.UserRole, len(self.clips) - 1)
        self.list.addItem(it)
        self.list.setCurrentItem(it)
        self.play(clip["out"])

    def _label(self, i: int) -> str:
        c = self.clips[i]
        name = f"Bản {i + 1}" if self.blind.isChecked() else MODES[c["mode"]]
        extra = "" if c["mode"] == "real" else f" · tạo {c.get('gen_seconds')}s · RTF {c.get('rtf')}"
        return f"#{i + 1} {name} · {c.get('seconds')}s{extra}"

    def show_clip(self):
        it = self.list.currentItem()
        if not it:
            return
        c = self.clips[it.data(Qt.ItemDataRole.UserRole)]
        if c["mode"] == "real":
            self.detail.setPlainText(f"Bản thu THẬT gần nhất: {c['sid']} (giống câu bạn gõ {c['similarity_to_input']:.0%})\n"
                                     f"Lời: {c['text']}")
            return
        lines = [f"Giọng: {MODES[c['mode']]}" + (f"\nCheckpoint: {c.get('adapter')}" if c.get("adapter") else ""),
                 f"Từ điển: {'v%04d' % c['lexicon_version'] if c.get('lexicon_version') else 'KHÔNG (cách đọc mặc định VieNeu)'}",
                 f"Thời gian tạo: {c.get('gen_seconds')} s cho {c.get('seconds')} s âm thanh (RTF {c.get('rtf')}) · nạp mô hình "
                 f"{c.get('load_seconds')} s · cả lượt {c.get('wall_seconds')} s",
                 f"RAM đỉnh {c.get('peak_rss_mb')} MB · VRAM đỉnh {c.get('peak_vram_gb')} GB · câu mẫu giọng {c.get('reference')}",
                 "", "Thuật ngữ đọc theo từ điển:"]
        lines += [f"  {h['src']}  ->  {h['out']}   [{h['rule']}]" for h in c.get("hits") or []] or ["  (không có)"]
        lines += ["", "Văn bản đưa vào bộ chuẩn hóa:", f"  {c.get('lexicon_input')}", "", "Phiên âm (đưa vào mô hình):"]
        lines += [f"  {p}" for p in c.get("phones") or []]
        self.detail.setPlainText("\n".join(lines))

    def play(self, path: str):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.play()

    def play_selected(self):
        it = self.list.currentItem()
        if it:
            self.play(self.clips[it.data(Qt.ItemDataRole.UserRole)]["out"])

    def stop(self):
        if self.player:
            self.player.stop()

    def _leveled(self, i: int) -> str:
        c = self.clips[i]
        pcm = Q.decode_any(c["out"])
        lvl = Q.analyze(pcm, "")["speech_level_db"]
        pcm2, _ = QL.normalize_gain(pcm, lvl)
        p = self.out_dir / f"_ab_{i + 1}.wav"
        p.write_bytes(Q.pcm_to_wav(pcm2))
        return str(p)

    def ab(self):
        sel = [it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems()]
        if len(sel) != 2:
            QMessageBox.information(self, "A/B", "Chọn đúng 2 bản trong danh sách (giữ Ctrl để chọn nhiều).")
            return
        pair = list(sel)
        if self.blind.isChecked():
            random.shuffle(pair)
        dlg = QDialog(self)
        dlg.setWindowTitle("So sánh A/B (đã cân âm lượng)")
        v = QVBoxLayout(dlg)
        names = ["A", "B"] if self.blind.isChecked() else [MODES[self.clips[i]["mode"]] for i in pair]
        paths = [self._leveled(i) for i in pair]
        v.addWidget(QLabel(f"<b>A</b>: {names[0]}<br><b>B</b>: {names[1]}<br>Âm lượng đã cân về cùng mức (một hệ số, không méo)."))
        h = QHBoxLayout()
        h.addWidget(_btn("▶ A", lambda: self.play(paths[0])))
        h.addWidget(_btn("▶ B", lambda: self.play(paths[1])))
        res = QLabel("")
        for tag, idx in (("A", 0), ("B", 1)):
            h.addWidget(_btn(f"{tag} giống tôi + tự nhiên hơn", lambda idx=idx: self._ab_pick(pair, idx, res)))
        h.addWidget(_btn("Ngang nhau", lambda: self._ab_pick(pair, None, res)))
        v.addLayout(h)
        v.addWidget(res)
        dlg.resize(640, 180)
        dlg.exec()

    def _ab_pick(self, pair, idx, lab: QLabel):
        a, b = (MODES[self.clips[i]["mode"]] for i in pair)
        win = "ngang nhau" if idx is None else MODES[self.clips[pair[idx]]["mode"]]
        self.vp.log_event(f"Nghe A/B giọng AI: '{a}' vs '{b}' -> chọn {win}")
        lab.setText(f"Đã ghi: A = {a}, B = {b} -> bạn chọn: {win}")

    # ------------------------------------------------------------ tab chọn giọng A/B/C
    def _tab_abc(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.abc_info = QLabel("")
        self.abc_info.setWordWrap(True)
        v.addWidget(self.abc_info)
        r = QHBoxLayout()
        self.abc_run = QComboBox()
        self.abc_run.setMinimumWidth(320)
        self.abc_run.currentIndexChanged.connect(lambda *_: self.abc_load())
        r.addWidget(QLabel("Bộ nghe:"))
        r.addWidget(self.abc_run)
        self.abc_take = QComboBox()
        for k in (1, 2, 3):
            self.abc_take.addItem(f"Lần tạo {k}", k)
        self.abc_take.currentIndexChanged.connect(lambda *_: self.abc_show())
        r.addWidget(self.abc_take)
        self.abc_blind = QCheckBox("Nghe mù (ẩn tên giọng)")
        self.abc_blind.setChecked(True)
        self.abc_blind.toggled.connect(lambda *_: self.abc_show())
        r.addWidget(self.abc_blind)
        r.addWidget(_btn("▶ Giọng THẬT (mẫu)", self.abc_play_real, "Một câu bạn đã thu (tập kiểm tra), đã cân âm lượng"))
        r.addStretch(1)
        v.addLayout(r)
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.abc_list = QListWidget()
        self.abc_list.currentRowChanged.connect(lambda *_: self.abc_show())
        sp.addWidget(self.abc_list)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.abc_text = QLabel("")
        self.abc_text.setWordWrap(True)
        rv.addWidget(self.abc_text)
        self.abc_rows = QVBoxLayout()
        rv.addLayout(self.abc_rows)
        self.abc_note = QPlainTextEdit()
        self.abc_note.setPlaceholderText("Ghi chú (tùy chọn): đọc sai chữ nào, lặng, rè…")
        self.abc_note.setMaximumHeight(60)
        rv.addWidget(self.abc_note)
        r2 = QHBoxLayout()
        r2.addWidget(_btn("Ngang nhau / không chọn được", lambda: self.abc_pick(None)))
        r2.addWidget(_btn("■ Dừng", self.stop))
        r2.addWidget(_btn("Câu tiếp ▶", self.abc_next))
        rv.addLayout(r2)
        self.abc_status = QLabel("")
        self.abc_status.setWordWrap(True)
        rv.addWidget(self.abc_status)
        rv.addStretch(1)
        sp.addWidget(right)
        sp.setSizes([480, 700])
        v.addWidget(sp, 1)
        r3 = QHBoxLayout()
        r3.addWidget(_btn("Xem kết quả & bỏ mù", self.abc_results))
        r3.addStretch(1)
        v.addLayout(r3)
        self.abc = None
        self._real_i = 0
        self._fill_abc_runs()
        return w

    def _fill_abc_runs(self):
        self.abc_run.blockSignals(True)
        self.abc_run.clear()
        for m in sorted((training_dir(self.vp) / "eval").glob("ckpt_*/abc_manifest.json"), reverse=True):
            self.abc_run.addItem(m.parent.name, str(m))
        self.abc_run.blockSignals(False)
        if not self.abc_run.count():
            self.abc_info.setText("Chưa có bộ nghe A/B/C — chạy tools\\so_sanh_checkpoint_va_phat_am.bat trước.")
            return
        self.abc_load()

    def abc_load(self):
        mf = self.abc_run.currentData()
        if not mf:
            return
        man = json.loads(Path(mf).read_text(encoding="utf-8"))
        edir = Path(mf).parent
        votes_f = edir / "chon_giong.json"
        votes = json.loads(votes_f.read_text(encoding="utf-8")) if votes_f.exists() else {"votes": {}}
        hits = {}
        first = next(iter(man["systems"].values()))
        syn = Path(first["dir"]) / "synth.json"
        if syn.exists():
            for it in json.loads(syn.read_text(encoding="utf-8"))["items"]:
                if it["take"] == 1:
                    hits[it["id"]] = it.get("lexicon_hits") or []
        self.abc = {"man": man, "dir": edir, "votes_f": votes_f, "votes": votes, "hits": hits}
        self.abc_info.setText(f"<b>{len(man['systems'])} giọng AI</b> cho {len(man['sentences'])} câu · từ điển "
                              f"v{man.get('lexicon_version', 0):04d}. Âm lượng mọi bản được cân về cùng mức (một hệ số, không méo). "
                              "Chọn ở đây chỉ ghi phiếu — <b>không đổi giọng lồng tiếng</b>.")
        self.abc_list.blockSignals(True)
        self.abc_list.clear()
        for s in man["sentences"]:
            it = QListWidgetItem(self._abc_item_text(s))
            it.setData(Qt.ItemDataRole.UserRole, s["id"])
            self.abc_list.addItem(it)
        self.abc_list.blockSignals(False)
        self.abc_list.setCurrentRow(0)
        self.abc_show()

    def _abc_item_text(self, s: dict) -> str:
        done = s["id"] in (self.abc or {}).get("votes", {}).get("votes", {}) if self.abc else False
        return f"{'✔ ' if done else ''}{s['id']}  {s['text']}"

    def _abc_order(self, sid: str) -> list[str]:
        keys = list(self.abc["man"]["systems"])
        random.Random(f"{self.abc['man'].get('stamp')}:{sid}").shuffle(keys)
        return keys

    def _abc_sid(self) -> str | None:
        it = self.abc_list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def abc_show(self):
        if not self.abc:
            return
        while self.abc_rows.count():
            item = self.abc_rows.takeAt(0)
            lay = item.layout()
            if lay is not None:
                while lay.count():
                    wd = lay.takeAt(0).widget()
                    if wd is not None:
                        wd.setParent(None)                  # gỡ ngay khỏi giao diện (không chờ vòng sự kiện)
                        wd.deleteLater()
            elif item.widget() is not None:
                item.widget().deleteLater()
        sid = self._abc_sid()
        if not sid:
            return
        s = next(x for x in self.abc["man"]["sentences"] if x["id"] == sid)
        hits = self.abc["hits"].get(sid) or []
        self.abc_text.setText(f"<b>{sid}</b>: {s['text']}<br><i>Thuật ngữ đọc theo từ điển:</i> "
                              + (", ".join(f"{h['src']} ({h['rule']})" for h in hits) or "không có"))
        blind = self.abc_blind.isChecked()
        for k, key in enumerate(self._abc_order(sid) if blind else list(self.abc["man"]["systems"])):
            h = QHBoxLayout()
            name = f"Giọng {k + 1}" if blind else self.abc["man"]["systems"][key]["label"]
            h.addWidget(_btn(f"▶ {name}", lambda key=key: self.abc_play(key)))
            h.addWidget(_btn(f"Chọn {name} là tốt nhất", lambda key=key: self.abc_pick(key)))
            h.addStretch(1)
            self.abc_rows.addLayout(h)
        vote = self.abc["votes"]["votes"].get(sid)
        self.abc_status.setText(f"Câu này đã chọn (lần tạo {vote.get('take')})." if vote else "Chưa chọn câu này.")

    def _abc_file(self, key: str) -> Path:
        sid = self._abc_sid()
        return Path(self.abc["man"]["systems"][key]["dir"]) / f"{sid}_{self.abc_take.currentData()}.wav"

    def _level_to(self, src: str, dst: Path) -> str:
        pcm = Q.decode_any(str(src))
        lvl = Q.analyze(pcm, "")["speech_level_db"]
        pcm2, _ = QL.normalize_gain(pcm, lvl)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(Q.pcm_to_wav(pcm2))
        return str(dst)

    def abc_play(self, key: str):
        f = self._abc_file(key)
        if not f.exists():
            QMessageBox.information(self, "Thiếu file", f"Không có {f.name} cho giọng này.")
            return
        self.play(self._level_to(str(f), self.out_dir / "_abc" / f"{key}_{f.name}"))

    def abc_play_real(self):
        refs = (self.abc or {}).get("man", {}).get("real_refs") or []
        if not refs:
            return
        r = refs[self._real_i % len(refs)]
        self._real_i += 1
        src = self.vp.export_take_temp(r["sid"], r["tid"])
        self.play(self._level_to(str(src), self.out_dir / "_abc" / f"real_{r['sid']}.wav"))
        self.abc_status.setText(f"Giọng THẬT mẫu ({r['sid']}): {r['text']}")

    def abc_pick(self, key: str | None):
        sid = self._abc_sid()
        if not self.abc or not sid:
            return
        blind = self.abc_blind.isChecked()
        self.abc["votes"]["votes"][sid] = {"pick": key, "take": self.abc_take.currentData(), "blind": blind,
                                           "order": self._abc_order(sid) if blind else list(self.abc["man"]["systems"]),
                                           "note": self.abc_note.toPlainText().strip(), "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
        VS._atomic(self.abc["votes_f"], self.abc["votes"])
        self.vp.log_event(f"Chọn giọng A/B/C {self.abc['dir'].name} {sid}: {key or 'ngang nhau'}")
        self.abc_note.clear()
        it = self.abc_list.currentItem()
        it.setText(self._abc_item_text(next(x for x in self.abc["man"]["sentences"] if x["id"] == sid)))
        self.abc_status.setText("Đã ghi phiếu cho câu này" + ("" if blind else " (không mù)") + ".")
        self.abc_next()

    def abc_next(self):
        r = self.abc_list.currentRow()
        if r + 1 < self.abc_list.count():
            self.abc_list.setCurrentRow(r + 1)

    def abc_tally(self) -> dict:
        votes = self.abc["votes"]["votes"]
        tally = {k: 0 for k in self.abc["man"]["systems"]}
        tie = 0
        for vte in votes.values():
            if vte["pick"] is None:
                tie += 1
            else:
                tally[vte["pick"]] = tally.get(vte["pick"], 0) + 1
        return {"n": len(votes), "ties": tie, "wins": tally,
                "blind_votes": sum(1 for vte in votes.values() if vte.get("blind"))}

    def abc_results(self):
        if not self.abc:
            return
        t = self.abc_tally()
        valid = t["n"] - t["ties"]
        lines = [f"Đã chấm {t['n']}/{len(self.abc['man']['sentences'])} câu (nghe mù: {t['blind_votes']}), ngang nhau {t['ties']}:"]
        for k, n in sorted(t["wins"].items(), key=lambda x: -x[1]):
            lab = self.abc["man"]["systems"][k]["label"]
            lines.append(f"  {lab}: {n} lần được chọn" + (f" ({n / valid:.0%} lượt hợp lệ)" if valid else ""))
        lines.append("\nĐây chỉ là phiếu nghe — giọng lồng tiếng KHÔNG đổi. Muốn dùng một checkpoint, chọn nó ở tab "
                     "'LoRA' và bấm nghiệm thu (phải gõ xác nhận).")
        self.vp.log_event(f"Xem kết quả chọn giọng A/B/C {self.abc['dir'].name}: {t}")
        QMessageBox.information(self, "Kết quả chọn giọng", "\n".join(lines))
        return t

    # ------------------------------------------------------------ tab từ điển
    def _tab_lexicon(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.lex_info = QLabel("")
        self.lex_info.setWordWrap(True)
        v.addWidget(self.lex_info)
        self.lex_tbl = QTableWidget(0, 6)
        self.lex_tbl.setHorizontalHeaderLabels(["Bật", "Mẫu chữ", "Kiểu (ipa/say)", "Phiên âm IPA / cách đọc", "Căn cứ", "id"])
        self.lex_tbl.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.lex_tbl, 1)
        self.codes_edit = QPlainTextEdit()
        self.codes_edit.setMaximumHeight(70)
        v.addWidget(QLabel("Tiền tố mã sản phẩm (cách nhau bởi dấu phẩy) — chỉ áp khi có chữ số liền sau, đọc TỪNG chữ số (giữ số 0 đầu):"))
        v.addWidget(self.codes_edit)
        self.sizes_edit = QPlainTextEdit()
        self.sizes_edit.setMaximumHeight(70)
        v.addWidget(QLabel("Cách đọc size (dạng S=ét, M=mờ, …) — chỉ áp khi gần chữ size / cỡ:"))
        v.addWidget(self.sizes_edit)
        r = QHBoxLayout()
        r.addWidget(_btn("Thêm thuật ngữ", self.lex_add))
        r.addWidget(_btn("Lưu thành phiên bản mới", self.lex_save))
        r.addWidget(_btn("Hoàn tác (về phiên bản trước)", self.lex_undo))
        self.lex_ver = QComboBox()
        r.addWidget(QLabel("Dùng phiên bản:"))
        r.addWidget(self.lex_ver)
        r.addWidget(_btn("Bật phiên bản này", self.lex_activate))
        r.addStretch(1)
        v.addLayout(r)
        v.addWidget(QLabel("Lưu ý: dataset_v2 + LoRA đã huấn luyện theo phiên bản từ điển lúc tạo dataset_v2. Đổi cách đọc KLACUT sau "
                           "khi huấn luyện có thể làm giọng LoRA đọc thuật ngữ đó kém hơn — nghe thử trước khi dùng."))
        return w

    def lex_load(self):
        lex = self.lexstore.load()
        self.lex_tbl.setRowCount(0)
        for t in lex["terms"]:
            r = self.lex_tbl.rowCount()
            self.lex_tbl.insertRow(r)
            on = QTableWidgetItem("")
            on.setCheckState(Qt.CheckState.Checked if t.get("enabled", True) else Qt.CheckState.Unchecked)
            self.lex_tbl.setItem(r, 0, on)
            vals = [t["pattern"], t["kind"], t.get("ipa") if t["kind"] == "ipa" else t.get("say"), t.get("evidence", ""), t["id"]]
            for k, val in enumerate(vals, 1):
                self.lex_tbl.setItem(r, k, QTableWidgetItem(val or ""))
        self.codes_edit.setPlainText(", ".join(lex["codes"]["prefixes"]))
        self.sizes_edit.setPlainText(", ".join(f"{k}={v}" for k, v in lex["sizes"]["readings"].items()))
        self.lex_ver.clear()
        for v in reversed(self.lexstore.versions()):
            self.lex_ver.addItem(f"v{v:04d}" + (" (đang dùng)" if v == lex["_version"] else ""), v)
        self.lex_info.setText(f"Từ điển đang dùng: v{lex['_version']:04d} · {lex.get('note', '')} · {lex.get('created', '')}")

    def lex_collect(self) -> dict:
        lex = self.lexstore.load()
        old = {t["id"]: t for t in lex["terms"]}
        terms = []
        for r in range(self.lex_tbl.rowCount()):
            g = lambda c: (self.lex_tbl.item(r, c).text().strip() if self.lex_tbl.item(r, c) else "")
            tid = g(5) or f"term{r + 1}"
            t = dict(old.get(tid, {}))
            t.update(id=tid, pattern=g(1), kind=g(2) or "ipa",
                     enabled=self.lex_tbl.item(r, 0).checkState() == Qt.CheckState.Checked, evidence=g(4))
            if t["kind"] == "ipa":
                t["ipa"] = g(3)
                t.pop("say", None)
            else:
                t["say"] = g(3)
                t.pop("ipa", None)
            terms.append(t)
        lex["terms"] = terms
        lex["codes"]["prefixes"] = [p.strip() for p in self.codes_edit.toPlainText().split(",") if p.strip()]
        rd = {}
        for part in self.sizes_edit.toPlainText().split(","):
            if "=" in part:
                k, val = part.split("=", 1)
                rd[k.strip()] = val.strip()
        lex["sizes"]["readings"] = rd
        return {k: v for k, v in lex.items() if not k.startswith("_")}

    def lex_add(self):
        r = self.lex_tbl.rowCount()
        self.lex_tbl.insertRow(r)
        on = QTableWidgetItem("")
        on.setCheckState(Qt.CheckState.Checked)
        self.lex_tbl.setItem(r, 0, on)
        for k, val in enumerate(["", "say", "", "thêm thủ công", f"user{r + 1}"], 1):
            self.lex_tbl.setItem(r, k, QTableWidgetItem(val))

    def lex_save(self):
        note, ok = QInputDialog.getText(self, "Lưu từ điển", "Ghi chú thay đổi (bắt buộc):")
        if not ok or not note.strip():
            return
        try:
            v = self.lexstore.save(self.lex_collect(), note.strip())
        except LX.LexiconError as e:
            QMessageBox.warning(self, "Từ điển không hợp lệ", str(e))
            return
        self.vp.log_event(f"Từ điển phát âm: lưu v{v:04d} — {note.strip()}")
        self.lex_load()

    def lex_undo(self):
        try:
            v = self.lexstore.undo()
        except LX.LexiconError as e:
            QMessageBox.information(self, "Hoàn tác", str(e))
            return
        self.vp.log_event(f"Từ điển phát âm: hoàn tác về v{v:04d}")
        self.lex_load()

    def lex_activate(self):
        v = self.lex_ver.currentData()
        if v:
            self.lexstore.activate(int(v), "chọn trong Voice Studio")
            self.vp.log_event(f"Từ điển phát âm: bật v{int(v):04d}")
            self.lex_load()

    # ------------------------------------------------------------ tab LoRA
    def _tab_lora(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.lora_info = QPlainTextEdit()
        self.lora_info.setReadOnly(True)
        v.addWidget(self.lora_info, 1)
        r = QHBoxLayout()
        r.addWidget(_btn("Đánh dấu checkpoint đang chọn là ĐÃ NGHIỆM THU…", self.accept_lora,
                         "Chỉ ghi vào sổ đăng ký sau khi bạn đã nghe. Lồng tiếng / dựng video CHƯA dùng LoRA."))
        r.addWidget(_btn("Quay lại giọng cũ (bỏ LoRA)", self.rollback))
        r.addWidget(_btn("Làm mới", self.refresh_status))
        r.addStretch(1)
        v.addLayout(r)
        return w

    def refresh_status(self):
        self._fill_adapters()
        self.lex_load()
        reg = runs(self.vp)
        act = reg.get("active")
        self.banner.setText(
            "<b>Giọng lồng tiếng đang dùng: clone tức thì VieNeu (Phase 3a)</b> — LoRA "
            + (f"đã được đánh dấu nghiệm thu ({Path(act['adapter']).parent.name}/{Path(act['adapter']).name}) nhưng "
               if act else "CHƯA được nghiệm thu; ")
            + "luồng lồng tiếng / dựng video chưa đọc LoRA (cần phê duyệt tích hợp riêng). Âm thanh nghe thử nằm trong hồ sơ "
              "giọng (giới hạn quyền).")
        lines = []
        for rid, r in sorted(reg["runs"].items(), reverse=True):
            d = Path(r["dir"])
            st = json.loads((d / "state.json").read_text(encoding="utf-8")) if (d / "state.json").exists() else {}
            lines.append(f"{rid} · {r.get('name')} · {st.get('state')} · bước {st.get('step')}/{st.get('total_steps')}"
                         + (" · ĐÃ BỎ" if r.get("discarded") else ""))
            if st.get("best"):
                b = st["best"]
                lines.append(f"    tốt nhất: bước {b.get('step')} · val loss {b.get('val_loss')} · acc_cb0 {b.get('val_acc_cb0')}")
            for k in ("stop_reason", "error", "vram_stop", "vram_peak_gb", "finished_at"):
                if st.get(k):
                    lines.append(f"    {k}: {st[k]}")
            ck = sorted(c.name for c in (d / "checkpoints").glob("ckpt-*")) if (d / "checkpoints").exists() else []
            if ck:
                lines.append(f"    checkpoint: {', '.join(ck)}")
        rep = sorted((ROOT / "docs" / "ai-remake" / "phase3a1C-lora-prep").glob("eval_abc_*.json"))
        if rep:
            e = json.loads(rep[-1].read_text(encoding="utf-8"))
            lines += ["", f"Đánh giá gần nhất ({rep[-1].name}):"]
            for k, s in e.get("systems", {}).items():
                sm = s["summary"]
                lines.append(f"  {k}: x-vector {sm['xvec_sim_mean']} · CER {sm['cer_mean']} · nhịp {sm['pace_ratio_sales']} · "
                             f"thuật ngữ { {t: x['rate'] for t, x in sm['terms'].items()} } · lỗi âm {sm['defect_files']}")
            ec = e.get("ecapa") or {}
            if ec.get("systems"):
                lines.append(f"  ECAPA độc lập: thật {ec['real_loo_mean']} · " +
                             " · ".join(f"{k} {v['mean']}" for k, v in ec["systems"].items()))
        lines += ["", "Lịch sử nghiệm thu / quay lại:"] + [f"  {h['t']}: {h.get('reason')}" for h in reg.get("history", [])]
        self.lora_info.setPlainText("\n".join(lines) or "Chưa có lượt huấn luyện nào.")

    def accept_lora(self):
        path = self.adapter.currentData()
        if not path:
            return
        txt, ok = QInputDialog.getText(self, "Nghiệm thu LoRA", "Chỉ đánh dấu sau khi BẠN đã nghe và hài lòng.\n"
                                       "Gõ: TOI DA NGHE  để xác nhận (lồng tiếng vẫn chưa dùng LoRA cho tới khi tích hợp):")
        if not ok or txt.strip().upper() != "TOI DA NGHE":
            return
        reg = runs(self.vp)
        rid = next((k for k, r in reg["runs"].items() if str(path).startswith(r["dir"])), None)
        reg["history"].append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "from": reg.get("active"),
                               "to": {"run": rid, "adapter": path}, "reason": "chủ giọng nghiệm thu trong Voice Studio"})
        reg["active"] = {"run": rid, "adapter": path, "since": time.strftime("%Y-%m-%dT%H:%M:%S")}
        VS._atomic(training_dir(self.vp) / "runs.json", reg)
        self.vp.log_event(f"Nghiệm thu LoRA: {path}")
        self.refresh_status()

    def rollback(self):
        reg = runs(self.vp)
        if not reg.get("active"):
            QMessageBox.information(self, "Quay lại", "Đang dùng giọng cũ (clone tức thì) rồi.")
            return
        reg["history"].append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "from": reg["active"], "to": None,
                               "reason": "quay lại giọng cũ (clone tức thì)"})
        reg["active"] = None
        VS._atomic(training_dir(self.vp) / "runs.json", reg)
        self.vp.log_event("Quay lại giọng cũ: bỏ đánh dấu LoRA")
        self.refresh_status()

    def release(self):
        """Nhả file âm thanh đang mở + dừng tiến trình tạo giọng (gọi khi đóng)."""
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(3000)

    def closeEvent(self, ev):
        self.release()
        super().closeEvent(ev)
