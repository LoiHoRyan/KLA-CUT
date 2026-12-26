"""GIỌNG CỦA TÔI – TẠO GIỌNG NHANH (clone tức thì, không train) cho máy khách.

Dùng lại hồ sơ giọng của Voice Studio (đồng ý chủ giọng, bản thu mã hóa DPAPI, kiểm chất lượng) — 1 hồ sơ = 1 giọng.
Tạo giọng nhanh: 1 câu mẫu 5–25 giây đọc đúng câu gợi ý -> lưu làm tham chiếu. Tạo giọng bằng VoxCPM2 (Apache-2.0)
chế độ nối tiếp (câu mẫu + lời của nó) trên GPU NVIDIA ≥ 8 GB. Hồ sơ này sau dùng tiếp để THU THÊM và TRAIN (đợt 2)."""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
import wave
from pathlib import Path

QUICK_STYLE = "giong_nhanh"
SUGGESTED = [
    "Xin chào cả nhà, hôm nay mình giới thiệu mẫu áo mới về, vải mềm, thoáng mát, mặc cả ngày vẫn thoải mái, "
    "giá rất hợp lý, ai thích thì nhắn tin cho shop ngay nha.",
    "Sản phẩm này mình đã dùng thử hơn một tháng, chất lượng ổn định, đóng gói cẩn thận, giao hàng nhanh, "
    "mọi người yên tâm đặt mua nhé.",
    "Hôm nay mình sẽ hướng dẫn các bạn từng bước thật đơn giản, chỉ cần làm theo là xong, chúc cả nhà thành công.",
]
MIN_VOICED, MAX_DUR = 4.0, 30.0          # giây có tiếng nói tối thiểu / độ dài file tối đa
MIN_SNR, MAX_CLIP = 20.0, 0.001
GPU_MIN_MB = 7500                         # card 8 GB báo ~8 188 MB; VoxCPM2 clone đo được 5,6–6,3 GB
NEED_MB = 6500
ENGINE_ID = "my_voice"


class MyVoiceError(RuntimeError):
    pass


# ------------------------------------------------------------------ kiểm câu mẫu
def check_sample(metrics: dict) -> dict:
    """Câu mẫu có dùng làm tham chiếu clone được không. Trả {ok, problems[], tips[]} (tiếng Việt)."""
    probs, tips = [], []
    if float(metrics.get("voiced_seconds") or 0) < MIN_VOICED:
        probs.append(f"Đoạn có tiếng nói quá ngắn ({metrics.get('voiced_seconds')} s) — cần ít nhất {MIN_VOICED:.0f} s.")
        tips.append("Đọc trọn câu gợi ý, nói tự nhiên như khi livestream.")
    if float(metrics.get("duration") or 0) > MAX_DUR:
        probs.append(f"File dài {metrics.get('duration')} s — tối đa {MAX_DUR:.0f} s.")
        tips.append("Cắt còn 1 câu 5–20 giây.")
    if float(metrics.get("clip_ratio") or 0) > MAX_CLIP:
        probs.append("Tiếng bị vỡ (quá to).")
        tips.append("Đặt micro xa miệng hơn hoặc giảm âm lượng micro trong Windows.")
    if float(metrics.get("snr_db") or 0) < MIN_SNR:
        probs.append(f"Ồn nền nhiều (SNR {metrics.get('snr_db')} dB, cần ≥ {MIN_SNR:.0f} dB).")
        tips.append("Thu ở phòng yên tĩnh, tắt quạt / điều hòa, không bật nhạc.")
    if float(metrics.get("longest_pause") or 0) > 2.0:
        tips.append("Có khoảng ngừng dài giữa câu — đọc liền mạch sẽ giống giọng hơn.")
    return {"ok": not probs, "problems": probs, "tips": tips}


def analyze_pcm(pcm, text: str) -> dict:
    from .voicestudio import audio_qc as Q
    m = Q.analyze(pcm, text)
    return {"metrics": m, **check_sample(m)}


def analyze_file(path: str, text: str) -> tuple:
    from .voicestudio import audio_qc as Q
    pcm = Q.decode_any(path)
    return pcm, analyze_pcm(pcm, text)


# ------------------------------------------------------------------ hồ sơ giọng nhanh
def create(name: str, owner: str, scope: str, attest: bool, text: str, pcm) -> dict:
    """Tạo hồ sơ + lưu câu mẫu (đã kiểm). Lỗi giữa chừng -> xóa hồ sơ vừa tạo (không để hồ sơ rác)."""
    from .voicestudio.store import VoiceProfile, _atomic
    chk = analyze_pcm(pcm, text)
    if not chk["ok"]:
        raise MyVoiceError("Câu mẫu chưa đạt: " + " ".join(chk["problems"]))
    vp = VoiceProfile.create(name, owner, scope, attest, load_builtin_script=False)
    try:
        vp.add_script([(text, QUICK_STYLE)], source="giong_nhanh")
        sid = vp.script()[0]["id"]
        take = vp.add_take(sid, pcm, source="giong_nhanh")
        prof = vp.profile()
        prof["quick"] = {"sid": sid, "tid": take["id"], "text": text, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "engine": "voxcpm2"}
        _atomic(vp.f_profile, prof)
    except Exception:
        vp.delete()
        raise
    return {"id": vp.id, "name": prof["name"], "sid": sid, "tid": take["id"], "check": chk}


def voices() -> list[dict]:
    """Giọng nhanh còn hiệu lực (có câu mẫu, chủ giọng chưa thu hồi đồng ý)."""
    from .voicestudio.store import VoiceProfile, list_profiles, voices_root
    if not voices_root().is_dir():
        return []
    out = []
    for p in list_profiles():
        if not p.get("consent_valid"):
            continue
        try:
            prof = VoiceProfile.open(p["id"]).profile()
        except Exception:                                   # hồ sơ hỏng: bỏ qua, không làm hỏng danh sách
            continue
        q, tr = prof.get("quick"), prof.get("trained")
        if tr and Path(tr.get("lora_dir", "")).is_dir():
            out.append({"id": p["id"], "name": f"{p['name']} (giọng của {p['owner']}) · đã train", "owner": p["owner"],
                        "created": tr.get("end_time"), "trained": True})
        elif q:
            out.append({"id": p["id"], "name": f"{p['name']} (giọng của {p['owner']})", "owner": p["owner"],
                        "created": q.get("created"), "trained": False})
    return out


def reference(vp) -> dict | None:
    """Câu mẫu dùng làm tham chiếu: câu giọng nhanh nếu có, không thì bản đã duyệt điểm cao nhất dài 4–12 s."""
    prof = vp.profile()
    if prof.get("quick"):
        q = prof["quick"]
        return {"sid": q["sid"], "tid": q["tid"], "text": q["text"]}
    sc = {s["id"]: s["text"] for s in vp.script()}
    best = None
    for sid, e in vp.data()["sentences"].items():
        t = next((x for x in e.get("takes", []) if x["id"] == e.get("chosen")), None)
        if not t or sid not in sc or not 4.0 <= t["metrics"]["duration"] <= 12.0:
            continue
        sc_ = (t.get("score") or {}).get("total", 50)
        if best is None or sc_ > best[0]:
            best = (sc_, {"sid": sid, "tid": t["id"], "text": sc[sid]})
    return best[1] if best else None


def delete(pid: str) -> dict:
    from .voicestudio.store import VoiceProfile
    return VoiceProfile.open(pid).delete()


# ------------------------------------------------------------------ bộ chạy VoxCPM2 trên máy
def _candidates() -> list[Path]:
    from .util import home_dir, load_config
    cfg = load_config().get("voxcpm2_dir")
    out = [Path(cfg)] if cfg else []
    env = os.environ.get("KLACUT_VOXCPM2_DIR")
    if env:
        out.insert(0, Path(env))
    out += [home_dir() / "components" / "voxcpm2", Path("D:/KlacutDeploy/TTS_V2_VOXCPM2_20261109")]
    return out


def _python(d: Path) -> Path:
    win = d / ".venv" / "Scripts" / "python.exe"
    return win if win.exists() or os.name == "nt" else d / ".venv" / "bin" / "python"


def runtime() -> dict:
    """{ok, dir, python, model, gpu, reason}. Thiếu bộ chạy / GPU yếu -> ok=False kèm lý do + cách khắc phục."""
    from . import gpu_guard as G
    pkg = next((d for d in _candidates() if (d / "model" / "VoxCPM2" / "model.safetensors").is_file()
                and _python(d).is_file()), None)
    gpu = G.query()
    if gpu is None:
        return {"ok": False, "gpu": None, "dir": str(pkg) if pkg else None,
                "reason": "Không thấy card NVIDIA (cần NVIDIA ≥ 8 GB VRAM để tạo giọng nhanh)."}
    if gpu["total"] < GPU_MIN_MB:
        return {"ok": False, "gpu": gpu, "dir": str(pkg) if pkg else None,
                "reason": f"Card NVIDIA {gpu['total'] // 1024} GB — cần ≥ 8 GB VRAM để tạo giọng nhanh."}
    if pkg is None:
        return {"ok": False, "gpu": gpu, "dir": None,
                "reason": "Chưa cài bộ tạo giọng VoxCPM2 (khoảng 9 GB): ☰ > Thiết lập thành phần, hoặc đặt "
                          "'voxcpm2_dir' trong cấu hình."}
    return {"ok": True, "gpu": gpu, "dir": str(pkg), "python": str(_python(pkg)),
            "model": str(pkg / "model" / "VoxCPM2"), "reason": ""}


WORKER = Path(__file__).with_name("tts_hub") / "myvoice_worker.py"
IDLE_SEC = 180                             # không tạo câu nào sau 3 phút -> tắt bộ tạo giọng, trả VRAM


class _Proc:
    """1 tiến trình VoxCPM2 dùng chung, giữ model giữa các câu; tự tắt khi rảnh IDLE_SEC giây."""

    def __init__(self):
        import threading
        self.p = None
        self.key = None
        self.lock = threading.Lock()
        self.timer = None
        self.tail = []

    def _start(self, py: str):
        import threading
        self.tail = []
        self.p = subprocess.Popen([py, "-X", "utf8", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.key = (py, str(WORKER))
        import queue
        self.q = queue.Queue()
        p, q, tail = self.p, self.q, self.tail

        def pump():
            for ln in p.stdout:
                if ln.startswith("@@"):
                    q.put(ln[2:])
                else:
                    tail.append(ln.rstrip())
                    del tail[:-40]
            q.put(None)
        threading.Thread(target=pump, daemon=True).start()

    def stop(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        p, self.p = self.p, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(5)
            except Exception:
                p.kill()

    def _idle(self):
        if self.lock.acquire(blocking=False):
            try:
                self.stop()
            finally:
                self.lock.release()

    def run(self, py: str, req: dict, cancelled=None, deadline: float = 900) -> dict:
        import queue
        import threading
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if self.p is None or self.p.poll() is not None or self.key != (py, str(WORKER)):
                self.stop()
                self._start(py)
            self.p.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self.p.stdin.flush()
            end = time.monotonic() + deadline
            try:
                while True:
                    if (cancelled and cancelled()) or time.monotonic() > end:
                        self.stop()
                        raise MyVoiceError("Đã dừng tạo giọng.")
                    try:
                        ln = self.q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if ln is None:
                        self.p = None
                        raise MyVoiceError("Bộ tạo giọng dừng bất thường: " + "\n".join(self.tail)[-800:])
                    return json.loads(ln)
            finally:
                if self.p is not None:
                    self.timer = threading.Timer(IDLE_SEC, self._idle)
                    self.timer.daemon = True
                    self.timer.start()


PROC = _Proc()


def shutdown() -> None:
    """Tắt bộ tạo giọng đang giữ (gọi khi đóng app)."""
    with PROC.lock:
        PROC.stop()


def synthesize(pid: str, text: str, out: Path, seed: int | None = None, progress=None, cancelled=None) -> dict:
    """Tạo 1 câu bằng giọng nhanh pid. Kiểm đồng ý MỖI LẦN; câu mẫu giải mã ra file tạm (thư mục riêng) rồi xóa."""
    from . import gpu_guard as G
    from .voicestudio.store import VoiceProfile
    text = (text or "").strip()
    if not 0 < len(text) <= 1000:
        raise MyVoiceError("Nhập lời thoại từ 1 đến 1000 ký tự.")
    rt = runtime()
    if not rt["ok"]:
        raise MyVoiceError(rt["reason"])
    vp = VoiceProfile.open(pid)
    vp.require_consent()
    q = reference(vp)
    if not q:
        raise MyVoiceError("Hồ sơ này chưa có câu mẫu (giọng nhanh) hoặc câu đã duyệt 4–12 giây.")
    tr = vp.profile().get("trained")
    lora = tr["lora_dir"] if tr and Path(tr.get("lora_dir", "")).is_dir() else None
    seed = int(seed if seed is not None else uuid.uuid4().int % 2_000_000_000)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part.wav")
    ref = vp.export_take_temp(q["sid"], q["tid"], match_level=True)
    req = {"model_dir": rt["model"], "lora_dir": lora, "text": text, "ref_wav": str(ref), "ref_text": q["text"], "seed": seed,
           "out": str(tmp)}
    try:
        with G.slot("tts", need_mb=NEED_MB, progress=progress, cancel=cancelled):
            if progress:
                progress("Đang tạo giọng của bạn" + ("" if PROC.p and PROC.p.poll() is None else
                                                     " (lần đầu nạp model, có thể mất 1–3 phút)") + "…")
            r = PROC.run(rt["python"], req, cancelled)
        if not r.get("ok"):
            raise MyVoiceError("Tạo giọng thất bại: " + str(r.get("error")))
        with wave.open(str(tmp), "rb") as w:
            sr = w.getframerate()
            seconds = w.getnframes() / sr
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
        vp.cleanup_temp()
    return {"path": str(out), "text_tts": text, "seed": seed, "sample_rate": sr, "seconds": round(seconds, 3),
            "engine_detail": {"engine": "voxcpm2-lora" if lora else "voxcpm2-clone", "profile": pid,
                              "reference": q["sid"]}}
