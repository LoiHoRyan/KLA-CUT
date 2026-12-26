"""Hồ sơ giọng cá nhân + bộ dữ liệu thu âm (dùng chung mọi dự án, chỉ trên máy).

~/.klacut/voices/<profile_id>/
  profile.json   tên, chủ giọng, ĐỒNG Ý (bắt buộc), ngày tạo, chế độ mã hóa — KHÔNG chứa âm thanh
  script.json    kịch bản: [{id, text, style, source}]
  dataset.json   từng câu: các lần thu (take), điểm kiểm tra, trạng thái duyệt, câu được chọn, tập train/val/test
  takes/<sid>/<take>.zv   âm thanh MÃ HÓA (DPAPI), mỗi lần thu là 1 file mới — KHÔNG BAO GIỜ ghi đè
  freeze/freeze.json       (khi ĐÓNG BĂNG) ảnh chụp bộ dữ liệu + mã băm từng bản thu; mọi thao tác sửa bị chặn
Thư mục hồ sơ bị giới hạn quyền (chỉ tài khoản Windows của bạn).
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np

from ..util import file_lock, home_dir
from . import audio_qc as Q
from . import crypto, vi_text
from . import quality as QL

SCHEMA = "klacut.voice/1"
CONSENT_TEXT = ("Tôi xác nhận tôi là CHỦ GIỌNG NÓI trong các bản thu của hồ sơ này và đồng ý cho KLACUT dùng chúng để "
                "huấn luyện / tạo giọng nói AI trong phạm vi ghi dưới đây. Tôi có thể thu hồi và xóa hồ sơ bất cứ lúc nào.")
SPLITS = ("train", "val", "test")


class VoiceError(RuntimeError):
    pass


class FrozenError(VoiceError):
    """Bộ dữ liệu đã đóng băng: không thu / duyệt / xóa / sửa kịch bản / chấm lại."""


def voices_root() -> Path:
    d = home_dir() / "voices"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _atomic(path: Path, data, attempts: int = 40) -> None:
    """Ghi nguyên tử (file tạm rồi thay thế). Windows từ chối thay thế khi tiến trình khác (cửa sổ Studio, phần mềm
    diệt virus, công cụ sao lưu) đang mở file trong tích tắc -> thử lại tới ~4 giây rồi mới báo lỗi thật."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.1)


def list_profiles() -> list[dict]:
    out = []
    for d in sorted(voices_root().iterdir()):
        f = d / "profile.json"
        if d.is_dir() and f.exists():
            try:
                p = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": p["id"], "name": p["name"], "owner": p["consent"]["owner_name"],
                            "created": p["created"], "consent_valid": not p["consent"].get("revoked_at")})
            except Exception:
                continue
    return out


class VoiceProfile:
    def __init__(self, path: Path):
        self.dir = Path(path)
        self.id = self.dir.name
        self.f_profile, self.f_script, self.f_data = (self.dir / "profile.json", self.dir / "script.json",
                                                      self.dir / "dataset.json")
        self.lock = self.dir / ".lock"

    # ------------------------------------------------------------ tạo / mở / xóa
    @classmethod
    def create(cls, name: str, owner_name: str, scope: str, attest: bool, target_minutes: float = 45.0,
               load_builtin_script: bool = True) -> "VoiceProfile":
        if not attest:
            raise VoiceError("Phải xác nhận bạn là chủ giọng nói và đồng ý (attest).")
        if not (owner_name or "").strip() or not (scope or "").strip() or not (name or "").strip():
            raise VoiceError("Cần tên hồ sơ, tên chủ giọng và phạm vi sử dụng.")
        if crypto.mode() == "none":
            raise VoiceError("Máy này không có Windows DPAPI — không tạo hồ sơ giọng không mã hóa.")
        pid = "vp_" + time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
        d = voices_root() / pid
        d.mkdir(parents=True)
        acl = crypto.restrict_dir(d)
        (d / "takes").mkdir()
        prof = {"schema": SCHEMA, "id": pid, "name": name.strip(), "created": _now(), "target_minutes": float(target_minutes),
                "sample_rate": Q.SR, "crypto": crypto.mode(), "acl": acl,
                "consent": {"attest": True, "owner_name": owner_name.strip(), "scope": scope.strip(),
                            "text": CONSENT_TEXT, "granted_at": _now(), "revoked_at": None}}
        vp = cls(d)
        _atomic(vp.f_profile, prof)
        _atomic(vp.f_script, [])
        _atomic(vp.f_data, {"sentences": {}, "splits": {}, "split_meta": {}, "log": [], "qc_version": Q.QC_VERSION})
        if load_builtin_script:
            from .corpus_vi import SENTENCES
            vp.add_script([(t, style) for style, ts in SENTENCES.items() for t in ts], source="builtin")
        return vp

    @classmethod
    def open(cls, pid: str) -> "VoiceProfile":
        d = voices_root() / pid
        if not (d / "profile.json").exists():
            raise VoiceError(f"Không có hồ sơ giọng {pid}")
        return cls(d)

    def profile(self) -> dict:
        return json.loads(self.f_profile.read_text(encoding="utf-8"))

    def script(self) -> list[dict]:
        return json.loads(self.f_script.read_text(encoding="utf-8"))

    def data(self) -> dict:
        return json.loads(self.f_data.read_text(encoding="utf-8"))

    # ------------------------------------------------------------ đóng băng
    @property
    def f_freeze(self) -> Path:
        return self.dir / "freeze" / "freeze.json"

    def freeze_info(self) -> dict | None:
        """Thông tin đóng băng đang hiệu lực (None nếu chưa đóng băng / đã mở băng)."""
        try:
            f = json.loads(self.f_freeze.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        return f if f.get("active") else None

    def frozen(self) -> bool:
        return self.freeze_info() is not None

    def require_unfrozen(self, what: str = "thay đổi bộ dữ liệu") -> None:
        fi = self.freeze_info()
        if fi:
            raise FrozenError(f"Bộ dữ liệu đã ĐÓNG BĂNG lúc {fi.get('frozen_at')} — không được {what}. "
                              "Chỉ nghe / xem / xuất được. (Mở băng: tools\\voice_freeze_dataset.py --unfreeze)")

    def _edit(self, fn, log: str | None = None):
        self.require_unfrozen()
        with file_lock(self.lock):
            d = self.data()
            r = fn(d)
            if log:
                d.setdefault("log", []).append({"t": _now(), "msg": log})
                d["log"] = d["log"][-500:]                    # bản tóm tắt trong dataset.json
            _atomic(self.f_data, d)
            if log:
                self.audit(log)
            return r

    def audit(self, msg: str) -> None:
        """Nhật ký đầy đủ, CHỈ GHI THÊM, không bao giờ cắt (audit.jsonl) — giữ mọi lần thu / duyệt / xóa."""
        with open(self.dir / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": _now(), "msg": msg}, ensure_ascii=False) + "\n")

    def require_consent(self) -> None:
        c = self.profile()["consent"]
        if not c.get("attest") or c.get("revoked_at"):
            raise VoiceError("Đồng ý của chủ giọng đã bị thu hồi — không thu/duyệt/xuất thêm được.")

    def revoke_consent(self, reason: str = "") -> dict:
        p = self.profile()
        p["consent"]["revoked_at"] = _now()
        p["consent"]["revoked_reason"] = reason
        _atomic(self.f_profile, p)
        return p["consent"]

    def delete(self) -> dict:
        """Xóa TOÀN BỘ hồ sơ (âm thanh, kịch bản, kết quả kiểm tra). Ghi biên bản (không chứa âm thanh)."""
        self.require_unfrozen("xóa hồ sơ")
        n = sum(1 for f in self.dir.rglob("*") if f.is_file())
        name = self.profile().get("name")
        shutil.rmtree(self.dir)
        rec = {"t": _now(), "profile": self.id, "name": name, "files_deleted": n}
        with open(voices_root() / "_deleted.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    # ------------------------------------------------------------ kịch bản
    def add_script(self, items: list[tuple[str, str]], source: str = "user") -> dict:
        """items: [(câu, phong cách)]. Bỏ câu trống / trùng (sau chuẩn hóa)."""
        self.require_unfrozen("sửa kịch bản")
        with file_lock(self.lock):
            sc = self.script()
            seen = {vi_text.norm_text(s["text"]) for s in sc}
            n0 = len(sc)
            added, dup = 0, 0
            for text, style in items:
                t = vi_text.nfc(text).strip()
                k = vi_text.norm_text(t)
                if not k:
                    continue
                if k in seen:
                    dup += 1
                    continue
                seen.add(k)
                sc.append({"id": f"s{n0 + added + 1:04d}", "text": t, "style": style or "nguoi_dung", "source": source,
                           "added": _now()})
                added += 1
            _atomic(self.f_script, sc)
        return {"added": added, "duplicates_skipped": dup, "total": len(sc)}

    def import_script_text(self, text: str, style: str = "nguoi_dung") -> dict:
        return self.add_script([(s, style) for s in vi_text.split_script(text)], source="user")

    def sentence(self, sid: str) -> dict:
        s = next((x for x in self.script() if x["id"] == sid), None)
        if s is None:
            raise VoiceError(f"Không có câu {sid}")
        return s

    # ------------------------------------------------------------ âm thanh (mã hóa)
    def _take_path(self, sid: str, tid: str) -> Path:
        return self.dir / "takes" / sid / f"{tid}.zv"

    def read_take(self, sid: str, tid: str) -> np.ndarray:
        blob = self._take_path(sid, tid).read_bytes()
        pcm, _ = Q.wav_to_pcm(crypto.unprotect(blob, self.id))
        return pcm

    def add_take(self, sid: str, pcm: np.ndarray, source: str = "mic") -> dict:
        """Lưu 1 lần thu MỚI (không ghi đè), chạy kiểm tra chất lượng."""
        self.require_consent()
        self.require_unfrozen("thu thêm")                         # chặn TRƯỚC khi ghi file âm thanh
        s = self.sentence(sid)
        pcm = np.asarray(pcm, dtype=np.int16)
        wav = Q.pcm_to_wav(pcm)
        digest = Q.sha256(wav)
        tid = "t" + time.strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]
        p = self._take_path(sid, tid)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            raise VoiceError("Trùng mã lần thu — thử lại")
        tmp = p.with_suffix(".part")
        tmp.write_bytes(crypto.protect(wav, self.id))
        os.replace(tmp, p)
        m = Q.analyze(pcm, s["text"])
        take = {"id": tid, "created": _now(), "source": source, "sha256": digest, "metrics": m,
                "fingerprint": Q.fingerprint(pcm), "asr": None, "status": "new", "note": ""}

        def fn(d):
            e = d["sentences"].setdefault(sid, {"takes": [], "chosen": None, "status": "todo"})
            d["seq"] = int(d.get("seq", 0)) + 1                       # thứ tự thu tuyệt đối (để biết bản nào thu SAU)
            take["seq"] = d["seq"]
            e["takes"].append(take)
            if e["status"] in ("todo", "rejected"):
                e["status"] = "recorded"
            return take
        self._edit(fn, f"Thu {sid} ({source}) -> {tid}")
        return self.refresh_qc(sid, tid)

    def import_audio(self, sid: str, path: str) -> dict:
        return self.add_take(sid, Q.decode_any(path), source=f"import:{Path(path).name}")

    def import_folder(self, folder: str | Path, style: str = "nhap_file", report=None) -> dict:
        """Nhập bản thu sẵn có: thư mục có metadata.csv dạng 'file|lời' (file tương đối so với thư mục)."""
        folder = Path(folder)
        meta = folder / "metadata.csv"
        if not meta.exists():
            raise VoiceError("Thư mục cần có metadata.csv (mỗi dòng: tên_file.wav|lời đọc chính xác)")
        rows = []
        for ln in meta.read_text(encoding="utf-8-sig").splitlines():
            if "|" in ln:
                f, t = ln.split("|", 1)
                if f.strip() and t.strip():
                    rows.append((f.strip(), vi_text.nfc(t.strip())))
        self.add_script([(t, style) for _, t in rows], source="import")
        by_text = {vi_text.norm_text(s["text"]): s["id"] for s in self.script()}
        ok, missing, errors = 0, [], []
        for i, (f, t) in enumerate(rows):
            p = folder / f
            if not p.exists():
                missing.append(f)
                continue
            try:
                self.import_audio(by_text[vi_text.norm_text(t)], str(p))
                ok += 1
            except Exception as e:
                errors.append(f"{f}: {e}")
            if report:
                report(i + 1, len(rows))
        return {"imported": ok, "missing": missing[:50], "errors": errors[:50], "rows": len(rows)}

    def delete_take(self, sid: str, tid: str) -> None:
        self.require_unfrozen("xóa bản thu")

        def fn(d):
            e = d["sentences"].get(sid) or {}
            e["takes"] = [t for t in e.get("takes", []) if t["id"] != tid]
            if e.get("chosen") == tid:
                e["chosen"], e["status"] = None, "recorded" if e["takes"] else "todo"
            if not e.get("takes"):
                e["status"] = "todo"
        self._edit(fn, f"Xóa lần thu {sid}/{tid}")
        self._take_path(sid, tid).unlink(missing_ok=True)

        def clear_dup(d):                                          # bản gốc bị xóa -> bản sao không còn là 'trùng'
            for e in d["sentences"].values():
                for t in e["takes"]:
                    t.pop("dup", None)
        self._edit(clear_dup)
        self.refresh_qc()

    def export_take_temp(self, sid: str, tid: str, match_level: bool = False) -> Path:
        """Giải mã 1 lần thu ra file tạm để nghe (thư mục tạm riêng, xóa bằng cleanup_temp).
        match_level=True: bản nghe so sánh đã cân âm lượng (chỉ nhân hệ số) để không 'to hơn = hay hơn'."""
        d = Path(tempfile.gettempdir()) / f"klacut_voice_{self.id}"
        if not d.exists():
            d.mkdir()
            crypto.restrict_dir(d)
        out = d / (f"{sid}_{tid}_cb.wav" if match_level else f"{sid}_{tid}.wav")
        if not out.exists():
            pcm = self.read_take(sid, tid)
            if match_level:
                t = self.take(sid, tid)
                pcm, _ = QL.normalize_gain(pcm, t["metrics"]["speech_level_db"])
            out.write_bytes(Q.pcm_to_wav(pcm))
        return out

    def take(self, sid: str, tid: str, d: dict | None = None) -> dict:
        d = d or self.data()
        t = next((x for x in (d["sentences"].get(sid) or {}).get("takes", []) if x["id"] == tid), None)
        if t is None:
            raise VoiceError(f"Không có lần thu {sid}/{tid}")
        return t

    def cleanup_temp(self) -> None:
        shutil.rmtree(Path(tempfile.gettempdir()) / f"klacut_voice_{self.id}", ignore_errors=True)

    # ------------------------------------------------------------ kiểm tra chất lượng
    def median_level(self, d: dict | None = None) -> float | None:
        d = d or self.data()
        lv = [t["metrics"]["speech_level_db"] for e in d["sentences"].values() for t in e["takes"]
              if t["metrics"]["speech_level_db"] > -100]
        return float(np.median(lv)) if len(lv) >= 5 else None

    def reference(self, d: dict | None = None) -> dict | None:
        d = d or self.data()
        return QL.reference([t for e in d["sentences"].values() for t in e["takes"]])

    def refresh_qc(self, sid: str | None = None, tid: str | None = None) -> dict | None:
        """Tính lại kết luận + điểm. Kiểm tra trùng chỉ so với bản thu TRƯỚC nên chạy 1 lần rồi lưu ('dup')."""
        script = {s["id"]: s for s in self.script()}

        def fn(d):
            ref = QL.reference([t for e in d["sentences"].values() for t in e["takes"]])
            fps = [(s, t) for s, e in d["sentences"].items() for t in e["takes"]]
            hit = None
            for s, t in fps:
                if sid and (s != sid or (tid and t["id"] != tid)):
                    continue
                if "dup" not in t:
                    t["dup"] = self._duplicates(s, t, fps, script)
                v = Q.verdict(t["metrics"], ref, t.get("asr"))
                if t["dup"]:
                    v["issues"].append({**t["dup"], "aspect": "other"})
                    v["result"] = QL.result_of(v["issues"])
                t["qc"] = v
                t["score"] = QL.score(t["metrics"], v, t.get("asr"))
                if t["id"] == tid:
                    hit = t
            return hit
        return self._edit(fn)

    def suggest(self, sid: str) -> dict | None:
        """Xếp hạng các bản thu của 1 câu và đề xuất bản tốt nhất — CHỈ gợi ý, không đổi duyệt, không xóa."""
        e = self.data()["sentences"].get(sid)
        return QL.suggestion(e) if e else None

    def log_event(self, msg: str) -> None:
        """Ghi nhật ký hồ sơ (vd kết quả nghe A/B). Không đổi bản thu / duyệt.
        Khi đóng băng: chỉ ghi vào audit.jsonl (dataset.json giữ nguyên từng byte)."""
        if self.frozen():
            self.audit(msg)
            return
        self._edit(lambda d: None, msg)

    def mic_advice(self, sid: str, tid: str) -> list[str]:
        d = self.data()
        return QL.mic_advice(self.take(sid, tid, d)["metrics"], self.reference(d))

    @staticmethod
    def _duplicates(sid, take, fps, script) -> dict | None:
        me = (take.get("seq", 0), take["created"], take["id"])
        for s, t in fps:
            if t is take or (t.get("seq", 0), t["created"], t["id"]) > me:   # chỉ đánh dấu bản thu SAU (bản gốc giữ nguyên kết luận)
                continue
            if t["sha256"] == take["sha256"]:
                return {"level": "fail", "code": "duplicate_audio",
                        "msg": f"Trùng y hệt file của {s}/{t['id']} — dùng nhầm file?"}
            if s != sid and abs(t["metrics"]["duration"] - take["metrics"]["duration"]) < 0.25:
                a, b = np.array(t["fingerprint"]), np.array(take["fingerprint"])
                if a.std() > 1 and b.std() > 1 and float(np.corrcoef(a, b)[0, 1]) > 0.985:
                    return {"level": "minor", "code": "near_duplicate",
                            "msg": f"Gần giống bản thu của câu {s} (khác lời) — kiểm tra có gắn nhầm câu không"}
        return None

    def ensure_qc_current(self) -> bool:
        """Chấm lại mọi bản thu nếu luật kiểm tra đã đổi (giữ lời Whisper đã nghe, tính lại CER theo luật mới)."""
        old_v = self.data().get("qc_version")
        if old_v == Q.QC_VERSION or self.frozen():                 # đóng băng: KHÔNG chấm lại (giữ nguyên kết luận lúc chốt)
            return False
        bak = self.dir / f"dataset.before_qc_v{Q.QC_VERSION}.json"   # sao lưu kết quả chấm cũ (không chứa âm thanh)
        if not bak.exists():
            shutil.copy2(self.f_data, bak)
        script = {s["id"]: s["text"] for s in self.script()}
        fresh = {}
        for sid, e in self.data()["sentences"].items():           # đo lại bản cũ thiếu chỉ số mới (giải mã trong RAM)
            for t in e["takes"]:
                if "stability_db" not in t["metrics"] and sid in script:
                    try:
                        fresh[t["id"]] = Q.analyze(self.read_take(sid, t["id"]), script[sid])
                    except Exception:
                        fresh[t["id"]] = None

        def fn(d):
            for sid, e in d["sentences"].items():
                for t in e["takes"]:
                    if fresh.get(t["id"]):
                        t["metrics"] = fresh[t["id"]]                # đo lại toàn bộ từ chính bản thu gốc (luật đo mới)
                    elif "stability_db" not in t["metrics"]:
                        t["metrics"].update({"stability_db": None, "level_drift_db": None, "level_range_db": None})
                    a = t.get("asr")
                    if a and sid in script:
                        a["wer"] = round(vi_text.wer(script[sid], a["heard"]), 4)
                        a["cer"] = round(vi_text.cer(script[sid], a["heard"]), 4)
        self._edit(fn)
        self.refresh_qc()
        self._edit(lambda d: d.__setitem__("qc_version", Q.QC_VERSION), f"Chấm lại theo luật kiểm tra v{Q.QC_VERSION}")
        return True

    def set_asr(self, sid: str, tid: str, heard: str, model: str, device: str | None = None) -> dict:
        text = self.sentence(sid)["text"]
        asr = {"heard": heard, "model": model, "wer": round(vi_text.wer(text, heard), 4),
               "cer": round(vi_text.cer(text, heard), 4), "checked": _now(), "device": device}

        def fn(d):
            for t in d["sentences"].get(sid, {}).get("takes", []):
                if t["id"] == tid:
                    t["asr"] = asr
        self._edit(fn)
        self.refresh_qc(sid, tid)
        return asr

    # ------------------------------------------------------------ duyệt
    def review(self, sid: str, tid: str, decision: str, note: str = "", force: bool = False) -> dict:
        """decision: approve | reject. Lần thu bị 'fail' không duyệt được trừ khi force=True (ghi lý do)."""
        self.require_consent()
        if decision not in ("approve", "reject"):
            raise VoiceError("decision phải là approve hoặc reject")

        def fn(d):
            e = d["sentences"].get(sid)
            t = next((x for x in (e or {}).get("takes", []) if x["id"] == tid), None)
            if t is None:
                raise VoiceError(f"Không có lần thu {sid}/{tid}")
            if decision == "approve":
                if (t.get("qc") or {}).get("result") == "fail" and not force:
                    raise VoiceError("Lần thu không đạt kiểm tra (" + "; ".join(
                        i["msg"] for i in t["qc"]["issues"] if i["level"] == "fail") + ") — thu lại, hoặc duyệt có lý do")
                for x in e["takes"]:
                    if x["status"] == "approved":
                        x["status"] = "new"
                t["status"], t["note"] = "approved", note or t.get("note", "")
                if force:
                    t["forced"] = True
                e["chosen"], e["status"] = tid, "approved"
            else:
                t["status"], t["note"] = "rejected", note or t.get("note", "")
                if e.get("chosen") == tid:
                    e["chosen"] = None
                e["status"] = "approved" if e.get("chosen") else (
                    "rejected" if all(x["status"] == "rejected" for x in e["takes"]) else "recorded")
            return {"sentence": sid, "take": tid, "status": e["status"]}
        r = self._edit(fn, f"{decision} {sid}/{tid}")
        self.refresh_qc()                                        # tham chiếu bộ dữ liệu (bản đã duyệt) có thể đổi
        return r

    # ------------------------------------------------------------ thống kê
    def stats(self) -> dict:
        sc, d = self.script(), self.data()
        by = {"todo": 0, "recorded": 0, "approved": 0, "rejected": 0}
        mins = {"approved": 0.0, "recorded": 0.0}
        per_style: dict[str, dict] = {}
        qc = {"pass": 0, "minor": 0, "major": 0, "fail": 0}
        for s in sc:
            e = d["sentences"].get(s["id"])
            st = (e or {}).get("status", "todo")
            by[st] = by.get(st, 0) + 1
            ps = per_style.setdefault(s["style"], {"sentences": 0, "approved": 0, "approved_minutes": 0.0})
            ps["sentences"] += 1
            for t in (e or {}).get("takes", []):
                r = (t.get("qc") or {}).get("result", "pass")
                qc[r if r in qc else "minor"] += 1
                mins["recorded"] += t["metrics"]["duration"] / 60
            if e and e.get("chosen"):
                t = next(x for x in e["takes"] if x["id"] == e["chosen"])
                a, b = t["metrics"]["trim"]
                mins["approved"] += (b - a) / 60
                ps["approved"] += 1
                ps["approved_minutes"] += (b - a) / 60
        approved_texts = [s["text"] for s in sc if (d["sentences"].get(s["id"]) or {}).get("chosen")]
        target = self.profile()["target_minutes"]
        return {"sentences": len(sc), "status": by, "qc": qc, "target_minutes": target,
                "approved_minutes": round(mins["approved"], 2), "recorded_minutes": round(mins["recorded"], 2),
                "progress": round(min(1.0, mins["approved"] / target), 3) if target else None,
                "script_minutes_estimate": round(sum(len(vi_text.words(s["text"])) for s in sc) / 2.8 / 60, 1),
                "per_style": {k: {**v, "approved_minutes": round(v["approved_minutes"], 2)} for k, v in per_style.items()},
                "coverage_approved": vi_text.coverage(approved_texts),
                "median_level_db": self.median_level(d), "reference": self.reference(d)}

    # ------------------------------------------------------------ chia train / val / test
    def assign_splits(self, test_ratio: float = 0.06, val_ratio: float = 0.05, min_test: int = 20, max_test: int = 60,
                      seed: int = 7, exclude_eval_styles=("phu_am",), min_eval_seconds: float = 3.0) -> dict:
        """Chia các câu ĐÃ DUYỆT. Câu đã từng vào 'test' thì KHÓA VĨNH VIỄN (kể cả khi bị bỏ duyệt rồi duyệt lại —
        không bao giờ sang train). Câu có lời gần giống nhau (≥ 90%) luôn cùng một tập để không rò rỉ.
        Câu MỚI chỉ được chọn vào val/test khi: không thuộc phong cách loại trừ (câu líu lưỡi), bản đã duyệt không
        'không đạt' và dài ≥ min_eval_seconds — để tập đánh giá đại diện đúng giọng lồng tiếng."""
        sc = {s["id"]: s for s in self.script()}

        def fn(d):
            appr = [sid for sid, e in d["sentences"].items() if e.get("chosen") and sid in sc]
            locked_hist = set((d.get("split_meta") or {}).get("test_locked", [])) | {
                k for k, v in d.get("splits", {}).items() if v == "test"}
            splits = {k: v for k, v in d.get("splits", {}).items() if k in appr}
            for s0 in appr:
                if s0 in locked_hist:
                    splits[s0] = "test"

            def eval_ok(g):
                for s0 in g:
                    e = d["sentences"][s0]
                    t = next(x for x in e["takes"] if x["id"] == e["chosen"])
                    a, b = t["metrics"]["trim"]
                    if (sc[s0]["style"] in exclude_eval_styles or (t.get("qc") or {}).get("result") == "fail"
                            or b - a < min_eval_seconds):
                        return False
                return True
            # nhóm câu gần giống nhau
            parent = {s: s for s in appr}

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            norm = {s: vi_text.norm_text(sc[s]["text"]) for s in appr}
            for i, a in enumerate(appr):
                for b in appr[i + 1:]:
                    if abs(len(norm[a]) - len(norm[b])) < 0.2 * max(len(norm[a]), 1) and vi_text.similar(norm[a], norm[b]) >= 0.9:
                        parent[find(a)] = find(b)
            groups: dict[str, list[str]] = {}
            for s in appr:
                groups.setdefault(find(s), []).append(s)
            rng = np.random.default_rng(seed)
            n = len(appr)
            want_test = max(min_test, int(round(n * test_ratio))) if n >= 3 * min_test else max(1, int(round(n * test_ratio)))
            want_test = min(want_test, max_test)
            want_val = max(1, int(round(n * val_ratio))) if n >= 20 else 0
            # nhóm đã có thành viên trong test -> cả nhóm vào test (khóa)
            for g in groups.values():
                if any(splits.get(s) == "test" for s in g):
                    for s in g:
                        splits[s] = "test"
            free = [g for g in groups.values() if not any(s in splits for s in g)]
            order = rng.permutation(len(free))
            by_style: dict[str, list] = {}
            for i in order:
                g = free[i]
                by_style.setdefault(sc[g[0]]["style"], []).append(g)
            buckets = [g for st in sorted(by_style) for g in by_style[st]]
            # rải đều theo phong cách: lấy xen kẽ
            inter = []
            while any(by_style.values()):
                for st in sorted(by_style):
                    if by_style[st]:
                        inter.append(by_style[st].pop(0))
            for g in inter or buckets:
                cnt = {k: sum(1 for v in splits.values() if v == k) for k in SPLITS}
                ok = eval_ok(g)
                tgt = "test" if ok and cnt["test"] < want_test else "val" if ok and cnt["val"] < want_val else "train"
                for s in g:
                    splits[s] = tgt
            d["splits"] = splits
            d["split_meta"] = {"assigned": _now(), "seed": seed,
                               "test_locked": sorted(locked_hist | {s for s, v in splits.items() if v == "test"}),
                               "counts": {k: sum(1 for v in splits.values() if v == k) for k in SPLITS},
                               "eval_rules": {"exclude_styles": list(exclude_eval_styles), "min_seconds": min_eval_seconds,
                                              "no_fail_takes": True}}
            return d["split_meta"]
        meta = self._edit(fn, "Chia train/val/test")
        meta["leakage"] = self.leakage_check()
        return meta

    def leakage_check(self) -> dict:
        sc = {s["id"]: s for s in self.script()}
        d = self.data()
        sp = d.get("splits", {})
        problems = []
        test = [s for s, v in sp.items() if v == "test"]
        other = [s for s, v in sp.items() if v != "test"]
        for a in test:
            na = vi_text.norm_text(sc[a]["text"])
            for b in other:
                nb = vi_text.norm_text(sc[b]["text"])
                if na == nb or (len(na) > 15 and (na in nb or nb in na)) or vi_text.similar(na, nb) >= 0.9:
                    problems.append({"test": a, "other": b, "split": sp[b], "msg": "Lời gần giống / chứa nhau giữa test và tập khác"})
        sha = {}
        for s, e in d["sentences"].items():
            if e.get("chosen") and s in sp:
                t = next(x for x in e["takes"] if x["id"] == e["chosen"])
                if t["sha256"] in sha and sp[sha[t["sha256"]]] != sp[s]:
                    problems.append({"test": s, "other": sha[t["sha256"]], "msg": "Cùng một file âm thanh ở 2 tập"})
                sha[t["sha256"]] = s
        return {"ok": not problems, "problems": problems[:50]}

    # ------------------------------------------------------------ xuất (KHÔNG mã hóa — cảnh báo)
    def export(self, out_dir: str | Path, include=SPLITS, normalize: bool = True,
               target_db: float = QL.EXPORT_TARGET_LEVEL, peak_ceiling_db: float = QL.EXPORT_PEAK_CEIL) -> dict:
        """Xuất WAV + metadata.csv. normalize=True: mỗi file nhân MỘT hệ số để mức giọng = target_db, đỉnh ≤ peak_ceiling_db
        (không nén / limiter / lọc → không méo). File gốc mã hóa KHÔNG bị sửa."""
        self.require_consent()
        sc = {s["id"]: s for s in self.script()}
        d = self.data()
        sp = d.get("splits", {})
        if not sp:
            raise VoiceError("Chưa chia train/val/test")
        lk = self.leakage_check()
        if not lk["ok"]:
            raise VoiceError(f"Còn rò rỉ giữa test và tập khác ({len(lk['problems'])} chỗ) — chia lại trước khi xuất")
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        manifest = {"profile": self.id, "name": self.profile()["name"], "exported": _now(), "sample_rate": Q.SR,
                    "format": "wav pcm16 mono", "splits": {}, "warning": "File trong thư mục này KHÔNG mã hóa",
                    "normalization": ({"mode": "linear_gain", "target_speech_level_dbfs": target_db,
                                       "peak_ceiling_dbfs": peak_ceiling_db,
                                       "note": "1 hệ số/khối file, không nén, không limiter, không lọc"} if normalize else {"mode": "none"})}
        for split in include:
            rows = []
            (out / split / "wavs").mkdir(parents=True, exist_ok=True)
            for sid, v in sorted(sp.items()):
                if v != split:
                    continue
                e = d["sentences"][sid]
                t = next(x for x in e["takes"] if x["id"] == e["chosen"])
                pcm = self.read_take(sid, t["id"])
                a, b = t["metrics"]["trim"]
                pcm = pcm[int(a * Q.SR): int(b * Q.SR)]
                norm = None
                if normalize:
                    lvl = Q.analyze(pcm, "")["speech_level_db"]           # đo trên đúng đoạn đã cắt
                    pcm, norm = QL.normalize_gain(pcm, lvl, target_db, peak_ceiling_db)
                wav = Q.pcm_to_wav(pcm)
                name = f"{sid}.wav"
                (out / split / "wavs" / name).write_bytes(wav)
                rows.append({"file": f"wavs/{name}", "text": sc[sid]["text"], "style": sc[sid]["style"],
                             "duration": round(len(pcm) / Q.SR, 3), "sha256": Q.sha256(wav), "take": t["id"],
                             "source_sha256": t["sha256"], "gain": norm})
            (out / split / "metadata.csv").write_text("".join(f"{r['file']}|{r['text']}\n" for r in rows), encoding="utf-8")
            manifest["splits"][split] = {"count": len(rows), "minutes": round(sum(r["duration"] for r in rows) / 60, 2),
                                         "files": rows}
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log_event(f"Xuất bộ dữ liệu ra {out}")
        res = {k: {kk: vv for kk, vv in v.items() if kk != "files"} for k, v in manifest["splits"].items()}
        if normalize:
            allg = [r["gain"] for v in manifest["splits"].values() for r in v["files"]]
            res["normalization"] = {"files": len(allg), "limited_by_peak": sum(g["limited_by_peak"] for g in allg),
                                    "gain_db_min": min((g["gain_db"] for g in allg), default=0),
                                    "gain_db_max": max((g["gain_db"] for g in allg), default=0)}
        return res
