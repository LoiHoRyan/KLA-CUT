"""Phụ đề tự chạy theo giọng TTS: khi đưa giọng TTS vào Timeline, tạo phụ đề ĐÚNG CHỮ của lời thoại (không phải chữ
Whisper nghe), mốc từng từ lấy theo giọng thật nếu căn được, không thì chia đều theo độ dài chữ.
Phụ đề cũ nằm trong đoạn giọng mới bị thay (chỉ đúng khoảng thời gian đó); kiểu phụ đề giữ nguyên lựa chọn hiện tại."""
from __future__ import annotations

import os
import sys

from .subtitles import words_to_items


def even_words(text: str, dur: float) -> list[dict]:
    """Chia đều theo số ký tự trong [0,08 s, dur − 0,12 s] (giọng TTS đã được cắt lặng hai đầu)."""
    ws = text.split()
    if not ws:
        return []
    a, b = min(0.08, dur * 0.1), max(min(0.08, dur * 0.1) + 0.2, dur - 0.12)
    tot = sum(len(w) + 1 for w in ws)
    t, out = a, []
    for w in ws:
        d = (b - a) * (len(w) + 1) / tot
        out.append({"w": w, "s": round(t, 3), "e": round(t + d * 0.92, 3)})
        t += d
    return out


def aligned_words(path: str, text: str, dur: float) -> list[dict]:
    """Căn chữ lời thoại vào giọng bằng Whisper (chỉ dùng model ĐÃ có trên máy — không tải model mới)."""
    from .align import align
    from .transcribe import transcribe_range
    old = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        asr = transcribe_range(path, 0.0, dur, "vi")
    finally:
        if old is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = old
    words, ok = align(text.split(), asr)
    if ok < max(1, len(words) // 3):
        raise RuntimeError(f"căn được quá ít chữ ({ok}/{len(words)})")
    return [{"w": w["w"], "s": max(0.0, min(w["s"], dur)), "e": max(0.0, min(w["e"], dur))} for w in words]


def words_for(path: str, text: str, dur: float, timing: str = "auto") -> tuple[list[dict], str]:
    text = " ".join((text or "").split())
    if timing == "auto":
        timing = os.environ.get("KLACUT_TTS_CAPTION_TIMING") or "auto"     # kiểm thử: "even" (không nạp Whisper)
    if timing in ("auto", "whisper"):
        try:
            return aligned_words(path, text, dur), "whisper"
        except Exception as e:                       # thiếu model / lỗi GPU -> chia đều (ghi lại lý do)
            print(f"[tts_captions] không căn được bằng Whisper ({type(e).__name__}: {e}) -> chia đều",
                  file=sys.stderr)
            if timing == "whisper":
                raise
    return even_words(text, dur), "even"


def place(p: dict, entries: list[dict], timing: str = "auto") -> dict:
    """entries: [{text, path, start, duration}] theo giây timeline. Thay phụ đề trong [đầu, cuối] của các giọng này."""
    entries = [e for e in entries if (e.get("text") or "").strip()]
    if not entries:
        return {"items": 0}
    lo = min(float(e["start"]) for e in entries)
    hi = max(float(e["start"]) + float(e["duration"]) for e in entries)
    old = p["captions"]["items"]
    keep = [i for i in old if not (float(i["end"]) > lo + 0.01 and float(i["start"]) < hi - 0.01)]
    new, methods = [], []
    for e in entries:
        ws, how = words_for(str(e["path"]), e["text"], float(e["duration"]), timing)
        methods.append(how)
        t0 = float(e["start"])
        tl = [{"w": w["w"], "s": t0 + w["s"], "e": t0 + max(w["e"], w["s"] + 0.05)} for w in ws]
        new += words_to_items(tl, max_words=10, pause=0.6)
    p["captions"]["items"] = sorted(keep + new, key=lambda i: i["start"])
    out = {"items": len(new), "removed": len(old) - len(keep), "timing": sorted(set(methods)),
           "range": [round(lo, 3), round(hi, 3)]}
    from .caption_ai import pending
    out["ai_pending"] = len(pending(p))           # chữ 2 tầng: giao diện chạy AI chia thẻ ở nền
    return out
