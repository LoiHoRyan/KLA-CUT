"""Kiểm tra 'đọc đúng lời' bằng Whisper đã có trong máy (không tải mô hình mới).

Chạy ở tiến trình riêng:  python -m klacut.voicestudio.asr_check <profile_id> [--all] [--model large-v3-turbo]
- Giải mã từng bản thu NGAY TRONG RAM (không ghi WAV không mã hóa ra đĩa).
- Dùng khóa GPU chung của KLACUT; GPU bận/không có -> CPU int8.
- Tiến độ: <hồ sơ>/asr_job.json ; hủy: tạo file <hồ sơ>/asr_job.cancel
- Lời mong đợi được đưa vào initial_prompt? KHÔNG — để Whisper nghe khách quan (prompt chỉ gồm từ điển thuật ngữ).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from . import audio_qc as Q
from .store import VoiceProfile, _atomic


ROOT = Path(__file__).resolve().parents[2]


def worker_python() -> str:
    """Python chạy Whisper: ưu tiên .venv của KLACUT (có CUDA) dù Studio được mở bằng Python khác."""
    for c in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if c.exists():
            return str(c)
    return sys.executable


def popen(vp: VoiceProfile, all_takes: bool = False):
    """Chạy kiểm tra lời ở tiến trình riêng (UTF-8, đúng thư mục mã nguồn, ghi lỗi vào asr_job.log)."""
    import subprocess
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    args = [worker_python(), "-X", "utf8", "-m", "klacut.voicestudio.asr_check", vp.id] + (["--all"] if all_takes else [])
    with open(vp.dir / "asr_job.log", "w", encoding="utf-8") as log:
        return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=log, cwd=str(ROOT), env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _status(jf: Path, st: dict) -> None:
    """Ghi tiến độ (chỉ để hiển thị). Nếu Windows khóa file quá lâu thì báo ra log và chạy tiếp —
    kết quả từng bản thu đã được lưu riêng vào dataset.json nên không mất dữ liệu."""
    try:
        _atomic(jf, st)
    except PermissionError as e:
        print(f"[asr_check] Không ghi được tiến độ ({e}) — vẫn tiếp tục", file=sys.stderr)


def job_file(vp: VoiceProfile) -> Path:
    return vp.dir / "asr_job.json"


def cancel_file(vp: VoiceProfile) -> Path:
    return vp.dir / "asr_job.cancel"


def resample_48k_16k(pcm: np.ndarray) -> np.ndarray:
    x = pcm.astype(np.float32) / 32768.0
    try:
        from scipy.signal import resample_poly
        return resample_poly(x, 1, 3).astype(np.float32)
    except Exception:
        n = 63                                   # FIR thông thấp cửa sổ Hann, cắt 7.2 kHz
        k = np.arange(n) - (n - 1) / 2
        h = np.sinc(k * 2 * 7200 / Q.SR) * np.hanning(n)
        h /= h.sum()
        return np.convolve(x, h, mode="same")[::3].astype(np.float32)


def pending(vp: VoiceProfile, all_takes: bool) -> list[tuple[str, str]]:
    d = vp.data()
    out = []
    for sid, e in d["sentences"].items():
        for t in e["takes"]:
            if t["status"] == "rejected":
                continue
            if all_takes or not t.get("asr"):
                out.append((sid, t["id"]))
    return out


def _glossary_prompt() -> str | None:
    from ..remake.dubbing import glossary
    return glossary.whisper_prompt() or None


def run(pid: str, all_takes: bool = False, model: str | None = None) -> dict:
    vp = VoiceProfile.open(pid)
    vp.require_consent()
    vp.require_unfrozen("chạy lại Whisper (sẽ đổi kết quả kiểm tra)")
    jf = job_file(vp)
    cancel_file(vp).unlink(missing_ok=True)
    todo = pending(vp, all_takes)
    st = {"pid": os.getpid(), "state": "loading", "total": len(todo), "done": 0, "started": time.strftime("%H:%M:%S"),
          "msg": "Đang mở Whisper…", "device": None}
    _status(jf, st)
    if not todo:
        st.update(state="done", msg="Không có bản thu nào cần kiểm tra")
        _status(jf, st)
        return st
    from ..remake.jobs import GpuLock
    from ..remake import sysinfo
    from ..util import load_config
    model = model or load_config().get("whisper_model") or "large-v3-turbo"
    lock = GpuLock(f"voice_asr:{pid}")
    want_gpu = lock.acquire()
    try:
        from ..remake.analysis.speech import _load_whisper
        g = sysinfo.gpu_info() or {}
        try:
            wm, dev, ct = _load_whisper(model, want_gpu, g.get("free_mb"))
        except (FileNotFoundError, ImportError) as e:
            st.update(state="failed", msg=f"Không chạy được Whisper: {e}")
            _status(jf, st)
            return st
        note = "" if dev == "cuda" else ("GPU đang bận việc khác → chạy CPU (chậm hơn)" if not want_gpu else
                                         "Python này không dùng được CUDA → chạy CPU (mở Studio bằng tools\\mo_voice_studio.bat)")
        st.update(state="running", device=f"{dev}/{ct}", model=model, msg=note, python=sys.executable)
        _status(jf, st)
        prompt = _glossary_prompt()
        t0 = time.perf_counter()
        for i, (sid, tid) in enumerate(todo):
            if cancel_file(vp).exists():
                st.update(state="cancelled", msg=f"Đã hủy sau {i}/{len(todo)} câu")
                break
            audio = resample_48k_16k(vp.read_take(sid, tid))
            segs, _ = wm.transcribe(audio, language="vi", beam_size=5, vad_filter=False,
                                    condition_on_previous_text=False, initial_prompt=prompt)
            heard = " ".join(s.text.strip() for s in segs).strip()
            vp.set_asr(sid, tid, heard, model, device=f"{dev}/{ct}")
            st.update(done=i + 1, seconds=round(time.perf_counter() - t0, 1))
            _status(jf, st)
        else:
            st.update(state="done", msg=f"Đã kiểm tra {len(todo)} bản thu ({dev}) {note}".strip())
        _status(jf, st)
        return st
    except Exception as e:                                   # ghi lỗi thật ra file trạng thái, không nuốt
        st.update(state="failed", msg=f"{type(e).__name__}: {e}")
        _status(jf, st)
        raise
    finally:
        lock.release()
        cancel_file(vp).unlink(missing_ok=True)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):                  # Windows cp1252 không in được tiếng Việt -> UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("profile")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--model")
    a = ap.parse_args(argv)
    r = run(a.profile, a.all, a.model)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["state"] in ("done", "cancelled") else 1


if __name__ == "__main__":
    sys.exit(main())
