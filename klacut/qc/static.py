"""Phép kiểm trên DỮ LIỆU DỰ ÁN (không cần dựng video): QC04 / QC05 / QC06 / QC07 / QC08.

Mọi phép kiểm đọc project.json thật + ffprobe file nguồn thật. Không có dữ liệu mẫu cố định.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from .. import project as P
from ..transitions import DEFAULT_XFADE, is_xfade
from .findings import finding
from .probe import ProbeError, probe, same_file

GAP_TECH = 0.1          # khoảng trống <= 0,1 s (≈ 3 khung) = lỗi kỹ thuật, sửa an toàn bằng kéo dài clip trước
CPS_MAX = 22.0          # ký tự / giây tối đa của một dòng phụ đề (đọc kịp)
CAP_MIN = 0.4           # giây
CAP_LONG = 8.0
SRC_TOL = 0.05
# câu Whisper hay tự "bịa" khi đoạn âm thanh không có lời (tiếng ồn, nhạc) — so khớp không dấu
WHISPER_HALLUCINATIONS = ("ghien mi go", "subscribe cho kenh", "dang ky kenh", "hay dang ky", "dang ki kenh",
                          "cam on cac ban da theo doi", "cam on cac ban da xem", "la la school", "nhom subteam")


def _visual_tracks(p):
    return [t for t in p["tracks"] if t["kind"] == "video"]


def _audible(p, tr, c) -> bool:
    if c.get("kind") in ("text", "mg") or not c.get("media"):
        return False
    m = p["media"].get(c["media"]) or {}
    if m.get("kind") == "image" or not m.get("has_audio"):
        return False
    if c.get("mute") or tr.get("mute") or float(c.get("volume", 1.0)) * float(tr.get("volume", 1.0)) <= 1e-4:
        return False
    return True


def _role(tr, c) -> str:
    r = c.get("role") or ("music" if tr["kind"] == "audio" else "main")
    return "speech" if r in ("main", "voice", "speech") else ("sfx" if r == "sfx" else "music")


# ------------------------------------------------------------------ QC08 media
def check_media(rep, p, sess_dir=None, relink_dirs=None):
    from .. import relink as RL
    used = {}
    for tr in p["tracks"]:
        for c in tr["clips"]:
            if c.get("media"):
                used.setdefault(c["media"], []).append((tr, c))
                if c["media"] not in p["media"]:
                    rep.add(finding("QC08", "asset_link", "BLOCKER", "verified", "Clip trỏ tới media không có trong dự án",
                                    t0=c.get("start"), track=tr["id"], clip=c["id"],
                                    evidence=f"clip {c['id']} dùng media '{c['media']}' — không có trong danh sách media",
                                    fix="Xóa clip hoặc import lại media rồi đặt lại clip"))
    dirs = None
    for mid, m in p["media"].items():
        refs = used.get(mid, [])
        path = m.get("path") or ""
        if not refs:
            continue
        first = refs[0]
        if RL.media_missing(m):
            if dirs is None:
                dirs = RL.search_dirs(p, sess_dir, relink_dirs)
            cands = RL.find_candidates(m, dirs)
            good = [c for c in cands if c["ok"]]
            af = None
            if len(good) == 1:
                af = {"op": "relink", "safe": True, "media": mid, "path": good[0]["path"],
                      "why": good[0]["why"], "affects": [c["id"] for _, c in refs]}
            ev = f"không thấy file: {path}"
            if good:
                ev += f" — tìm thấy {len(good)} file khớp ({good[0]['path']}{'…' if len(good) > 1 else ''})"
            rep.add(finding("QC08", "media_missing", "BLOCKER", "verified",
                            f"Thiếu file nguồn: {m.get('name') or Path(path).name}", t0=first[1].get("start"),
                            track=first[0]["id"], clip=first[1]["id"], evidence=ev,
                            measured={"path": path, "candidates": [c["path"] for c in good][:5]},
                            fix=("Relink tới file tìm thấy (cùng tên, thời lượng khớp)" if af else
                                 "Relink thủ công: chọn thư mục mới chứa file gốc"), autofix=af))
            continue
        try:
            info = probe(path)
        except (ProbeError, OSError) as e:
            rep.add(finding("QC08", "codec", "BLOCKER", "verified", f"Không đọc được file nguồn: {Path(path).name}",
                            t0=first[1].get("start"), track=first[0]["id"], clip=first[1]["id"],
                            evidence=f"ffprobe lỗi: {e}", fix="Chuyển file sang MP4 H.264 / WAV rồi relink"))
            continue
        if m.get("kind") in ("video", "image") and not info.get("video"):
            rep.add(finding("QC08", "no_video_stream", "BLOCKER", "verified", f"File không có luồng hình: {Path(path).name}",
                            t0=first[1].get("start"), clip=first[1]["id"], track=first[0]["id"],
                            evidence="ffprobe: không có video stream", fix="Kiểm tra lại file nguồn"))
        aud = [(tr, c) for tr, c in refs if _audible(p, tr, c)]
        if aud and not info.get("audio"):
            tr, c = aud[0]
            rep.add(finding("QC08", "audio_stream", "ERROR", "verified", f"Media khai báo có tiếng nhưng file không có audio: "
                            f"{Path(path).name}", t0=c.get("start"), track=tr["id"], clip=c["id"],
                            evidence="ffprobe: không có audio stream", fix="Kiểm tra file nguồn / tắt tiếng clip"))
        dur = float(info.get("duration") or m.get("duration") or 0)
        for tr, c in refs:
            if "src_in" not in c or m.get("kind") == "image" or dur <= 0:
                continue
            if float(c["src_out"]) > dur + SRC_TOL:
                over = float(c["src_out"]) - dur
                rep.add(finding("QC04", "src_out_beyond", "ERROR", "verified", "Điểm ra của clip vượt quá độ dài file nguồn",
                                t0=P.clip_end(c) - over, t1=P.clip_end(c), track=tr["id"], clip=c["id"],
                                evidence=f"src_out {float(c['src_out']):.3f}s > thời lượng file {dur:.3f}s (thừa {over:.3f}s)",
                                threshold=f"≤ thời lượng file + {SRC_TOL}s",
                                fix="Cắt điểm ra về đúng cuối file (clip ngắn lại — cần duyệt vì đổi thời lượng)",
                                autofix={"op": "clamp_src_out", "safe": False, "clip": c["id"], "src_out": round(dur, 3),
                                         "affects": [c["id"]]}))
    rep.ran("Media nguồn (tồn tại / codec / audio / điểm vào-ra)", "QC08")


# ------------------------------------------------------------------ QC06 timeline
def check_timeline(rep, p):
    D = P.timeline_duration(p)
    vt = _visual_tracks(p)
    visual = [(t, c) for t in vt for c in t["clips"]]
    if not any(t["clips"] for t in p["tracks"]):
        rep.add(finding("QC06", "empty", "BLOCKER", "verified", "Timeline trống", evidence="không có clip nào",
                        fix="Thêm clip hoặc dựng nháp"))
        rep.ran("Timeline (khoảng trống / chồng / chuyển cảnh / duration / mute)", "QC06")
        return
    if vt and all(t.get("hidden") for t in vt if t["clips"]) and visual:
        rep.add(finding("QC06", "all_hidden", "BLOCKER", "verified", "Mọi track hình đang ẨN — bản xuất sẽ chỉ có màn đen",
                        evidence=", ".join(t["id"] for t in vt if t["clips"]), fix="Bật hiển thị track hình"))
    solo = [t["id"] for t in p["tracks"] if t.get("solo")]
    if solo:
        rep.add(finding("QC06", "solo", "WARNING", "threshold", f"Đang SOLO track {', '.join(solo)} — bản xuất chỉ có tiếng/hình các "
                        "track này", evidence="track.solo = true", fix="Tắt solo trước khi xuất nếu không chủ ý"))
    for t in p["tracks"]:
        if t.get("mute") and t["kind"] in ("audio", "video"):
            voice = [c for c in t["clips"] if (c.get("role") in ("voice", "main", "speech")) and c.get("media")
                     and (p["media"].get(c["media"]) or {}).get("has_audio")]
            if voice and t["kind"] == "audio":
                rep.add(finding("QC06", "voice_track_muted", "WARNING", "threshold",
                                f"Track {t['id']} chứa giọng đọc / lời thoại nhưng đang TẮT TIẾNG", track=t["id"],
                                t0=float(voice[0]["start"]), evidence=f"{len(voice)} clip giọng trên track bị mute",
                                fix="Bật tiếng track nếu không chủ ý"))
        if t.get("hidden") and t["clips"] and t["kind"] in ("video", "text") and not all(x.get("hidden") for x in vt):
            rep.add(finding("QC06", "track_hidden", "INFO", "threshold", f"Track {t['id']} đang ẩn ({len(t['clips'])} clip)",
                            track=t["id"], evidence="track.hidden = true", fix="Bật lại nếu muốn xuất track này"))
    # độ dài / tốc độ
    for t in p["tracks"]:
        for c in t["clips"]:
            if c.get("kind") == "text" or "src_in" not in c:
                if float(c.get("duration", 0)) <= 0:
                    rep.add(finding("QC06", "duration", "ERROR", "verified", "Clip chữ có thời lượng ≤ 0",
                                    t0=c.get("start"), track=t["id"], clip=c["id"],
                                    evidence=f"duration = {c.get('duration')}", fix="Đặt lại thời lượng"))
                continue
            if float(c.get("speed", 1.0)) <= 0:
                rep.add(finding("QC06", "speed", "BLOCKER", "verified", "Tốc độ clip ≤ 0", t0=c["start"], track=t["id"],
                                clip=c["id"], evidence=f"speed = {c.get('speed')}", fix="Đặt tốc độ > 0"))
            elif float(c["src_out"]) - float(c["src_in"]) <= 1e-3:
                rep.add(finding("QC06", "duration", "BLOCKER", "verified", "Clip có điểm ra ≤ điểm vào (độ dài 0)",
                                t0=c["start"], track=t["id"], clip=c["id"],
                                evidence=f"src_in {c['src_in']} / src_out {c['src_out']}", fix="Cắt lại clip"))
            if float(c["start"]) < -1e-3:
                rep.add(finding("QC06", "negative_start", "ERROR", "verified", "Clip bắt đầu trước 0 s", t0=0.0,
                                track=t["id"], clip=c["id"], evidence=f"start = {c['start']}", fix="Dời clip về ≥ 0"))
    # khoảng trống hình (theo mọi track hình hiển thị, clip phủ toàn khung)
    if vt and D > 0:
        base = vt[0]
        cover = sorted(((float(c["start"]), P.clip_end(c), c) for t in vt if not t.get("hidden") for c in t["clips"]
                        if t is base or not c.get("pip")), key=lambda x: x[0])
        caps = [(float(i["start"]), float(i["end"])) for i in p["captions"]["items"]]
        texts = [(float(c["start"]), P.clip_end(c)) for t in p["tracks"] if t["kind"] == "text" for c in t["clips"]]
        cur, prev = 0.0, None
        for s, e, c in cover:
            if s > cur + 1e-3:
                g = s - cur
                titled = any(a < s and b > cur for a, b in caps + texts)
                tech = g <= GAP_TECH + 1e-6 and prev is not None
                af = None
                if tech:
                    pc = prev[2]
                    pm = p["media"].get(pc.get("media")) or {}
                    room = (float(pm.get("duration") or 0) - float(pc.get("src_out", 0))) / max(float(pc.get("speed", 1)), 1e-6)
                    if pm.get("kind") == "image" or room >= g - 1e-6:
                        af = {"op": "fill_gap", "safe": True, "clip": pc["id"], "extend": round(g, 4),
                              "image": pm.get("kind") == "image", "affects": [pc["id"]]}
                rep.add(finding("QC06", "gap", "WARNING" if not tech else "ERROR",
                                "verified" if tech else "threshold",
                                ("Khoảng trống kỹ thuật (khung đen) giữa hai clip" if tech else
                                 "Khoảng trống trên timeline — màn đen" + (" (có chữ trên nền đen)" if titled else "")),
                                t0=cur, t1=s, track=base["id"], clip=c["id"],
                                evidence=f"không có hình từ {cur:.3f}s tới {s:.3f}s ({g:.3f}s)",
                                threshold=f"khoảng trống ≤ {GAP_TECH}s coi là lỗi kỹ thuật",
                                fix=("Kéo dài clip trước để lấp (không dời clip nào khác)" if af else
                                     "Kéo clip lại hoặc đặt hình nền nếu không chủ ý"), autofix=af))
            if e > cur:
                cur, prev = e, (s, e, c)
        if cur < D - 1e-3 and cover:
            late_caps = [i for i, it in enumerate(p["captions"]["items"]) if float(it["end"]) > cur + 1e-3]
            only_caps = not any(P.clip_end(c) > cur + 1e-3 for t in p["tracks"] if t["kind"] == "text" for c in t["clips"])
            af = None
            if late_caps and only_caps:
                words_after = any(float(w.get("s", 0)) >= cur - 0.05 for i in late_caps
                                  for w in (p["captions"]["items"][i].get("words") or []))
                af = {"op": "clamp_captions_end", "safe": (D - cur) <= 1.0 and not words_after, "end": round(cur, 3),
                      "indices": late_caps, "affects": [f"cap{i}" for i in late_caps]}
            rep.add(finding("QC06", "tail_gap", "WARNING", "threshold", "Cuối video không có hình (màn đen)", t0=cur, t1=D,
                            track=base["id"], evidence=f"hình hết ở {cur:.3f}s, video dài {D:.3f}s (do phụ đề/chữ/giọng dài hơn)",
                            fix=("Kết thúc phụ đề cuối đúng lúc hết hình" if af else "Kéo dài clip cuối hoặc rút phụ đề / chữ"),
                            autofix=af))
    # chồng clip trên cùng track (ngoài track nền đã bị chặn khi sửa)
    for t in p["tracks"]:
        cs = sorted(t["clips"], key=lambda c: float(c["start"]))
        for a, b in zip(cs, cs[1:]):
            ov = P.clip_end(a) - float(b["start"])
            if ov > 0.05 and t["kind"] in ("video", "text") and t is not (vt[0] if vt else None):
                rep.add(finding("QC06", "overlap", "WARNING", "threshold", f"Hai clip chồng thời gian trên cùng track {t['id']}",
                                t0=float(b["start"]), t1=P.clip_end(a), track=t["id"], clip=b["id"],
                                evidence=f"{a['id']} kết thúc {P.clip_end(a):.3f}s sau khi {b['id']} bắt đầu {float(b['start']):.3f}s "
                                f"(chồng {ov:.3f}s)", fix="Dời một clip sang track khác hoặc cắt bớt"))
    # chuyển cảnh
    if vt:
        cs = sorted(vt[0]["clips"], key=lambda c: float(c["start"]))
        for i, c in enumerate(cs):
            tr = c.get("trans_in") or {}
            if not tr.get("kind"):
                continue
            d = float(tr.get("duration", DEFAULT_XFADE))
            dur = P.clip_duration(c)
            prev = cs[i - 1] if i > 0 else None
            if is_xfade(tr.get("kind")):
                lim = min(dur, P.clip_duration(prev)) if prev is not None and abs(P.clip_end(prev) - float(c["start"])) < 0.05 else dur
                if d >= lim - 1e-3 or d > 2.0:
                    new = round(max(0.1, min(2.0, lim * 0.45)), 3)
                    rep.add(finding("QC06", "transition_too_long", "ERROR", "verified",
                                    "Chuyển cảnh dài hơn clip — bộ dựng sẽ BỎ chuyển cảnh này",
                                    t0=float(c["start"]) - min(d, 0.5), t1=float(c["start"]) + min(d, dur), track=vt[0]["id"],
                                    clip=c["id"], evidence=f"{tr['kind']} {d:.2f}s; clip {dur:.2f}s"
                                    + (f", clip trước {P.clip_duration(prev):.2f}s" if prev else ""),
                                    threshold="chuyển cảnh < độ dài cả hai clip (tối đa 2 s)",
                                    fix=f"Rút chuyển cảnh còn {new:.2f}s",
                                    autofix={"op": "shorten_transition", "safe": True, "clip": c["id"], "duration": new,
                                             "affects": [c["id"]]}))
            elif d > dur + 1e-3:
                rep.add(finding("QC06", "transition_too_long", "WARNING", "verified", "Hiệu ứng chuyển cảnh dài hơn clip",
                                t0=float(c["start"]), t1=P.clip_end(c), track=vt[0]["id"], clip=c["id"],
                                evidence=f"{tr['kind']} {d:.2f}s > clip {dur:.2f}s", threshold="≤ độ dài clip",
                                fix=f"Rút còn {round(dur * 0.45, 2)}s",
                                autofix={"op": "shorten_transition", "safe": True, "clip": c["id"],
                                         "duration": round(max(0.1, dur * 0.45), 3), "affects": [c["id"]]}))
    music_end = max([P.clip_end(c) for t in p["tracks"] if t["kind"] == "audio" for c in t["clips"]
                     if _role(t, c) == "music"] or [0.0])
    if music_end > D + 0.5 and D > 0:
        rep.add(finding("QC06", "music_longer", "INFO", "verified", "Nhạc nền dài hơn video — phần thừa bị cắt",
                        t0=D, t1=music_end, evidence=f"nhạc tới {music_end:.2f}s, video {D:.2f}s",
                        fix="Thêm fade out cho nhạc ở cuối nếu cần"))
    rep.ran("Timeline (khoảng trống / chồng / chuyển cảnh / duration / mute)", "QC06")


# ------------------------------------------------------------------ QC03/QC04 audio tĩnh
def check_audio_static(rep, p):
    D = P.timeline_duration(p)
    aud = []
    for t in p["tracks"]:
        if t["kind"] not in ("video", "audio"):
            continue
        for c in t["clips"]:
            if _audible(p, t, c) and "src_in" in c:
                aud.append((t, c))
    # âm thanh trùng: cùng media, cùng thời điểm phát, cùng đoạn nguồn -> phát hai lần
    for i in range(len(aud)):
        for j in range(i + 1, len(aud)):
            (ta, a), (tb, b) = aud[i], aud[j]
            if a["media"] != b["media"]:
                ma, mb = p["media"][a["media"]], p["media"][b["media"]]
                if not same_file(ma.get("path", ""), mb.get("path", "")):
                    continue
            s, e = max(float(a["start"]), float(b["start"])), min(P.clip_end(a), P.clip_end(b))
            if e - s < 0.3:
                continue
            off_a = float(a["src_in"]) - float(a["start"]) * float(a.get("speed", 1))
            off_b = float(b["src_in"]) - float(b["start"]) * float(b.get("speed", 1))
            same = abs(off_a - off_b) < 0.2 and abs(float(a.get("speed", 1)) - float(b.get("speed", 1))) < 1e-3
            rep.add(finding("QC03", "duplicate_audio", "ERROR" if same else "WARNING", "verified",
                            "Âm thanh trùng: cùng một tiếng phát hai lần" if same else "Cùng file âm thanh phát chồng (lệch nhau)",
                            t0=s, t1=e, track=f"{ta['id']}+{tb['id']}", clip=b["id"],
                            evidence=f"{a['id']} ({ta['id']}) và {b['id']} ({tb['id']}) cùng file, chồng {e - s:.2f}s"
                            + (" — cùng đoạn nguồn (tiếng nhân đôi)" if same else f" — lệch {abs(off_a - off_b):.2f}s (tiếng vọng)"),
                            fix="Tắt tiếng một trong hai clip (cần duyệt)",
                            autofix={"op": "mute_clip", "safe": False, "clip": b["id"], "affects": [b["id"]]}))
    voice_end = 0.0
    for t, c in aud:
        if _role(t, c) == "speech" and t["kind"] == "audio":
            voice_end = max(voice_end, P.clip_end(c))
            if P.clip_end(c) > D + 0.05 and D > 0:
                rep.add(finding("QC04", "voice_cut_end", "WARNING", "verified", "Giọng đọc kéo dài quá cuối video — bị cắt",
                                t0=D, t1=P.clip_end(c), track=t["id"], clip=c["id"],
                                evidence=f"giọng tới {P.clip_end(c):.2f}s, video hết {D:.2f}s",
                                fix="Kéo dài cảnh cuối hoặc rút gọn lời"))
    rep.ran("Âm thanh trên timeline (trùng tiếng / giọng bị cắt)", "QC03")


# ------------------------------------------------------------------ QC05 phụ đề tĩnh
def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s or "").strip()


def check_captions_static(rep, p):
    D = P.timeline_duration(p)
    items = sorted(enumerate(p["captions"]["items"]), key=lambda x: float(x[1]["start"]))
    for k, (i, it) in enumerate(items):
        s, e, txt = float(it["start"]), float(it["end"]), _norm(it.get("text", ""))
        d = e - s
        cid = f"cap{i}"
        if not txt:
            rep.add(finding("QC05", "empty_caption", "ERROR", "verified", "Dòng phụ đề rỗng", t0=s, t1=e, track="captions",
                            clip=cid, evidence="text rỗng", fix="Xóa dòng phụ đề rỗng (an toàn — không có chữ)",
                            autofix={"op": "remove_empty_caption", "safe": True, "index": i, "affects": [cid]}))
            continue
        if d <= 0:
            rep.add(finding("QC05", "caption_time", "ERROR", "verified", "Phụ đề có thời gian kết thúc ≤ bắt đầu", t0=s,
                            track="captions", clip=cid, evidence=f"{s:.2f}→{e:.2f}", fix="Sửa lại mốc thời gian"))
            continue
        if e > D + 0.05 and D > 0:
            words = it.get("words") or []
            rep.add(finding("QC05", "caption_beyond_end", "ERROR", "verified", "Phụ đề kéo dài quá cuối video",
                            t0=s, t1=e, track="captions", clip=cid, evidence=f"kết thúc {e:.2f}s > video {D:.2f}s",
                            fix=f"Kết thúc phụ đề ở {D:.2f}s",
                            autofix={"op": "clamp_caption", "safe": not any(float(w.get("s", 0)) >= D for w in words),
                                     "index": i, "end": round(D, 3), "affects": [cid]}))
        chars = len(txt.replace(" ", ""))
        if d < CAP_MIN:
            rep.add(finding("QC05", "caption_short", "WARNING", "threshold", "Phụ đề hiện quá ngắn để đọc",
                            t0=s, t1=e, track="captions", clip=cid, evidence=f"hiện {d:.2f}s: “{txt[:40]}”",
                            measured=round(d, 3), threshold=f"≥ {CAP_MIN}s", fix="Gộp với dòng bên cạnh hoặc kéo dài"))
        elif chars / d > CPS_MAX:
            rep.add(finding("QC05", "caption_fast", "WARNING", "threshold", "Phụ đề nhiều chữ so với thời gian hiện",
                            t0=s, t1=e, track="captions", clip=cid,
                            evidence=f"{chars} ký tự trong {d:.2f}s = {chars / d:.1f} ký tự/giây", measured=round(chars / d, 1),
                            threshold=f"≤ {CPS_MAX} ký tự/giây", fix="Tách dòng hoặc rút gọn"))
        if d > CAP_LONG:
            rep.add(finding("QC05", "caption_long", "INFO", "threshold", "Phụ đề hiện rất lâu", t0=s, t1=e, track="captions",
                            clip=cid, evidence=f"{d:.1f}s", threshold=f"≤ {CAP_LONG}s", fix="Tách thành nhiều dòng"))
        hal = next((h for h in WHISPER_HALLUCINATIONS if h in _fold(txt)), None)
        if hal:
            rep.add(finding("QC05", "asr_hallucination", "WARNING", "threshold",
                            "Phụ đề có thể do Whisper “bịa” (câu quen thuộc khi đoạn không có lời)", t0=s, t1=e,
                            track="captions", clip=cid, evidence=f"“{txt[:60]}” khớp mẫu “{hal}”", confidence=0.8,
                            fix="Xóa / sửa dòng này nếu video không có lời đó (không tự xóa lời)"))
        m = re.search(r"\b(\w+)\s+\1\b", txt, flags=re.IGNORECASE | re.UNICODE)
        if m and not m.group(1).isdigit():
            rep.add(finding("QC05", "repeated_word", "INFO", "threshold", f"Có thể lặp từ: “{m.group(0)}”", t0=s, t1=e,
                            track="captions", clip=cid, evidence=txt[:80], confidence=0.6,
                            fix="Kiểm tra lại (lặp từ đôi khi là chủ ý — không tự sửa lời)"))
        if re.search(r"\s[,.!?;:]", txt):
            rep.add(finding("QC05", "space_punct", "INFO", "threshold", "Khoảng trắng trước dấu câu", t0=s, t1=e,
                            track="captions", clip=cid, evidence=txt[:80], confidence=0.9,
                            fix="Xóa khoảng trắng trước dấu câu (không tự sửa lời)"))
        if k + 1 < len(items):
            n = items[k + 1][1]
            if float(n["start"]) < e - 0.05:
                rep.add(finding("QC05", "caption_overlap", "WARNING", "verified", "Hai dòng phụ đề chồng thời gian",
                                t0=float(n["start"]), t1=e, track="captions", clip=cid,
                                evidence=f"dòng {i} tới {e:.2f}s, dòng sau bắt đầu {float(n['start']):.2f}s",
                                fix="Kết thúc dòng trước tại lúc dòng sau bắt đầu",
                                autofix={"op": "retime_caption", "safe": True, "index": i, "end": round(float(n["start"]), 3),
                                         "affects": [cid]} if float(n["start"]) - s > CAP_MIN else None))
    for t in p["tracks"]:
        if t["kind"] != "text":
            continue
        for c in t["clips"]:
            if c.get("kind") == "text" and 0 < float(c.get("duration", 0)) < 0.5:
                rep.add(finding("QC05", "text_short", "WARNING", "threshold", "Chữ trên hình hiện quá ngắn",
                                t0=c["start"], t1=P.clip_end(c), track=t["id"], clip=c["id"],
                                evidence=f"{float(c['duration']):.2f}s", threshold="≥ 0,5 s", fix="Kéo dài chữ"))
    rep.ran("Phụ đề / chữ (thời gian hiện, chồng, rỗng, lặp từ)", "QC05")


# ------------------------------------------------------------------ QC05 đo lớp chữ thật (libass)
SAFE_916 = {"left": 0.055, "right": 0.11, "top": 0.075, "bottom": 0.17}
SAFE_OTHER = {"left": 0.05, "right": 0.05, "top": 0.05, "bottom": 0.08}


def safe_zone(W: int, H: int) -> dict:
    return SAFE_916 if H > W * 1.2 else SAFE_OTHER


def text_layer_times(p, scope=None) -> list[tuple[float, str, str]]:
    out = []
    for t in p["tracks"]:
        if t["kind"] != "text" or t.get("hidden"):
            continue
        for c in t["clips"]:
            a, b = float(c["start"]), P.clip_end(c)
            out.append(((a + b) / 2, t["id"], c["id"]))
    for i, it in enumerate(p["captions"]["items"]):
        if _norm(it.get("text", "")):
            out.append(((float(it["start"]) + float(it["end"])) / 2, "captions", f"cap{i}"))
    if scope and scope.get("t0") is not None:
        a, b = float(scope["t0"]), float(scope.get("t1") or 1e9)
        out = [x for x in out if a - 1e-3 <= x[0] <= b + 1e-3]
    return out


def check_text_layer(rep, p, scope=None, max_points: int = 60):
    """Vẽ RIÊNG lớp chữ (đúng file ASS mà export dùng — libass) rồi đo khung chữ: chạm mép = bị cắt chữ,
    ra ngoài vùng an toàn theo tỷ lệ khung."""
    import numpy as np
    from ..smartscene.qc import render_text_frames
    pts = text_layer_times(p, scope)
    if not pts:
        rep.ran("Lớp chữ: tràn khung / cắt chữ / vùng an toàn", "QC05", "ok", "video không có chữ")
        return
    if len(pts) > max_points:
        step = len(pts) / max_points
        pts = [pts[int(i * step)] for i in range(max_points)]
    W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
    safe = safe_zone(W, H)
    frames, (w, h) = render_text_frames(p, [x[0] for x in pts], scale=0.5)
    x0, x1 = int(w * safe["left"]), int(w * (1 - safe["right"]))
    y0, y1 = int(h * safe["top"]), int(h * (1 - safe["bottom"]))
    failed = 0
    caps = p["captions"]["items"]
    for (t, trk, cid), (_t, mk) in zip(pts, frames):
        if mk is None:
            failed += 1
            continue
        ys, xs = np.nonzero(mk)
        if len(xs) == 0:
            continue
        bx0, bx1, by0, by1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        box = [round(bx0 / w, 3), round(by0 / h, 3), round(bx1 / w, 3), round(by1 / h, 3)]
        af = None
        if trk == "captions":
            idx = int(cid[3:])
            it = caps[idx] if idx < len(caps) else {}
            words = it.get("words") or []
            if len(words) >= 2:
                af = {"op": "split_caption", "safe": True, "index": idx, "affects": [cid]}
        if bx0 <= 1 or bx1 >= w - 2 or by0 <= 1 or by1 >= h - 2:
            rep.add(finding("QC05", "text_clipped", "ERROR", "verified", "Chữ chạm mép khung — bị cắt chữ",
                            t0=t, track=trk, clip=cid, evidence=f"khung chữ (tỉ lệ khung) x {box[0]:.2f}–{box[2]:.2f}, "
                            f"y {box[1]:.2f}–{box[3]:.2f}", measured={"bbox": box},
                            fix=("Tách dòng phụ đề theo mốc từ (giữ nguyên lời)" if af else "Giảm cỡ chữ / dời vào trong"),
                            autofix=af if af else ({"op": "shrink_text", "safe": False, "clip": cid, "factor": 0.85,
                                                    "affects": [cid]} if trk != "captions" else None)))
        elif bx0 < x0 or bx1 > x1 or by0 < y0 or by1 > y1:
            side = [n for n, bad in (("trái", bx0 < x0), ("phải", bx1 > x1), ("trên", by0 < y0), ("dưới", by1 > y1)) if bad]
            rep.add(finding("QC05", "text_unsafe", "WARNING", "threshold", f"Chữ ra ngoài vùng an toàn ({', '.join(side)})",
                            t0=t, track=trk, clip=cid,
                            evidence=f"khung chữ x {box[0]:.2f}–{box[2]:.2f}, y {box[1]:.2f}–{box[3]:.2f}",
                            measured={"bbox": box},
                            threshold=f"vùng an toàn {W}x{H}: lề trái {safe['left']:.0%}, phải {safe['right']:.0%}, "
                            f"trên {safe['top']:.0%}, dưới {safe['bottom']:.0%}",
                            fix=("Tách dòng phụ đề (giữ nguyên lời)" if af and (bx0 < x0 or bx1 > x1) else
                                 "Dời chữ vào vùng an toàn"),
                            autofix=af if af and (bx0 < x0 or bx1 > x1) else None))
    if failed:
        rep.ran("Lớp chữ: tràn khung / cắt chữ / vùng an toàn", "QC05", "error",
                f"{failed}/{len(pts)} thời điểm không vẽ được lớp chữ (libass)")
    else:
        rep.ran("Lớp chữ: tràn khung / cắt chữ / vùng an toàn", "QC05", "ok", f"đo {len(pts)} thời điểm")


# ------------------------------------------------------------------ QC07 thương hiệu
def _fold(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").replace("đ", "d")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def check_brand(rep, p):
    br = (p.get("meta") or {}).get("brand") or {}
    if not br or not any(br.get(k) for k in ("logo", "slogan", "cta", "require")):
        rep.ran("Thương hiệu (logo / slogan / CTA)", "QC07", "skipped", "dự án chưa cấu hình thương hiệu — không bắt buộc")
        return
    D = P.timeline_duration(p)
    req = set(br.get("require") or [k for k in ("logo", "slogan", "cta") if br.get(k)])
    texts = [(float(c["start"]), P.clip_end(c), c.get("text") or (c.get("mg") or {}).get("text") or "")
             for t in p["tracks"] if t["kind"] == "text" and not t.get("hidden") for c in t["clips"]]
    texts += [(float(i["start"]), float(i["end"]), i.get("text", "")) for i in p["captions"]["items"]]
    if "logo" in req:
        lg = br.get("logo")
        clips = []
        for t in p["tracks"]:
            if t["kind"] != "video" or t.get("hidden"):
                continue
            for c in t["clips"]:
                m = p["media"].get(c.get("media")) or {}
                if (isinstance(lg, str) and lg and same_file(m.get("path", ""), lg)) or (
                        not isinstance(lg, str) and (c.get("name") == "Logo" or c.get("role") == "logo")):
                    clips.append((t, c))
        if not clips:
            rep.add(finding("QC07", "logo_missing", "ERROR", "verified", "Thiếu logo theo cấu hình thương hiệu",
                            evidence=f"không có clip logo ({lg if isinstance(lg, str) else 'Logo'}) trên track hình",
                            fix="Thêm logo (Quick Edit → Hoàn thiện → Logo) — không tự thêm"))
        else:
            vis = sum(min(P.clip_end(c), D) - max(float(c["start"]), 0) for _, c in clips)
            frac = vis / D if D else 0
            need = float(br.get("logo_min_fraction", 0.8))
            if frac < need:
                rep.add(finding("QC07", "logo_short", "WARNING", "threshold", "Logo hiện chưa đủ thời lượng",
                                track=clips[0][0]["id"], clip=clips[0][1]["id"], evidence=f"logo hiện {frac:.0%} thời lượng",
                                measured=round(frac, 3), threshold=f"≥ {need:.0%}", fix="Kéo dài clip logo"))
            W, H = int(p["settings"]["width"]), int(p["settings"]["height"])
            safe = safe_zone(W, H)
            for t, c in clips:
                pip = c.get("pip") or {}
                if pip:
                    x, y = float(pip.get("x", 0.5)), float(pip.get("y", 0.5))
                    if not (safe["left"] <= x <= 1 - safe["right"] and safe["top"] <= y <= 1 - safe["bottom"]):
                        rep.add(finding("QC07", "logo_unsafe", "WARNING", "threshold", "Tâm logo nằm ngoài vùng an toàn",
                                        track=t["id"], clip=c["id"], evidence=f"tâm logo ({x:.2f}, {y:.2f})",
                                        threshold=str(safe), fix="Dời logo vào trong"))
    for key, label in (("slogan", "Slogan"), ("cta", "CTA (kêu gọi hành động)")):
        if key not in req or not br.get(key):
            continue
        want = _fold(br[key])
        hits = [(a, b) for a, b, s in texts if want and want in _fold(s)]
        if not hits:
            rep.add(finding("QC07", f"{key}_missing", "ERROR", "verified", f"Thiếu {label} theo cấu hình",
                            evidence=f"không thấy “{br[key][:60]}” trong chữ / phụ đề",
                            fix=f"Thêm {label} (không tự thêm — nội dung thương hiệu do bạn quyết định)"))
        elif key == "cta" and br.get("cta_last_s"):
            last = float(br["cta_last_s"])
            if not any(b >= D - last for a, b in hits):
                rep.add(finding("QC07", "cta_position", "WARNING", "threshold", f"CTA không xuất hiện trong {last:.0f}s cuối",
                                t0=hits[-1][0], evidence=f"CTA cuối cùng kết thúc {hits[-1][1]:.1f}s / video {D:.1f}s",
                                threshold=f"trong {last:.0f}s cuối", fix="Dời CTA về cuối video"))
    if "captions" in req and not p["captions"]["items"]:
        rep.add(finding("QC07", "captions_required", "ERROR", "verified", "Mẫu yêu cầu phụ đề nhưng video chưa có",
                        fix="Tạo phụ đề (Whisper / theo lời thoại)"))
    if "music" in req and not any(_role(t, c) == "music" for t in p["tracks"] if t["kind"] == "audio" for c in t["clips"]):
        rep.add(finding("QC07", "music_required", "ERROR", "verified", "Mẫu yêu cầu nhạc nền nhưng chưa có",
                        fix="Chọn nhạc nền"))
    rep.ran("Thương hiệu (logo / slogan / CTA)", "QC07")


def run_all(rep, p, sess_dir=None, scope=None, text_layer: bool = True, relink_dirs=None):
    import time
    for name, fn, qc in (("media", lambda: check_media(rep, p, sess_dir, relink_dirs), "QC08"),
                         ("timeline", lambda: check_timeline(rep, p), "QC06"),
                         ("audio_static", lambda: check_audio_static(rep, p), "QC03"),
                         ("captions", lambda: check_captions_static(rep, p), "QC05"),
                         ("brand", lambda: check_brand(rep, p), "QC07")):
        t0 = time.time()
        try:
            fn()
        except Exception as e:           # phép kiểm hỏng -> ghi LỖI QC (báo cáo không thể "đạt")
            rep.ran(f"{name}", qc, "error", f"{type(e).__name__}: {e}", time.time() - t0)
    if text_layer:
        t0 = time.time()
        try:
            check_text_layer(rep, p, scope)
        except Exception as e:
            rep.ran("Lớp chữ: tràn khung / cắt chữ / vùng an toàn", "QC05", "error", f"{type(e).__name__}: {e}",
                    time.time() - t0)
