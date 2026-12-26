"""Kịch bản lồng tiếng theo cảnh: tạo câu từ lời Whisper (Phase 2), sửa, gắn bản giọng đã tạo, căn thời lượng.

Dữ liệu nằm trong remake.json["dub"] (sửa qua RemakeProject.edit -> hoàn tác / làm lại được):
  {"analysis": <phiên bản phân tích>, "voice", "speed", "background": duck|mute|keep, "duck_db", "precision",
   "lines": [{id, scene, start, end, slot_end, orig, text, mode: dub|keep, voice, speed, corrections, take}],
   "voice_refs": [{id, path, sha256, subject, source}]}
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import glossary as G

SPEED_MIN, SPEED_MAX = 0.8, 1.25           # tốc độ người dùng chọn
FIT_MAX = 1.15                              # co thêm tối đa 15% để vừa cảnh
FIT_MIN = 0.92                              # giãn tối đa 8% (giãn nhiều nghe kéo lê) — còn thiếu thì chèn im lặng
DEFAULTS = {"voice": None, "speed": 1.0, "background": "duck", "duck_db": -20.0, "precision": "fp32"}
BACKGROUNDS = {"duck": "Giảm cả tiếng gốc (giọng + nhạc) ở đoạn có lời, CHƯA tách giọng",
               "mute": "Tắt cả tiếng gốc (giọng + nhạc) ở đoạn có lời",
               "keep": "Giữ nguyên tiếng gốc (chồng giọng mới)"}


def build_lines(analysis_dir: str | Path, entries: list[dict] | None = None) -> list[dict]:
    adir = Path(analysis_dir)
    tr = json.loads((adir / "transcript.json").read_text(encoding="utf-8"))
    if tr.get("status") != "ok":
        raise RuntimeError("Lần phân tích này chưa có lời nói (Whisper chưa chạy). Phân tích lại với Whisper trước.")
    plan = json.loads((adir / "remake_plan.json").read_text(encoding="utf-8"))
    scenes = plan["scenes"]
    segs = [s for s in tr.get("segments", []) if (s.get("text") or "").strip()]
    lines = []
    for i, s in enumerate(segs):
        mid = (s["start"] + s["end"]) / 2
        sc = next((x for x in scenes if x["start"] <= mid < x["end"]), scenes[-1])
        start, end = max(s["start"], sc["start"]), min(s["end"], sc["end"])
        text, ch = G.correct(s["text"].strip(), entries)
        lines.append({"id": f"l{i + 1:03d}", "scene": sc["id"], "start": round(start, 3), "end": round(end, 3),
                      "scene_end": sc["end"], "orig": s["text"].strip(), "text": text, "mode": "dub",
                      "voice": None, "speed": None, "corrections": ch, "take": None})
    for a, b in zip(lines, lines[1:]):
        a["slot_end"] = round(min(b["start"], a["scene_end"]), 3)
    if lines:
        lines[-1]["slot_end"] = round(lines[-1]["scene_end"], 3)
    return lines


def tts_text(line: dict, entries: list[dict] | None = None) -> str:
    return G.for_tts(line["text"].strip(), entries)


def take_key(text_for_tts: str, voice: str, ref_sha: str | None, engine: str, precision: str) -> str:
    return hashlib.sha1(json.dumps([text_for_tts, voice, ref_sha, engine, precision], ensure_ascii=False)
                        .encode("utf-8")).hexdigest()[:20]


def effective(line: dict, dub: dict) -> tuple[str | None, float]:
    voice = line.get("voice") or dub.get("voice")
    if line.get("speed"):
        speed = float(line["speed"])
    else:
        speed = float(dub.get("speed") or 1.0) * voice_speed_factor(voice)
    return voice, max(SPEED_MIN, min(SPEED_MAX, speed))


def voice_speed_factor(voice: str | None) -> float:
    """Hệ số tốc độ MẶC ĐỊNH theo giọng (chỉ khi câu không đặt tốc độ riêng). Giọng LoRA nói nhanh hơn giọng thật ~16%
    -> mặc định THỬ NGHIỆM 0,9 (sửa được trong ~/.klacut/voice_integration.json: lora_speed). Giọng khác: 1,0."""
    if voice and voice.startswith("lora:"):
        from . import my_voice as MV
        try:
            return float(MV.settings().get("lora_speed") or 1.0)
        except Exception:
            return 1.0
    return 1.0


def speed_source(line: dict, dub: dict) -> str:
    voice = line.get("voice") or dub.get("voice")
    if line.get("speed"):
        return "line"
    return "voice_default" if voice_speed_factor(voice) != 1.0 else "project"


def _neighbors(line: dict, dub: dict) -> tuple[bool, dict | None, dict | None]:
    """-> (câu có trong kịch bản không, câu lồng tiếng trước, câu lồng tiếng sau)"""
    act = [x for x in dub.get("lines", []) if x.get("mode", "dub") == "dub" and (x.get("text") or "").strip()]
    ids = [x.get("id") for x in act]
    if line.get("id") not in ids:
        return False, None, None
    i = ids.index(line["id"])
    return True, (act[i - 1] if i > 0 else None), (act[i + 1] if i + 1 < len(act) else None)


BORROW_GAP = 0.05                           # chừa 50 ms trước câu sau / sau câu trước
EARLY_MAX = 0.40                            # đọc sớm tối đa 0,4 s (vẫn khớp cảnh)


def fit(line: dict, dub: dict) -> dict | None:
    """Căn thời lượng 1 câu đã có giọng. Không đổi cao độ (FFmpeg atempo). KHÔNG BAO GIỜ cắt lời:
    1) co tối đa 15% trong chỗ trống của câu; 2) còn dài -> mượn khoảng lặng tới trước câu sau (kể cả sang cảnh sau)
    và đọc sớm tối đa 0,4 s vào khoảng lặng trước đó; 3) vẫn dài -> giữ đủ lời, báo 'dài' + số giây chồng/tràn."""
    tk = line.get("take")
    if not tk:
        return None
    _, speed = effective(line, dub)
    src = speed_source(line, dub)
    cap = (max(speed, 1.0) if src == "voice_default" else speed) * FIT_MAX     # tốc độ mặc định theo giọng chỉ là ưu tiên
    d = float(tk["duration"])
    slot = max(0.2, float(line.get("slot_end", line["end"])) - float(line["start"]))
    orig = max(0.2, float(line["end"]) - float(line["start"]))
    place = float(line["start"])
    tempo = speed
    out = d / tempo
    status, note, borrowed, early = "ok", "", 0.0, 0.0
    if out > slot:                                   # dài hơn chỗ trống -> co thêm (tối đa 15%)
        tempo = min(d / slot, cap)
        out = d / tempo
        if out > slot + 1e-6:                        # vẫn dài -> mượn khoảng lặng quanh câu (không cắt lời)
            found, prev, nxt = _neighbors(line, dub)
            ext_end = (float(nxt["start"]) - BORROW_GAP) if nxt else float(line.get("slot_end", line["end"]))
            ext_end = max(ext_end, place + slot)
            earliest = place - EARLY_MAX if found else place          # không rõ câu trước -> không đọc sớm
            if prev is not None:
                earliest = max(earliest, float(prev["end"]) + BORROW_GAP)
            earliest = min(earliest, place)
            window = ext_end - earliest
            tempo = min(max(d / window, speed), cap)
            out = d / tempo
            new_place = max(earliest, min(place, ext_end - out))
            early = round(place - new_place, 3)
            place = new_place
            borrowed = round(max(0.0, min(place + out, ext_end) - (float(line["start"]) + slot)), 3)
            if place + out > ext_end + 1e-6:
                status = "long"
                note = (f"Dài hơn chỗ trống {place + out - ext_end:.2f}s dù đã co {tempo / speed - 1:.0%} và mượn khoảng "
                        f"lặng — GIỮ ĐỦ LỜI (không cắt), nên rút gọn câu")
            else:
                note = ("Mượn " + (f"{borrowed:.2f}s khoảng lặng sau" if borrowed else "")
                        + (" + " if borrowed and early else "") + (f"đọc sớm {early:.2f}s" if early else "")
                        + " để không cắt lời")
    elif out < orig * 0.8:                           # ngắn hơn nhiều so với lời gốc -> giãn nhẹ, phần còn lại im lặng
        tempo = speed * max(FIT_MIN, out / orig)
        out = d / tempo
        if out < orig * 0.8:
            status = "short"
            note = f"Ngắn hơn lời gốc {orig - out:.2f}s (để trống)"
    end_lim = float(line.get("slot_end", line["end"])) + borrowed
    window = (ext_end - earliest) if status == "long" else None
    return {"tempo": round(tempo, 4), "place": round(place, 3), "out_duration": round(out, 3),
            "window": round(window, 3) if window else None,
            "slot": round(slot, 3), "orig_duration": round(orig, 3), "status": status, "note": note,
            "overflow": round(max(0.0, place + out - end_lim), 3), "speed": round(speed, 4), "speed_source": src,
            "borrowed_after": borrowed, "early": early}


def stale(line: dict, dub: dict, entries: list[dict] | None, engine: str) -> bool:
    """Bản giọng đã tạo không còn khớp lời/giọng hiện tại."""
    tk = line.get("take")
    if not tk:
        return True
    voice, _ = effective(line, dub)
    ref = ref_for(voice, dub)
    return tk.get("key") != take_key(tts_text(line, entries), voice or "", (ref or {}).get("sha256"),
                                     engine_for(engine, voice), dub.get("precision", "fp32"))


def engine_for(engine: str, voice: str | None) -> str:
    """Bộ tạo giọng thực tế của câu: giọng cũ không từ điển giữ nguyên `engine` (bản giọng cũ vẫn dùng lại được);
    giọng của tôi (LoRA / clone hồ sơ) hoặc khi bật từ điển cho mọi giọng -> thêm sha adapter / từ điển."""
    from . import my_voice as MV
    try:
        return MV.engine_tag(engine, voice)
    except Exception:                            # hồ sơ/adapter không đọc được -> coi như khác (câu sẽ báo cần tạo lại)
        return f"{engine}+unavailable"


def ref_for(voice: str | None, dub: dict) -> dict | None:
    if voice and voice.startswith("clone:"):
        rid = voice.split(":", 1)[1]
        return next((r for r in dub.get("voice_refs", []) if r["id"] == rid), None)
    return None


HISTORY_MAX = 8                             # số bản giọng cũ giữ lại mỗi câu để chọn lại (file không bao giờ bị xóa)
TAKE_FIELDS = ("path", "duration", "key", "voice", "text", "tts_text", "seconds", "rtf", "created", "seed")


def merge_takes(data: dict, takes: dict) -> int:
    """Gắn bản giọng mới vào câu (bỏ qua nếu câu đã bị sửa trong lúc tạo giọng). Bản cũ (khác file) được đưa vào
    lịch sử của câu để chọn lại; câu đã CHỐT mà nhận bản mới -> bỏ chốt (phải nghe lại rồi chốt). Trả số câu cập nhật."""
    n = 0
    for ln in (data.get("dub") or {}).get("lines", []):
        t = takes.get(ln["id"])
        if t and t.get("text") == ln["text"]:
            new = {k: t[k] for k in TAKE_FIELDS if k in t}
            old = ln.get("take")
            if old and old.get("path") != new.get("path"):
                hist = [h for h in ln.get("take_history", []) if h.get("path") not in (old.get("path"), new.get("path"))]
                ln["take_history"] = ([old] + hist)[:HISTORY_MAX]
            if ln.get("confirmed") and ln["confirmed"] != new.get("path"):
                ln["confirmed"] = None
            ln["take"] = new
            n += 1
    return n


def select_take(line: dict, path: str) -> dict:
    """Chọn lại 1 bản giọng trong lịch sử của câu làm bản dùng (bản đang dùng đưa vào lịch sử). Không xóa file nào."""
    cur = line.get("take")
    if cur and cur.get("path") == path:
        return cur
    hist = line.get("take_history", [])
    pick = next((h for h in hist if h.get("path") == path), None)
    if pick is None:
        raise KeyError("Không có bản giọng này trong lịch sử của câu")
    if not Path(path).exists():
        raise FileNotFoundError(f"File bản giọng không còn: {path}")
    rest = [h for h in hist if h.get("path") != path]
    line["take_history"] = (([cur] if cur else []) + rest)[:HISTORY_MAX]
    line["take"] = pick
    if line.get("confirmed") and line["confirmed"] != path:
        line["confirmed"] = None
    return pick


def is_confirmed(line: dict, is_stale: bool) -> bool:
    """Câu đã chốt = người dùng chốt ĐÚNG bản giọng đang dùng và bản đó còn khớp lời/giọng hiện tại."""
    tk = line.get("take") or {}
    return bool(line.get("confirmed")) and line["confirmed"] == tk.get("path") and not is_stale


def mix_signature(placed: list[dict], dub: dict) -> str:
    """Dấu vân tay của 1 lần dựng: bản giọng từng câu + vị trí/tốc độ + cách trộn tiếng gốc. Xuất video chỉ cho phép
    khi bản dựng có đúng dấu này với kịch bản hiện tại (không xuất nhầm bản cũ)."""
    rows = [[p["id"], p["path"], round(float(p["place"]), 3), round(float(p["tempo"]), 4)] for p in placed]
    cfg = [dub.get("background", "duck"), float(dub.get("duck_db", -20)), float(dub.get("voice_gain_db", 0.0))]
    return hashlib.sha1(json.dumps([rows, cfg], ensure_ascii=False).encode("utf-8")).hexdigest()[:20]


def long_fix_speed(line: dict, dub: dict) -> float | None:
    """Tốc độ riêng tối thiểu để câu 'dài' vừa khoảng trống (kể cả mượn khoảng lặng); None nếu không cần / vượt 1,25."""
    ft = fit(line, dub)
    if not ft or ft["status"] != "long" or not ft.get("window"):
        return None
    need = float(line["take"]["duration"]) / (ft["window"] * FIT_MAX)
    _, cur = effective(line, dub)
    s = max(cur, need)
    s = int(s * 100 + 0.999) / 100                       # làm tròn lên 0,01
    return s if s <= SPEED_MAX else None
