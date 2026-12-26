"""Phase 7 — đưa lồng tiếng (các câu ĐÃ CHỐT ở khu 8) vào TIMELINE của KLACUT, gắn chặt với cảnh quay.

Mỗi câu = 1 clip âm thanh trên track riêng "Lồng tiếng AI", file đã co/giãn đúng như khi dựng ở khu 8 (atempo, không đổi
cao độ, KHÔNG cắt lời). Clip mang neo `dub` = {rid, line, src_time (giây trong VIDEO NGUỒN), anchor_media, offset}:
vị trí trên timeline LUÔN tính lại từ clip video đang chứa thời điểm nguồn đó:

    start = clip_video.start + (src_time - clip_video.src_in) / clip_video.speed + offset + clip_lồng_tiếng.src_in

-> dịch / cắt / trim / đổi tốc độ / xóa cảnh trên timeline, câu lồng tiếng tự theo cảnh (sync() chạy sau MỌI lệnh sửa
dự án trong Session.execute). Cảnh chứa câu bị xóa -> câu tắt tiếng + đánh dấu "mất cảnh" (không xóa, không cắt lời).
Người dùng tự kéo clip lồng tiếng -> giữ độ lệch đó (offset) và vẫn bám cảnh.

Tiếng gốc theo lựa chọn ở khu 8 (duck = giảm / mute = tắt ở đoạn có lời / keep = giữ): duck/mute -> tắt tiếng clip video
gốc, đặt "tiếng gốc đã xử lý" (cả bài, cùng mốc thời gian nguồn) trên track riêng, mỗi clip soi gương 1 clip video
(cùng start / src_in / src_out / tốc độ) -> không bao giờ chồng 2 lớp tiếng gốc.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from ...util import find_binary

DUB_TRACK_NAME = "Lồng tiếng AI"
BED_TRACK_NAME = "Tiếng gốc (đã xử lý ở đoạn lồng tiếng)"
TOL = 1e-3


# ---------------------------------------------------------------------------------------------- tính toán
def _anchor_for(p: dict, mids: set[str], t: float) -> dict | None:
    """Clip video dùng media nguồn và chứa thời điểm nguồn t (ưu tiên track video nền, rồi các track video khác)."""
    vids = [tr for tr in p["tracks"] if tr["kind"] == "video"]
    for tr in vids:
        for c in tr["clips"]:
            if c.get("media") in mids and float(c["src_in"]) - TOL <= t < float(c["src_out"]) - TOL:
                return c
    return None


def expected_start(p: dict, c: dict) -> float | None:
    d = c["dub"]
    a = _anchor_for(p, {d["anchor_media"]}, float(d["src_time"]))
    if a is None:
        return None
    sp = max(float(a.get("speed", 1.0)), 1e-6)
    return max(0.0, float(a["start"]) + (float(d["src_time"]) - float(a["src_in"])) / sp
               + float(d.get("offset", 0.0)) + float(c.get("src_in", 0.0)))


def dub_clips(p: dict, rid: str | None = None):
    for tr in p["tracks"]:
        for c in tr["clips"]:
            if c.get("dub") and (rid is None or c["dub"].get("rid") == rid):
                yield tr, c


def sync(work: dict, old: dict | None = None) -> dict:
    """Đặt lại vị trí mọi clip lồng tiếng + tiếng gốc đã xử lý theo cảnh. Gọi sau mỗi lệnh sửa dự án.
    Không có clip lồng tiếng -> không làm gì (dự án cũ không bị ảnh hưởng)."""
    stats = {"moved": 0, "orphan": 0, "user_offset": 0, "bed": 0}
    if not any(c.get("dub") or c.get("dub_bed") for t in work["tracks"] for c in t["clips"]):
        return stats
    old_clips = {c["id"]: c for t in (old or {}).get("tracks", []) for c in t["clips"]} if old else {}
    for tr, c in list(dub_clips(work)):
        d = c["dub"]
        exp = expected_start(work, c)
        o = old_clips.get(c["id"])
        if o is not None and o.get("dub") and exp is not None:
            exp_old = expected_start(old, o)
            moved_by_user = abs(float(c["start"]) - float(o["start"])) > TOL
            if moved_by_user and exp_old is not None and abs(float(o["start"]) - exp_old) < 0.01 \
                    and abs(exp - exp_old) < TOL:                     # người dùng kéo clip lồng tiếng -> giữ độ lệch
                d["offset"] = round(float(d.get("offset", 0.0)) + float(c["start"]) - float(o["start"]), 4)
                exp = expected_start(work, c)
                stats["user_offset"] += 1
        if exp is None:
            if not d.get("orphan"):
                d["orphan"], d["mute_before"] = True, bool(c.get("mute"))
                c["mute"] = True
            stats["orphan"] += 1
            continue
        if d.get("orphan"):
            d["orphan"] = False
            c["mute"] = bool(d.pop("mute_before", False))
        if abs(float(c["start"]) - exp) > TOL:
            c["start"] = round(exp, 4)
            stats["moved"] += 1
        tr["clips"].sort(key=lambda x: (float(x["start"]), x["id"]))
    stats["bed"] = _sync_bed(work)
    return stats


def _sync_bed(p: dict) -> int:
    """Tiếng gốc đã xử lý: đúng 1 clip soi gương cho mỗi clip video gốc đã bị tắt tiếng bởi lồng tiếng."""
    beds = [(tr, c) for tr in p["tracks"] for c in tr["clips"] if c.get("dub_bed")]
    if not beds:
        return 0
    by_rid: dict[str, tuple[dict, dict]] = {}
    for tr, c in beds:
        by_rid.setdefault(c["dub_bed"]["rid"], (tr, c))
    from ...project import next_id
    n = 0
    for rid, (btr, proto) in by_rid.items():
        info = proto["dub_bed"]
        anchors = [c for tr in p["tracks"] if tr["kind"] == "video" for c in tr["clips"]
                   if c.get("media") == info["anchor_media"] and c.get("dub_src_muted") == rid and c.get("mute")]
        mine = [c for c in btr["clips"] if (c.get("dub_bed") or {}).get("rid") == rid]
        keep = {}
        for c in mine:
            aid = c["dub_bed"].get("anchor")
            if aid in {a["id"] for a in anchors} and aid not in keep:
                keep[aid] = c
        btr["clips"] = [c for c in btr["clips"] if (c.get("dub_bed") or {}).get("rid") != rid or c in keep.values()]
        for a in anchors:
            c = keep.get(a["id"])
            if c is None:                                   # cảnh mới (vd. vừa cắt đôi) -> thêm lớp tiếng gốc tương ứng
                c = {k: v for k, v in proto.items() if k not in ("id",)}
                c["dub_bed"] = {**info, "anchor": a["id"]}
                c["id"] = next_id(p, "c")
                btr["clips"].append(c)
            for k in ("start", "src_in", "src_out", "speed", "volume", "fade_in", "fade_out"):
                if c.get(k) != a.get(k):
                    c[k] = a.get(k, 1.0 if k in ("speed", "volume") else 0.0)
                    n += 1
        btr["clips"].sort(key=lambda x: (float(x["start"]), x["id"]))
    return n


# ---------------------------------------------------------------------------------------------- tạo file
def _ff(args: list[str]) -> None:
    r = subprocess.run([find_binary("ffmpeg") or "ffmpeg", "-hide_banner", "-nostdin", "-y", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError("FFmpeg lỗi: " + (r.stderr or "")[-600:])


def fitted_take(out_dir: Path, line_id: str, take: str, tempo: float, gain_db: float) -> Path:
    """File giọng đã co/giãn đúng như khi dựng (không đổi cao độ, không cắt). Tên theo nội dung -> không bao giờ ghi đè."""
    key = hashlib.sha1(json.dumps([str(take), round(tempo, 4), round(gain_db, 2)]).encode()).hexdigest()[:12]
    out = out_dir / f"{line_id}_{key}.wav"
    if not out.exists():
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part.wav")
        chain = [f"atempo={tempo:.4f}"] if abs(tempo - 1.0) > 1e-4 else []
        if abs(gain_db) > 1e-3:
            chain.append(f"volume={10 ** (gain_db / 20):.4f}")
        chain += ["aresample=48000", "aformat=sample_fmts=s16:channel_layouts=stereo"]
        _ff(["-i", str(take), "-af", ",".join(chain), "-c:a", "pcm_s16le", str(tmp)])
        tmp.replace(out)
    return out


def bed_audio(out_dir: Path, src: str, src_sha: str, regions, background: str, duck_db: float) -> Path:
    """Tiếng gốc cả bài, giảm/tắt ở vùng có lời lồng tiếng (cùng công thức khu 8), giữ nguyên mốc thời gian nguồn."""
    from . import mix as M
    key = hashlib.sha1(json.dumps([src_sha, regions, background, round(duck_db, 2)]).encode()).hexdigest()[:12]
    out = out_dir / f"tieng_goc_{background}_{key}.flac"
    if not out.exists():
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part.flac")
        gain = 0.0 if background == "mute" else 10 ** (duck_db / 20)
        af = f"aresample=48000,aformat=sample_fmts=s16:channel_layouts=stereo,volume='{M.gain_expr(regions, gain)}':eval=frame"
        _ff(["-i", src, "-vn", "-af", af, "-c:a", "flac", str(tmp)])
        tmp.replace(out)
    return out


def plan(rp, ids: list[str] | None = None) -> dict:
    """Chuẩn bị (KHÔNG sửa dự án): kiểm câu đã chốt, tạo file giọng đã căn + tiếng gốc đã xử lý."""
    from . import glossary as G
    from . import mix as M
    from . import script as S
    from . import tts_env
    d = rp.load()
    dub = d.get("dub") or {}
    src = d.get("source") or {}
    if not src.get("path") or not Path(src["path"]).exists():
        raise RuntimeError("Remake chưa có video nguồn")
    entries, eng = G.load(), tts_env.ENGINE["id"]
    lines = [ln for ln in dub.get("lines", []) if ln.get("mode", "dub") == "dub" and (ln.get("text") or "").strip()]
    if not lines:
        raise RuntimeError("Chưa có câu lồng tiếng nào")
    bad, unconf = [], []
    for ln in lines:
        st = S.stale(ln, dub, entries, eng)
        if st or not Path((ln.get("take") or {}).get("path", "")).exists():
            bad.append(ln["id"])
        elif not S.is_confirmed(ln, st):
            unconf.append(ln["id"])
    if bad:
        raise RuntimeError(f"{len(bad)} câu chưa có giọng khớp lời hiện tại ({', '.join(bad[:8])}) — tạo giọng, nghe, chốt ở khu 8")
    if unconf:
        raise RuntimeError(f"Còn {len(unconf)} câu CHƯA CHỐT ({', '.join(unconf[:8])}) — timeline chỉ dùng các bản giọng "
                           "bạn đã chốt ở khu 8 (nghe thử rồi bấm '✓ Chốt câu này')")
    from ..providers.local_tts import _duration
    for ln in lines:                                  # file giọng đúng như lúc tạo
        real = _duration(ln["take"]["path"])
        if real is None or abs(real - float(ln["take"]["duration"])) > 0.05:
            raise RuntimeError(f"File giọng câu {ln['id']} không khớp lúc tạo — tạo lại câu đó ở khu 8")
    longs = [ln["id"] for ln in lines if (S.fit(ln, dub) or {}).get("status") == "long" and not ln.get("long_ok")]
    if longs:
        raise RuntimeError(f"Câu dài hơn cảnh chưa chọn cách xử lý: {', '.join(longs)} — ở khu 8 chọn 'Tăng tốc câu "
                           "cho vừa' / 'Cho phép tràn (giữ đủ lời)' / sửa lời. Không tự cắt lời.")
    out_dir = rp.dir / "dub" / "timeline"
    gain = float(dub.get("voice_gain_db", 0.0))
    rows = []
    for ln in lines:
        ft = S.fit(ln, dub)
        if ids and ln["id"] not in ids:
            rows.append({"id": ln["id"], "skip": True})
            continue
        f = fitted_take(out_dir, ln["id"], ln["take"]["path"], float(ft["tempo"]), gain)
        rows.append({"id": ln["id"], "text": ln["text"], "file": str(f), "src_time": float(ft["place"]),
                     "out_duration": float(ft["out_duration"]), "tempo": float(ft["tempo"]), "status": ft["status"],
                     "take": ln["take"]["path"], "voice": S.effective(ln, dub)[0], "scene": ln.get("scene"),
                     "start": ln["start"], "end": ln["end"]})
    bg = dub.get("background", "duck")
    bed = None
    info = (src.get("check") or {}).get("info") or {}
    if bg != "keep" and info.get("has_audio", True):
        regs_in = []
        for ln in lines:
            ft = S.fit(ln, dub)
            regs_in.append({**ln, "start": min(ln["start"], ft["place"]), "end": max(ln["end"], ft["place"] + ft["out_duration"])})
        regions = M.duck_regions(regs_in, float(info.get("duration") or 0) or 1e9)
        bed = str(bed_audio(out_dir, src["path"], src.get("sha256", ""), regions, bg, float(dub.get("duck_db", -20))))
    return {"rid": d["id"], "name": d.get("name"), "source": src, "background": bg,
            "lines": rows, "bed": bed}


# ---------------------------------------------------------------------------------------------- trạng thái
def status(p: dict, rp) -> dict:
    """So timeline với khu 8: câu nào khớp / cần cập nhật / mất cảnh / chưa đưa vào."""
    from . import script as S
    d = rp.load()
    dub = d.get("dub") or {}
    rid = d["id"]
    on_tl = {}
    for tr, c in dub_clips(p, rid):
        on_tl.setdefault(c["dub"]["line"], []).append((tr, c))
    rows = []
    for ln in dub.get("lines", []):
        if ln.get("mode", "dub") != "dub" or not (ln.get("text") or "").strip():
            continue
        clips = on_tl.get(ln["id"], [])
        ft = S.fit(ln, dub) if ln.get("take") else None
        if not clips:
            st = "chưa đưa vào"
        elif any(c["dub"].get("orphan") for _, c in clips):
            st = "mất cảnh"
        elif clips[0][1]["dub"].get("take") != ln.get("confirmed") or (ft and abs(
                float(clips[0][1]["dub"].get("tempo", 0)) - float(ft["tempo"])) > 1e-3):
            st = "cần cập nhật"
        else:
            st = "khớp"
        rows.append({"id": ln["id"], "state": st, "clips": [c["id"] for _, c in clips],
                     "start": [round(float(c["start"]), 3) for _, c in clips]})
    cnt = {}
    for r in rows:
        cnt[r["state"]] = cnt.get(r["state"], 0) + 1
    tracks = sorted({tr["id"] for tr, _ in dub_clips(p, rid)})
    return {"rows": rows, "count": cnt, "tracks": tracks, "on_timeline": bool(tracks)}
