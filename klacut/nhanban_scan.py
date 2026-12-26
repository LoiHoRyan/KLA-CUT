"""Nhân bản — HIỂU NỘI DUNG từng đoạn cảnh (sau bước đo tín hiệu): AI xem ảnh giữa mỗi đoạn (ghép lưới có đánh số)
và gắn nhãn: cận cảnh sản phẩm, tay thao tác, lắp / dùng thử, mở hộp, chi tiết, người, khác… + đoạn hợp làm mở đầu.
Máy: Claude Code / Codex / Antigravity (tài khoản) hoặc local (Qwen3-VL qua Ollama + Whisper nghe lời nói).
Kết quả: b["content"] = {"engine", "time", "tags": {"<sid>|<start>": {"tag", "mo_ta", "hook"}}, "speech": {...}}."""
from __future__ import annotations

import io
import json
import time
from pathlib import Path

from . import agent_text as AT
from . import nhanban as NB

ENGINES = {"basic": "Cơ bản — đo hình / tiếng (không AI, nhanh)", "local": "Local — Qwen3-VL + Whisper (trên máy)",
           "claude": "Claude Code (tài khoản Claude)", "codex": "Codex (tài khoản ChatGPT)",
           "agy": "Antigravity (tài khoản Google)"}
TAGS = {"can_canh": "Cận cảnh sản phẩm", "toan_canh": "Sản phẩm toàn cảnh", "thao_tac": "Tay cầm / thao tác",
        "dung_thu": "Lắp vào / dùng thử", "mo_hop": "Mở hộp / bao bì", "chi_tiet": "Chi tiết / chất liệu / logo",
        "nguoi": "Người / gương mặt", "khac": "Khác / không liên quan"}
HOOK_TAGS = ("can_canh", "mo_hop", "dung_thu")
PER_SHEET, COLS = 12, 4
TILE_W, TILE_H = 320, 180


def key(sid: str, start: float) -> str:
    return f"{sid}|{float(start):.2f}"


def items(b: dict, res: dict) -> list[tuple[str, dict]]:
    srcs = {s["id"]: s for s in b["state"]["sources"] if s["status"] == "ok"}
    out = [(sid, g) for sid, r in res.items() if sid in srcs for g in r.get("segments", [])
           if "cảnh đen" not in g.get("bad", [])]
    return sorted(out, key=lambda x: (x[0], x[1]["start"]))


def sheets(b: dict, its: list, out_dir: Path, progress=None) -> list[dict]:
    """Ảnh giữa từng đoạn -> lưới 4x3, góc trên trái ghi số thứ tự toàn cục (1..N)."""
    from PIL import Image, ImageDraw, ImageFont
    from .quickedit.deep import _jpeg
    srcs = {s["id"]: s for s in b["state"]["sources"]}
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        font = ImageFont.truetype("arialbd.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    res = []
    for k in range(0, len(its), PER_SHEET):
        chunk = its[k:k + PER_SHEET]
        rows = -(-len(chunk) // COLS)
        sheet = Image.new("RGB", (COLS * TILE_W, rows * TILE_H), (10, 14, 22))
        for j, (sid, g) in enumerate(chunk):
            if progress:
                progress(f"Chụp khung đoạn {k + j + 1}/{len(its)}…")
            s = srcs[sid]
            t = 0.0 if s["kind"] == "image" else (g["start"] + g["end"]) / 2
            data = _jpeg(s["path"], t, 360)
            tile = Image.new("RGB", (TILE_W, TILE_H), (20, 26, 36))
            if data:
                im = Image.open(io.BytesIO(data)).convert("RGB")
                im.thumbnail((TILE_W, TILE_H))
                tile.paste(im, ((TILE_W - im.width) // 2, (TILE_H - im.height) // 2))
            d = ImageDraw.Draw(tile)
            n = str(k + j + 1)
            d.rectangle([0, 0, 18 + 19 * len(n), 40], fill=(255, 214, 0))
            d.text((8, 3), n, fill=(0, 0, 0), font=font)
            sheet.paste(tile, ((j % COLS) * TILE_W, (j // COLS) * TILE_H))
        f = out_dir / f"luoi_{k // PER_SHEET + 1:02d}.jpg"
        sheet.save(f, quality=85)
        res.append({"file": str(f), "first": k + 1, "last": k + len(chunk)})
    return res


def prompt(b: dict, first: int, last: int, files: list[str]) -> str:
    p = b.get("product") or {}
    return (f"Bạn xem ảnh lưới khung hình từ các video quay sản phẩm '{p.get('name') or 'sản phẩm'}'. Mỗi ô có SỐ "
            f"màu vàng ở góc trên trái (từ {first} đến {last}) = 1 đoạn cảnh. Gắn nhãn TỪNG ô.\n\n"
            f"NHÃN (chọn đúng 1): {json.dumps(TAGS, ensure_ascii=False)}\n"
            "hook = true CHỈ cho khoảng 1/4 số ô ĐẸP NHẤT để làm CẢNH MỞ ĐẦU video bán hàng (sản phẩm rõ, đẹp, gây chú "
            "ý); các ô còn lại hook = false.\n"
            "mo_ta = 3–10 chữ tiếng Việt mô tả ô (VD: 'tay lắp ốp vào iPhone', 'cận mặt lưng ốp trong').\n"
            f"Ảnh: {', '.join(Path(f).name for f in files)}.\n"
            'CHỈ TRẢ VỀ 1 OBJECT JSON: {"canh": [{"so": 1, "nhan": "can_canh", "hook": true, "mo_ta": "..."}, ...]}')


def _apply(text: str, its: list, tags: dict) -> int:
    data = AT.parse_json(text)
    rows = data.get("canh") if isinstance(data, dict) else data
    n = 0
    for r in rows or []:
        try:
            i = int(r.get("so")) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        if not 0 <= i < len(its):
            continue
        tag = str(r.get("nhan") or "khac").strip()
        sid, g = its[i]
        tags[key(sid, g["start"])] = {"tag": tag if tag in TAGS else "khac", "hook": bool(r.get("hook")),
                                      "mo_ta": " ".join(str(r.get("mo_ta") or "").split())[:80]}
        n += 1
    return n


def res_score(res: dict, k: str) -> float:
    sid, st = k.split("|")
    return next((g["score"] for g in (res.get(sid) or {}).get("segments", []) if f"{g['start']:.2f}" == st), 0.0)


def speech(b: dict, progress=None, cancel=None) -> dict:
    """Whisper trên máy: lời nói trong video nguồn (đoạn có người nói -> biết để giữ / tránh chồng giọng đọc)."""
    from .transcribe import transcribe_range
    out = {}
    for s in b["state"]["sources"]:
        if cancel and cancel():
            break
        if s["status"] != "ok" or s["kind"] != "video" or not s.get("has_audio", True):
            continue
        if progress:
            progress(f"Whisper nghe lời nói: {s['name']}…")
        try:
            ws = transcribe_range(s["path"], 0.0, float(s.get("duration") or 0))
        except Exception as e:  # noqa: BLE001 — thiếu Whisper: bỏ qua phần lời nói, vẫn gắn nhãn hình
            out["_error"] = str(e)[:200]
            break
        if ws:
            out[s["id"]] = [[round(w["s"], 2), round(w["e"], 2), w["w"]] for w in ws]
    return out


def label(b: dict, engine: str, progress=None, cancel=None, runner=None, listen: bool = True) -> dict:
    """Gắn nhãn nội dung toàn bộ đoạn cảnh. engine = basic -> không làm gì (xóa nhãn cũ)."""
    if engine not in ENGINES:
        raise NB.CloneError(f"Máy phân tích không hợp lệ: {engine}")
    say = progress or (lambda s: None)
    if engine == "basic":                                # không AI xem hình — vẫn nghe lời nói (Whisper trên máy)
        sp = speech(b, say, cancel) if listen else {}
        b["content"] = {"engine": "basic", "time": NB._now(), "tags": {}, "segments": 0, "speech": sp}
        NB.save(b)
        return {"engine": "basic", "labeled": 0, "speech": speech_stats(sp)}
    res = NB.analyses(b)
    its = items(b, res)
    if not its:
        raise NB.CloneError("Chưa có đoạn cảnh nào — quét lại")
    wd = NB.batch_dir(b["project_dir"], b["id"]) / "noi_dung"
    shs = sheets(b, its, wd, say)
    tags: dict = {}
    t0 = time.time()
    if engine == "local":                                # Qwen3-VL: ngữ cảnh nhỏ -> mỗi lần 1 lưới
        for k, sh in enumerate(shs):
            if cancel and cancel():
                break
            say(f"Qwen3-VL xem lưới {k + 1}/{len(shs)}…")
            _apply(AT.ask("local", prompt(b, sh["first"], sh["last"], [sh["file"]]), wd, None, runner,
                          images=[sh["file"]]), its, tags)
    else:                                                # CLI: tối đa 8 lưới (96 đoạn) mỗi lần hỏi
        for k in range(0, len(shs), 8):
            grp = shs[k:k + 8]
            say(f"{AT.ENGINES.get(engine, engine)} xem {len(grp)} lưới ({grp[0]['first']}–{grp[-1]['last']})…")
            _apply(AT.ask(engine, prompt(b, grp[0]["first"], grp[-1]["last"], [g["file"] for g in grp]), wd, say,
                          runner, images=[g["file"] for g in grp]), its, tags)
    hooks = [(res_score(res, k), k) for k, v in tags.items() if v["hook"]]
    cap = max(2, round(len(its) * 0.25))
    if len(hooks) > cap:                                 # AI chọn mở đầu quá nhiều -> giữ các đoạn điểm cao nhất
        for _, k in sorted(hooks, reverse=True)[cap:]:
            tags[k]["hook"] = False
    content = {"engine": engine, "time": NB._now(), "seconds": round(time.time() - t0, 1), "tags": tags,
               "segments": len(its)}
    content["speech"] = speech(b, say, cancel) if listen else {}       # lời thoại: mọi máy phân tích đều nghe
    b["content"] = content
    NB.save(b)
    count = {}
    for v in tags.values():
        count[v["tag"]] = count.get(v["tag"], 0) + 1
    return {"engine": engine, "labeled": len(tags), "segments": len(its), "count": count,
            "hooks": sum(1 for v in tags.values() if v["hook"]), "speech": speech_stats(content["speech"])}


# ------------------------------------------------------------------ lời thoại gốc
def speech_stats(sp: dict) -> dict:
    vids = [k for k in (sp or {}) if not k.startswith("_")]
    return {"videos": len(vids), "words": sum(len(sp[k]) for k in vids), "error": (sp or {}).get("_error")}


def lines(words: list, gap: float = 0.7, max_words: int = 16) -> list[tuple[float, float, str]]:
    """[[s, e, chữ]] -> câu (theo dấu câu / khoảng nghỉ / độ dài)."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if nxt is None or str(w[2]).rstrip()[-1:] in ".!?…" or len(cur) >= max_words or nxt[0] - w[1] > gap:
            out.append((float(cur[0][0]), float(cur[-1][1]), " ".join(str(x[2]).strip() for x in cur).strip()))
            cur = []
    return [x for x in out if x[2]]


def segment_text(b: dict, sid: str, start: float, end: float) -> str:
    ws = ((b.get("content") or {}).get("speech") or {}).get(sid) or []
    return " ".join(str(w[2]).strip() for w in ws if w[1] > start and w[0] < end).strip()


def transcript(b: dict, max_chars: int | None = None) -> str:
    """Toàn bộ lời thoại gốc theo từng video (có mốc giây) — để xem và đưa AI viết kịch bản."""
    sp = (b.get("content") or {}).get("speech") or {}
    names = {s["id"]: s["name"] for s in (b.get("state") or {}).get("sources", [])}
    parts = []
    for sid, ws in sp.items():
        if sid.startswith("_") or not ws:
            continue
        ls = lines(ws)
        parts.append(f"[{names.get(sid, sid)}]\n" + "\n".join(f"{a:.1f}–{e:.1f}s: {t}" for a, e, t in ls))
    txt = "\n\n".join(parts)
    return txt[:max_chars] + "\n…(cắt bớt)" if max_chars and len(txt) > max_chars else txt


# ------------------------------------------------------------------ câu kịch bản -> nhãn cảnh hợp
WORD_TAGS = [(("chống sốc", "rơi", "va đập", "bảo vệ", "cầm", "bấm", "thao tác"), ("thao_tac", "dung_thu")),
             (("lắp", "vừa khít", "ôm", "mỏng", "nhẹ", "gắn", "dùng thử", "đeo"), ("dung_thu", "thao_tac")),
             (("chất liệu", "viền", "logo", "camera", "nút", "chi tiết", "đường may", "bề mặt"), ("chi_tiet", "can_canh")),
             (("hộp", "đóng gói", "quà", "tặng", "mở"), ("mo_hop",)),
             (("đẹp", "màu", "kiểu", "mẫu", "sang", "xịn", "trong suốt"), ("can_canh", "toan_canh"))]


def tags_for_sentence(text: str) -> tuple:
    t = (text or "").lower()
    out = []
    for words, tg in WORD_TAGS:
        if any(w in t for w in words):
            out += [x for x in tg if x not in out]
    return tuple(out)
