"""Lời thoại của Quick Edit (Mốc 3 – VoiceDrivenEditEngine).

Ba nguồn lời:
  - "tts"   : kịch bản -> từng câu đọc bằng engine của Voice Studio (tts_hub: KLACUT Voice V2 mặc định / V3 / V4 /
              LoRA 120 / ElevenLabs — ElevenLabs tính phí, chỉ chạy khi người dùng xác nhận). Mỗi câu = 1 file WAV
              trong <dự án>/quickedit/voice/ (giữ lại, dự án mới liên kết tới) -> 1 clip giọng riêng sửa được.
  - "audio" : file MP3/WAV đã nhập ở bước 1 -> Whisper chép lời (trên máy) -> mốc từng câu / từng chữ; có kịch bản thì
              căn chữ kịch bản theo giọng (align.py, giữ đúng chữ người viết). Giọng = 1 clip nguyên file (không cắt).
  - "text"  : chỉ chữ, ước lượng thời gian đọc (để xem bố cục trước khi tạo giọng) — báo rõ là ước lượng.

Kết quả: state["script"]["segments"] = [{id, text, caption, query, start, end, words, file?}] theo giây trên
timeline (giọng bắt đầu ở 0). Người dùng sửa được chữ phụ đề (caption) và từ khóa tìm cảnh (query) từng câu;
lần chuẩn bị lại giữ các chỉnh sửa đó cho câu cùng nội dung.
Thời lượng video = đúng độ dài lời đọc (không cắt câu để ép thời lượng).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import unicodedata
from pathlib import Path

SOURCES = {"tts": "Đọc kịch bản bằng giọng AI (Voice Studio)", "audio": "Dùng file MP3 / WAV có sẵn",
           "text": "Chỉ chữ — ước lượng thời gian đọc (chưa có giọng)"}
LEAD = 0.15          # giây lặng trước câu đầu
GAP = 0.22           # nghỉ giữa hai câu TTS
TAIL = 0.5           # hình giữ thêm sau câu cuối
WPS = 2.8            # chữ / giây khi ước lượng (tiếng Việt đọc vừa)
MAX_WORDS = 9        # chữ tối đa mỗi dòng phụ đề
STOP = set("và là của có cho với các những một được thì mà này đó khi đã đang sẽ rất cũng như để từ trong trên dưới "
           "ra vào lại nên vì nếu thế bạn mình tôi chúng ta anh chị em ạ nhé nha nhỉ ơi à ừ không chưa còn hơn nhất "
           "nhiều ít đây kia ấy gì nào ai sao lắm thật vậy rồi luôn chỉ đều hay hoặc".split())


class ScriptError(RuntimeError):
    pass


def default_script() -> dict:
    return {"source": "tts", "text": "", "audio": None, "engine": "voice_v2", "engine_voice": None, "seed": None,
            "model_id": None, "segments": [], "prepared": None}


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", str(s or ""))


def sentences(text: str) -> list:
    """Câu = theo dấu kết câu / xuống dòng. Dòng [Nhãn] (đánh dấu phần) bị bỏ qua."""
    out = []
    for line in _nfc(text).splitlines():
        line = line.strip()
        if not line or (line.startswith("[") and line.endswith("]")):
            continue
        out += [p.strip() for p in re.split(r"(?<=[.!?…])\s+", line) if p.strip()]
    return out


def keywords(text: str) -> str:
    ws = [w for w in re.split(r"[^\w]+", _nfc(text).lower()) if w]
    keep = [w for w in ws if w not in STOP and (len(w) >= 2 or w.isdigit())]
    return " ".join(dict.fromkeys(keep))


def _key(sc: dict, sources: dict) -> str:
    a = sources.get(sc.get("audio") or "") or {}
    k = [sc.get("source"), _nfc(sc.get("text")).strip(), a.get("path"), a.get("fp"), sc.get("engine"),
         sc.get("engine_voice"), sc.get("seed"), sc.get("model_id")]
    return hashlib.sha1(json.dumps(k, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def is_prepared(state: dict) -> bool:
    sc = state.get("script") or {}
    p = sc.get("prepared") or {}
    return bool(sc.get("segments")) and p.get("key") == _key(sc, {s["id"]: s for s in state.get("sources", [])})


def duration(state: dict) -> float:
    sc = state.get("script") or {}
    p = sc.get("prepared") or {}
    return float(p.get("duration") or 0.0)


def wants(state: dict) -> bool:
    """Bản dựng này có dùng lời thoại không: 'Dựng theo lời thoại' luôn có; AI AUTOEDIT SMART KLACUT khi đã nhập
    kịch bản hoặc chọn file giọng."""
    sc = state.get("script") or {}
    if state.get("mode") == "script":
        return True
    if state.get("mode") != "smart":
        return False
    return bool((sc.get("source") in ("tts", "text") and (sc.get("text") or "").strip())
                or (sc.get("source") == "audio" and sc.get("audio")))


def has_voice(state: dict) -> bool:
    sc = state.get("script") or {}
    return state.get("mode") in ("script", "smart") and is_prepared(state) and sc.get("source") in ("tts", "audio")


# ------------------------------------------------------------------ chữ -> mốc thời gian
def estimate_words(text: str, start: float, end: float) -> list:
    """Chia đều theo độ dài chữ (dùng khi không có Whisper) — đánh dấu là ước lượng ở 'method'."""
    ws = text.split()
    if not ws:
        return []
    tot = sum(len(w) + 1 for w in ws)
    t, out = start, []
    for w in ws:
        d = (end - start) * (len(w) + 1) / tot
        out.append({"w": w, "s": round(t, 3), "e": round(t + d * 0.92, 3)})
        t += d
    return out


def _group_asr(words: list, max_words: int = 16, gap: float = 0.6) -> list:
    """Không có kịch bản: gom chữ Whisper thành câu theo dấu câu / khoảng nghỉ."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end_p = w["w"].rstrip()[-1:] in ".!?…"
        if nxt is None or end_p or len(cur) >= max_words or float(nxt["s"]) - float(w["e"]) > gap:
            out.append(cur)
            cur = []
    return out


def caption_items(state: dict) -> list:
    """Phụ đề theo lời thoại: mỗi câu (chữ đã sửa) -> 1 hoặc vài dòng ≤ MAX_WORDS chữ, giữ mốc từng chữ."""
    items = []
    for g in (state.get("script") or {}).get("segments", []):
        cap = (g.get("caption") or g.get("text") or "").split()
        if not cap:
            continue
        ws = g.get("words") or []
        if len(ws) != len(cap):                         # chữ đã sửa khác số chữ -> chia lại đều trong câu
            ws = estimate_words(" ".join(cap), float(g["start"]), float(g["end"]))
        else:
            ws = [{"w": c, "s": w["s"], "e": w["e"]} for c, w in zip(cap, ws)]
        n = max(1, -(-len(ws) // MAX_WORDS))
        size = -(-len(ws) // n)
        for c in range(0, len(ws), size):
            part = ws[c:c + size]
            items.append({"start": round(float(part[0]["s"]), 3),
                          "end": round(max(float(part[-1]["e"]), float(part[0]["s"]) + 0.3), 3),
                          "text": " ".join(w["w"] for w in part), "words": [dict(w) for w in part]})
    items.sort(key=lambda i: i["start"])
    for a, b in zip(items, items[1:]):                  # không chồng dòng
        if a["end"] > b["start"]:
            a["end"] = round(max(a["start"] + 0.1, b["start"] - 0.01), 3)
    return items


# ------------------------------------------------------------------ chuẩn bị (tạo giọng / chép lời)
def _whisper_words(path: str, start: float, end: float, progress=None, cancel=None) -> list:
    from .. import gpu_guard as G
    from ..transcribe import transcribe_range
    from . import deep as DP
    with G.slot("whisper", progress=progress, cancel=cancel):
        return transcribe_range(path, start, end)


def tts_server_loaded() -> dict | None:
    """Engine giọng đang nằm trên GPU của AI Render Server: {operation: True/False}. Không kết nối được -> None."""
    from .. import voice_v2 as V2
    try:
        h = V2.client(timeout=5).health()
    except Exception as e:                             # server tắt / chưa kết nối: coi như chưa nạp
        print(f"[quick_edit] không đọc được trạng thái AI Render Server: {e}", file=sys.stderr)
        return None
    out = {k: bool((v or {}).get("running")) for k, v in (h.get("tts_engines") or {}).items()}
    if h.get("tts_engine") is not None:
        out.setdefault("klacut_voice_v2", bool((h.get("tts_engine") or {}).get("running")))
    return out


def _tts_need(engine_id: str) -> int | None:
    """VRAM (MB) cần thêm cho TTS. None = engine cloud (không dùng GPU máy này).
    AI Render Server giữ MỘT engine giọng trên GPU mỗi lúc (đổi V2 <-> V3 <-> V4 thì gỡ engine cũ trước khi nạp
    engine mới) -> đã có engine giọng nào đang nạp thì đổi engine không tốn thêm VRAM: cần 0."""
    if engine_id == "elevenlabs":
        return None
    if engine_id in ("voice_v2", "voice_v3", "voice_v4"):
        loaded = tts_server_loaded()
        if loaded is None:              # server không trả lời: không giữ VRAM chờ (lệnh tạo giọng sẽ tự báo lỗi kết nối)
            return 0
        return 0 if any(loaded.values()) else 7000
    return 7000                                        # lora120: worker riêng trên máy chính


def _probe_dur(path: str) -> float:
    from ..media import probe
    return float(probe(str(path))["duration"])


def _keep_edits(old: list, new: list) -> list:
    by_text = {}
    for g in old or []:
        by_text.setdefault(_nfc(g.get("text")).strip(), g)
    for g in new:
        o = by_text.get(_nfc(g["text"]).strip())
        if o:
            if o.get("caption_edited"):
                g["caption"], g["caption_edited"] = o.get("caption"), True
            if o.get("query_edited"):
                g["query"], g["query_edited"] = o.get("query"), True
    return new


def prepare(state: dict, project_dir: str | Path, progress=None, cancel=None, confirm_paid: bool = False,
            synth=None, whisper=None) -> dict:
    """Tạo giọng / chép lời và tính mốc thời gian. Sửa state["script"] tại chỗ. Trả về báo cáo.
    synth(text, out_dir, seed) và whisper(path, start, end) thay được khi kiểm thử."""
    sc = state.setdefault("script", default_script())
    srcs = {s["id"]: s for s in state.get("sources", [])}
    src = sc.get("source")
    if src not in SOURCES:
        raise ScriptError(f"Nguồn lời không hợp lệ: {src}")
    if is_prepared(state):
        return {"cached": True, **(sc.get("prepared") or {})}
    say = (lambda t: progress(t)) if progress else (lambda t: None)
    stop = cancel or (lambda: False)
    whisper = whisper or (lambda p, a, b: _whisper_words(p, a, b, progress, stop))
    segs, method = [], ""
    if src in ("tts", "text"):
        sent = sentences(sc.get("text") or "")
        if not sent:
            raise ScriptError("Chưa có kịch bản — nhập lời thoại (mỗi câu một dòng hoặc ngắt bằng dấu chấm)")
        if len(sent) > 200:
            raise ScriptError("Kịch bản quá dài (tối đa 200 câu mỗi bản dựng)")
    if src == "text":
        t = LEAD
        for i, s in enumerate(sent):
            d = max(1.0, len(s.split()) / WPS + 0.25)
            segs.append({"text": s, "start": round(t, 3), "end": round(t + d, 3)})
            t += d + GAP
        for g in segs:
            g["words"] = estimate_words(g["text"], g["start"], g["end"])
        total, method = t - GAP, "ước lượng tốc độ đọc"
    elif src == "tts":
        from .. import tts_hub as H
        eid = sc.get("engine") or H.default_engine()
        eng = H.engine(eid)
        if eng.paid and not confirm_paid:
            raise ScriptError(f"{eng.name} tính phí — cần bạn xác nhận chi phí trước khi tạo giọng")
        if sc.get("seed") is None:
            sc["seed"] = random.randint(1, 2_000_000_000)            # cố định seed: tạo lại dùng lại bản đã có
        out_dir = Path(project_dir) / "quickedit" / "voice" / eid
        synth_is_default = synth is None
        if synth is None:
            from .. import gpu_guard as G

            def synth(text, od, seed):
                need = _tts_need(eid)          # đo lại MỖI câu: sau câu đầu model đã nạp -> không chờ VRAM nữa
                params = {"seed": seed}
                if eid == "elevenlabs":
                    params.update(confirm_paid=True, model_id=sc.get("model_id"))
                if need is None:                       # engine cloud: không dùng GPU máy này
                    return eng.synthesize(H.text_for(eid, text, True), od, sc.get("engine_voice"), params,
                                          progress=say, cancelled=stop)
                # thiếu VRAM vì model Qwen3-VL KLACUT đã nạp -> Freer gỡ nó (Ollama keep_alive=0), không chờ
                with G.slot("tts", need_mb=need, progress=say, cancel=stop):
                    return eng.synthesize(H.text_for(eid, text, True), od, sc.get("engine_voice"), params,
                                          progress=say, cancelled=stop)
        t = LEAD
        import contextlib
        batch = contextlib.nullcontext()
        if getattr(eng, "paid", False) and synth_is_default:
            from ..ai_hub import cost
            n_all = len(sent)
            joined = " ".join(H.text_for(eid, x, True) for x in sent)
            chars = len(joined)
            try:
                est = eng.estimate(joined, sc.get("model_id"))
            except Exception:                  # chưa tải danh sách model -> không có hệ số
                est = {}
            batch = cost.ensure(cost.PaidTask(
                "elevenlabs", sc.get("model_id") or "?", "Tạo giọng đọc ElevenLabs",
                f"{n_all} câu lời thoại Quick Edit ({chars} ký tự), không gửi video", f"{chars} ký tự",
                estimate=(f"≈ {est['charged_chars']:,} ký tự (credit) trừ vào gói" if est.get("charged_chars") is not None
                          else None),
                warning=None if est.get("charged_chars") is not None else "Chưa có hệ số tính phí của model",
                max_requests=n_all))
        if not getattr(eng, "paid", False) and synth_is_default:
            from .. import gpu_guard as G
            # GIỮ CHỖ GPU CẢ LƯỢT: các câu liên tiếp không bị tác vụ khác (Qwen3-VL…) chen vào nhả model giữa chừng
            batch = G.slot("tts", need_mb=_tts_need(eid), progress=say, cancel=stop)
        base_seed = int(sc["seed"])
        # AI Render Server nhận seed 31 bit. Đưa từng câu vào khoảng hợp lệ sau khi cộng chỉ số.
        seed_limit = 2 ** 31 if eid in ("voice_v2", "voice_v3", "voice_v4") else None
        with batch:
            for i, s in enumerate(sent):
                if stop():
                    raise ScriptError("Đã hủy tạo giọng")
                say(f"Tạo giọng câu {i + 1}/{len(sent)} ({eng.name})…")
                seed = base_seed + i
                if seed_limit is not None:
                    seed %= seed_limit
                r = synth(s, out_dir, seed)
                f = r["path"]
                d = float(r.get("seconds") or _probe_dur(f))
                segs.append({"text": s, "file": str(f), "file_dur": round(d, 3), "start": round(t, 3),
                             "end": round(t + d, 3)})
                t += d + GAP
        total = t - GAP
        method = "Whisper căn từng chữ"
        from ..align import align
        for i, g in enumerate(segs):
            say(f"Căn mốc chữ câu {i + 1}/{len(segs)} (Whisper)…")
            try:
                asr = whisper(g["file"], 0.0, g["file_dur"])
                ws, n = align(g["text"].split(), asr) if asr else ([], 0)
            except (RuntimeError, ImportError, OSError) as e:      # thiếu Whisper / không khớp: chia đều, ghi rõ
                print(f"[quick_edit] căn chữ câu {i + 1} không được ({e}) — chia đều", file=sys.stderr)
                ws, n = [], 0
            if ws and n >= max(1, len(ws) // 2):
                g["words"] = [{"w": w["w"], "s": round(g["start"] + min(w["s"], g["file_dur"]), 3),
                               "e": round(g["start"] + min(w["e"], g["file_dur"]), 3)} for w in ws]
            else:
                g["words"] = estimate_words(g["text"], g["start"], g["end"])
                method = "Whisper + chia đều (một số câu)"
    else:                                                          # audio
        a = srcs.get(sc.get("audio") or "")
        if not a or a.get("kind") != "audio" or a.get("status") != "ok":
            raise ScriptError("Chọn file MP3 / WAV (đã nhập ở bước 1) làm giọng đọc")
        dur = float(a.get("duration") or _probe_dur(a["path"]))
        say(f"Chép lời {a['name']} bằng Whisper (trên máy)…")
        asr = whisper(a["path"], 0.0, dur)
        if not asr:
            raise ScriptError(f"Không nghe được lời nói trong {a['name']}")
        sent = sentences(sc.get("text") or "")
        if sent:
            from ..align import align
            allw = [w for s in sent for w in s.split()]
            ws, n = align(allw, asr)
            k = 0
            for s in sent:
                part = ws[k:k + len(s.split())]
                k += len(s.split())
                segs.append({"text": s, "start": part[0]["s"], "end": round(max(w["e"] for w in part), 3),
                             "words": [dict(w) for w in part]})
            method = f"Whisper + căn kịch bản ({n}/{len(allw)} chữ khớp)"
        else:
            for grp in _group_asr(asr):
                segs.append({"text": " ".join(w["w"] for w in grp), "start": round(float(grp[0]["s"]), 3),
                             "end": round(float(grp[-1]["e"]), 3),
                             "words": [{"w": w["w"], "s": round(float(w["s"]), 3), "e": round(float(w["e"]), 3)}
                                       for w in grp]})
            method = "Whisper (tự chia câu)"
        total = dur
    for i, g in enumerate(segs):
        g["id"] = f"l{i + 1:03d}"
        g["caption"] = g["text"]
        g["query"] = keywords(g["text"])
    sc["segments"] = _keep_edits(sc.get("segments"), segs)
    sc["prepared"] = {"key": _key(sc, srcs), "duration": round(total, 3), "method": method,
                      "segments": len(segs), "source": src}
    return {"cached": False, **sc["prepared"]}


def set_segment(state: dict, seg_id: str, caption: str | None = None, query: str | None = None,
                text: str | None = None) -> dict:
    """Sửa một câu: chữ phụ đề / từ khóa tìm cảnh (giữ mốc thời gian). Sửa lời đọc (text) -> phải tạo giọng lại."""
    sc = state.get("script") or {}
    g = next((x for x in sc.get("segments", []) if x["id"] == seg_id), None)
    if g is None:
        raise ScriptError(f"Không có câu '{seg_id}'")
    if caption is not None:
        if not caption.strip():
            raise ScriptError("Chữ phụ đề không được rỗng")
        g["caption"], g["caption_edited"] = _nfc(caption).strip(), True
    if query is not None:
        g["query"], g["query_edited"] = _nfc(query).strip(), True
    if text is not None:
        if not text.strip():
            raise ScriptError("Lời đọc không được rỗng")
        lines = sentences(sc.get("text") or "")
        idx = int(seg_id[1:]) - 1
        if 0 <= idx < len(lines) and sc.get("source") in ("tts", "text"):
            lines[idx] = _nfc(text).strip()
            sc["text"] = "\n".join(lines)          # khóa đổi -> lần dựng sau tạo lại giọng câu đó (câu khác dùng lại)
        else:
            raise ScriptError("Chỉ sửa lời đọc khi dùng kịch bản (giọng từ file MP3/WAV giữ nguyên)")
    return g
