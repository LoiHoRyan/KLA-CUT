"""Âm thanh: khoảng im lặng / có tiếng (FFmpeg silencedetect) + nhận dạng lời nói tiếng Việt (faster-whisper).

Whisper CHỈ dùng mô hình đã có sẵn trong máy (local_files_only=True) -> không bao giờ tự tải mô hình nhiều GB.
Thiếu mô hình -> bước ASR trả 'not_run' kèm lý do, các bước khác vẫn chạy.
"""
from __future__ import annotations

import gc
import subprocess
import tempfile
import time
from pathlib import Path

from ...util import find_binary

_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def audio_segments(path: str, duration: float, noise_db: float = -35.0, min_silence: float = 0.35) -> list[dict]:
    """Chia trục thời gian thành 'sound' / 'silence' (năng lượng âm thanh, KHÔNG phân biệt nhạc hay lời)."""
    from ...analysis import silences
    sil = silences(path, 0.0, duration, noise_db, min_silence)
    out, pos = [], 0.0
    for s in sil:
        a, b = max(0.0, s["start"]), min(duration, s["end"])
        if a - pos > 0.05:
            out.append({"start": round(pos, 3), "end": round(a, 3), "type": "sound"})
        if b - a > 0.05:
            out.append({"start": round(a, 3), "end": round(b, 3), "type": "silence"})
        pos = max(pos, b)
    if duration - pos > 0.05:
        out.append({"start": round(pos, 3), "end": round(duration, 3), "type": "sound"})
    return out


def _load_whisper(name: str, want_gpu: bool, free_vram_mb: int | None):
    from faster_whisper import WhisperModel
    from ...transcribe import cuda_available
    tries = []
    if want_gpu and cuda_available():
        # large-v3-turbo fp16 ~1.6 GB VRAM; nếu VRAM trống ít -> int8_float16 (~1 GB)
        ct = "float16" if (free_vram_mb is None or free_vram_mb >= 2600) else "int8_float16"
        tries.append(("cuda", ct))
    tries.append(("cpu", "int8"))
    last = None
    for dev, ct in tries:
        try:
            return WhisperModel(name, device=dev, compute_type=ct, local_files_only=True), dev, ct
        except Exception as e:
            last = e
            msg = str(e).lower()
            if "local" in msg or "snapshot" in msg or "not found" in msg or "does not appear" in msg:
                raise FileNotFoundError(f"Mô hình Whisper '{name}' chưa có trong máy (không tự tải).") from e
    raise RuntimeError(f"Không mở được Whisper: {last}")


def transcribe(path: str, duration: float, language: str | None, model: str, want_gpu: bool,
               free_vram_mb: int | None, report=None, cancelled=None, initial_prompt: str | None = None) -> dict:
    t0 = time.perf_counter()
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return {"status": "not_run", "reason": "Chưa cài faster-whisper", "segments": []}
    try:
        wm, dev, ct = _load_whisper(model, want_gpu, free_vram_mb)
    except FileNotFoundError as e:
        return {"status": "not_run", "reason": str(e), "segments": [], "model": model}
    load_s = time.perf_counter() - t0
    segs_out = []
    try:
        with tempfile.TemporaryDirectory(prefix="zr_asr_") as tmp:
            wav = str(Path(tmp) / "a.wav")
            r = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                                wav], capture_output=True, creationflags=_NOWIN)
            if r.returncode != 0 or not Path(wav).exists():
                return {"status": "not_run", "reason": "Video không có âm thanh đọc được", "segments": []}

            def decode(model_obj):
                segments, info = model_obj.transcribe(wav, language=language or None, word_timestamps=True,
                                                      vad_filter=True, beam_size=5,
                                                      initial_prompt=initial_prompt or None)
                out = []
                for seg in segments:
                    if cancelled and cancelled():
                        raise InterruptedError
                    words = [{"w": w.word.strip(), "s": round(float(w.start), 3), "e": round(float(w.end), 3),
                              "p": round(float(w.probability), 3)} for w in (seg.words or []) if w.word.strip()]
                    out.append({"start": round(float(seg.start), 3), "end": round(float(seg.end), 3),
                                "text": seg.text.strip(), "avg_logprob": round(float(seg.avg_logprob), 3),
                                "no_speech_prob": round(float(seg.no_speech_prob), 3), "words": words})
                    if report and duration > 0:
                        report(min(1.0, float(seg.end) / duration))
                return out, info
            try:
                segs_out, info = decode(wm)
            except InterruptedError:
                raise
            except Exception as e:                  # lỗi CUDA chỉ lộ khi giải mã -> CPU
                if dev != "cuda":
                    raise
                del wm
                gc.collect()
                from faster_whisper import WhisperModel
                wm, dev, ct = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=True), "cpu", "int8"
                segs_out, info = decode(wm)
                info_note = f"CUDA lỗi ({str(e)[:120]}) -> CPU"
            else:
                info_note = ""
        return {"status": "ok", "model": model, "device": dev, "compute_type": ct,
                "language": getattr(info, "language", language), "language_prob":
                round(float(getattr(info, "language_probability", 0) or 0), 3), "segments": segs_out,
                "load_seconds": round(load_s, 2), "seconds": round(time.perf_counter() - t0, 2), "note": info_note}
    finally:
        try:
            del wm                                   # giải phóng VRAM trước bước phát hiện vật thể
        except Exception:
            pass
        gc.collect()
