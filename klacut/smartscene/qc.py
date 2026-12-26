"""Auto QC: đo thật file MP4 đã xuất (ffprobe / FFmpeg / numpy, Whisper có sẵn nếu bật) so với timeline + kế hoạch cảnh.

Mỗi mục: PASS (đã đo, đạt) / FAIL (đã đo, không đạt) / NEEDS_REVIEW (đo được nhưng cần người xem, hoặc KHÔNG đo được).
Không có phép đo thì không bao giờ PASS.
"""
from __future__ import annotations

import html as _html
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .. import project as P
from ..util import find_binary
from . import plan as PL

PASS, FAIL, REVIEW = "PASS", "FAIL", "NEEDS_REVIEW"
LUFS_TOL = 0.5            # theo quy trình tham chiếu: lệch tối đa 0,5 LU
TP_MAX = -1.5             # dBTP
CER_PASS, CER_FAIL = 0.01, 0.15
SAFE_916 = {"left": 0.055, "right": 0.11, "top": 0.075, "bottom": 0.17}   # chừa nút / chữ của TikTok, Reels
SAFE_OTHER = {"left": 0.05, "right": 0.05, "top": 0.05, "bottom": 0.08}
try:
    from ..util import CREATE_NO_WINDOW
except Exception:                          # pragma: no cover
    CREATE_NO_WINDOW = 0


def _run(cmd: list[str], timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)


def _ff(*a) -> list[str]:
    return [find_binary("ffmpeg"), "-hide_banner", "-nostdin", *a]


def _scene_at(plan: dict, t: float) -> str | None:
    for sc in plan["scenes"]:
        if sc["start"] - 1e-3 <= t < sc["end"] - 1e-3:
            return sc["id"]
    return plan["scenes"][-1]["id"] if plan["scenes"] and t >= plan["scenes"][-1]["start"] else None


class Report:
    def __init__(self, plan):
        self.plan, self.items = plan, []

    def add(self, status, check, detail, scene=None, t=None, measured=None):
        self.items.append({"status": status, "check": check, "detail": detail, "scene": scene,
                           "time": None if t is None else round(float(t), 3), "measured": measured})


# ------------------------------------------------------------------ đo
def probe(video: Path) -> dict:
    r = _run([find_binary("ffprobe"), "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json",
              str(video)])
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace")[-500:])
    return json.loads(r.stdout)


def decode_errors(video: Path) -> list[str]:
    r = _run(_ff("-v", "error", "-i", str(video), "-f", "null", "-"))
    return [x for x in r.stderr.decode("utf-8", "replace").splitlines() if x.strip()]


def loudness(video: Path) -> dict:
    r = _run(_ff("-nostats", "-i", str(video), "-vn", "-filter_complex", "ebur128=peak=true", "-f", "null", "-"))
    txt = r.stderr.decode("utf-8", "replace")
    summ = txt[txt.rfind("Summary:"):] if "Summary:" in txt else ""
    mi = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summ)
    mt = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summ, re.S)
    f = lambda m: None if not m or m.group(1) == "-inf" else float(m.group(1))
    return {"I": f(mi), "TP": f(mt)}


def black_freeze(video: Path) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    r = _run(_ff("-i", str(video), "-an", "-vf", "blackdetect=d=0.1:pix_th=0.10,freezedetect=n=0.003:d=1.0",
                 "-f", "null", "-"))
    txt = r.stderr.decode("utf-8", "replace")
    black = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", txt)]
    fs = [float(x) for x in re.findall(r"freeze_start:\s*([\d.]+)", txt)]
    fe = [float(x) for x in re.findall(r"freeze_end:\s*([\d.]+)", txt)]
    return black, list(zip(fs, fe + [None] * (len(fs) - len(fe))))


def pcm(path: str | Path, sr: int = 16000):
    import numpy as np
    r = _run(_ff("-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"))
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def envelope(x, sr=16000, hop=0.01):
    import numpy as np
    h = int(sr * hop)
    n = len(x) // h
    if n == 0:
        return np.zeros(0)
    return np.sqrt((x[: n * h].reshape(n, h) ** 2).mean(1) + 1e-12)


def lag_and_corr(ref, out, a: int, b: int, maxlag: int = 30):
    """ref/out: đường bao 10 ms. Trả (độ lệch (khung 10ms, + = bản xuất trễ), hệ số tương quan) trong [a,b)."""
    import numpy as np
    best, bl = -2.0, 0
    r = ref[a:b]
    if len(r) < 20 or r.std() < 1e-6:
        return None, None
    r = (r - r.mean()) / r.std()
    for L in range(-maxlag, maxlag + 1):
        lo, hi = a + L, b + L
        if lo < 0 or hi > len(out):
            continue
        o = out[lo:hi]
        if len(o) != len(r) or o.std() < 1e-9:
            continue
        c = float(((o - o.mean()) / o.std() * r).mean())
        if c > best:
            best, bl = c, L
    return bl, best


def render_text_frames(proj: dict, times: list[float], scale: float = 0.5):
    """Vẽ RIÊNG lớp chữ (chữ / đồ họa / phụ đề, đúng file ASS mà export dùng) lên nền xanh lá tại các thời điểm cần
    đo -> mặt nạ điểm ảnh có chữ. Trả [(t, mask)]."""
    import numpy as np
    from ..subtitles import build_ass
    W, H = int(proj["settings"]["width"]), int(proj["settings"]["height"])
    w, h = int(W * scale) // 2 * 2, int(H * scale) // 2 * 2
    out = []
    with tempfile.TemporaryDirectory(prefix="klacut_qc_") as tmp:
        txt = build_ass(proj)
        (Path(tmp) / "t.ass").write_text(txt, encoding="utf-8")
        (Path(tmp) / "fonts").mkdir(exist_ok=True)
        from ..fonts import stage
        stage(Path(tmp), txt)
        # 07/12: vẽ ĐÚNG các khung cần đo (đặt mốc thời gian khung bằng setpts) thay vì dựng lại cả video từ 0 tới t
        # cho từng mốc (video 90 s, 60 mốc = ~67.000 khung -> vài phút). 1 lệnh ffmpeg cho mọi mốc (chia lô <= 40).
        size = w * h * 3

        def mask(buf):
            a = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3).astype(np.int16)
            return np.abs(a[..., 0]) + np.abs(a[..., 1] - 255) + np.abs(a[..., 2]) > 60

        def batch(ts):
            n = len(ts)
            expr = "0"
            for i in range(n - 1, -1, -1):
                expr = f"if(eq(N\\,{i})\\,{ts[i]:.3f}\\,{expr})"
            r = None
            # mỗi khung giữ đúng mốc (không nhân bản khung): FFmpeg ≥ 5.1 dùng -fps_mode, bản cũ dùng -vsync
            for sync in (("-fps_mode", "passthrough"), ("-vsync", "passthrough")):
                r = subprocess.run(_ff("-v", "error", "-f", "lavfi", "-i",
                                       f"color=c=0x00FF00:s={W}x{H}:r=1000:d={n / 1000:.3f}",
                                       "-vf", f"setpts=({expr})/TB,ass=t.ass:fontsdir=fonts,scale={w}:{h}:flags=area",
                                       "-frames:v", str(n), *sync, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
                                   capture_output=True, cwd=tmp, timeout=300, creationflags=CREATE_NO_WINDOW)
                if r.returncode == 0:
                    break
            if r is None or r.returncode or len(r.stdout) < n * size:
                return None
            return [mask(r.stdout[i * size:(i + 1) * size]) for i in range(n)]

        def single(t):
            r = subprocess.run(_ff("-v", "error", "-f", "lavfi", "-i", f"color=c=0x00FF00:s={W}x{H}:r=25:d=0.08",
                                   "-vf", f"setpts=PTS+{t:.3f}/TB,ass=t.ass:fontsdir=fonts,scale={w}:{h}:flags=area",
                                   "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
                               capture_output=True, cwd=tmp, timeout=120, creationflags=CREATE_NO_WINDOW)
            return None if r.returncode or len(r.stdout) < size else mask(r.stdout[:size])

        order = sorted(range(len(times)), key=lambda i: times[i])      # mốc tăng dần (pts phải tăng)
        masks = {}
        for k in range(0, len(order), 40):
            idx = order[k:k + 40]
            got = batch([float(times[i]) for i in idx])
            for j, i in enumerate(idx):
                masks[i] = got[j] if got is not None else single(float(times[i]))
        out = [(t, masks.get(i)) for i, t in enumerate(times)]
    return out, (w, h)


# ------------------------------------------------------------------ phép kiểm
def _expected_dims(proj, draft):
    W, H = int(proj["settings"]["width"]), int(proj["settings"]["height"])
    fps = int(proj["settings"]["fps"])
    if draft:
        return (int(round(W / 2)) // 2 * 2, int(round(H / 2)) // 2 * 2), min(fps, 24)
    return (W, H), fps


def check_format(rep: Report, proj, info, draft):
    vs = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    au = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    (ew, eh), efps = _expected_dims(proj, draft)
    D = P.timeline_duration(proj)
    if vs is None:
        rep.add(FAIL, "Luồng hình", "File không có luồng hình")
        return None, None
    w, h = int(vs["width"]), int(vs["height"])
    rep.add(PASS if (w, h) == (ew, eh) else FAIL, "Độ phân giải", f"{w}×{h} (cần {ew}×{eh}{' — bản nháp' if draft else ''})",
            measured={"w": w, "h": h})
    n = int(vs.get("nb_read_frames") or 0)
    exp = round(D * efps)
    rep.add(PASS if abs(n - exp) <= 1 else FAIL, "Số khung hình",
            f"{n} khung, cần {exp} (= {D:.3f}s × {efps} fps, cho phép ±1)", measured={"frames": n, "expected": exp})
    if au is None:
        rep.add(FAIL, "Luồng tiếng", "File không có luồng tiếng")
    else:
        vd, ad = float(vs.get("duration") or 0), float(au.get("duration") or 0)
        vst, ast = float(vs.get("start_time") or 0), float(au.get("start_time") or 0)
        off = abs(vst - ast)
        ok = off <= 1 / efps and abs(vd - ad) <= 2 / efps
        rep.add(PASS if ok else FAIL, "Độ dài tiếng / hình",
                f"hình {vd:.3f}s, tiếng {ad:.3f}s, lệch điểm bắt đầu {off * 1000:.0f} ms (cho phép ≤ 1 khung)",
                measured={"video_s": vd, "audio_s": ad, "start_offset_ms": round(off * 1000)})
    return vs, efps


def check_decode(rep: Report, video):
    errs = decode_errors(video)
    rep.add(PASS if not errs else FAIL, "Giải mã toàn file",
            "Giải mã hết file, không lỗi" if not errs else f"{len(errs)} lỗi: " + " | ".join(errs[:3]),
            measured={"errors": len(errs)})


def check_loudness(rep: Report, proj, video):
    target = proj["settings"].get("loudness")
    m = loudness(video)
    if m["I"] is None:
        rep.add(FAIL, "Độ lớn âm (LUFS)", "Không đo được độ lớn (file im lặng?)", measured=m)
    elif target is None:
        rep.add(REVIEW, "Độ lớn âm (LUFS)", f"Đo {m['I']:.1f} LUFS — dự án chưa cài mức chuẩn để so", measured=m)
    else:
        d = m["I"] - float(target)
        rep.add(PASS if abs(d) <= LUFS_TOL else FAIL, "Độ lớn âm (LUFS)",
                f"{m['I']:.1f} LUFS, chuẩn {float(target):.1f} ± {LUFS_TOL}", measured=m)
    if m["TP"] is None:
        rep.add(REVIEW, "Đỉnh âm (true peak)", "Không đọc được true peak", measured=m)
    else:
        rep.add(PASS if m["TP"] <= TP_MAX else FAIL, "Đỉnh âm (true peak)", f"{m['TP']:.1f} dBTP (tối đa {TP_MAX})",
                measured=m)


def check_black_freeze(rep: Report, plan, proj, video):
    black, freeze = black_freeze(video)
    intended = {sc["id"] for sc in plan["scenes"] if sc.get("intended_black")}
    bad = [(a, b) for a, b in black if _scene_at(plan, a) not in intended]
    for a, b in bad:
        rep.add(FAIL, "Cảnh đen", f"Khung đen {a:.2f}–{b:.2f}s ({b - a:.2f}s)", _scene_at(plan, a), a)
    if not bad:
        rep.add(PASS, "Cảnh đen", f"Không có khung đen ≥ 0,1s ngoài chủ đích (quét {P.timeline_duration(proj):.1f}s)")
    kinds = {sc["id"]: (sc.get("media") or {}).get("kind") for sc in plan["scenes"]}
    vfr = [(a, b) for a, b in freeze if kinds.get(_scene_at(plan, a)) == "video"]
    for a, b in vfr:
        rep.add(REVIEW, "Hình đứng", f"Video đứng hình từ {a:.2f}s" + (f" đến {b:.2f}s" if b else ""), _scene_at(plan, a), a)
    if not vfr:
        rep.add(PASS, "Hình đứng", f"Không có đoạn video đứng hình ≥ 1s (bỏ qua {len(freeze) - len(vfr)} đoạn ảnh tĩnh)")


def check_timeline(rep: Report, plan, proj, efps):
    """Đủ cảnh / đủ giọng / trùng đoạn: so timeline thật với kế hoạch."""
    fr = 1.0 / efps
    base = next(t for t in proj["tracks"] if t["kind"] == "video")
    D = P.timeline_duration(proj)
    for sc in plan["scenes"]:
        cl = sorted((c for c in base["clips"] if (c.get("ss") or {}).get("scene") == sc["id"]), key=lambda c: c["start"])
        if not cl:
            rep.add(FAIL, "Đủ cảnh", "Cảnh không có trên timeline", sc["id"], sc["start"])
            continue
        a, b = float(cl[0]["start"]), P.clip_end(cl[-1])
        if abs(a - sc["start"]) > fr or abs(b - sc["end"]) > fr:
            rep.add(REVIEW, "Đủ cảnh", f"Cảnh trên timeline {a:.2f}–{b:.2f}s khác kế hoạch {sc['start']:.2f}–{sc['end']:.2f}s "
                                      "(đã sửa tay?)", sc["id"], a)
        for c in cl:
            if not Path(proj["media"][c["media"]]["path"]).is_file():
                rep.add(FAIL, "Media", f"Thiếu file media {proj['media'][c['media']]['name']}", sc["id"], c["start"])
    cs = sorted(base["clips"], key=lambda c: c["start"])
    t, gaps = 0.0, []
    for c in cs:
        if float(c["start"]) - t > fr:
            gaps.append((t, float(c["start"])))
        t = max(t, P.clip_end(c))
    if D - t > fr:
        gaps.append((t, D))
    for a, b in gaps:
        rep.add(FAIL, "Khoảng trống hình", f"Track {base['id']} trống {a:.2f}–{b:.2f}s (ra màn đen)", _scene_at(plan, a), a)
    if not gaps:
        rep.add(PASS, "Đủ cảnh", f"{len(plan['scenes'])} cảnh phủ kín 0–{D:.2f}s, không khoảng trống")
    # trùng đoạn hình giữa các cảnh khác nhau
    seen: dict = {}
    dup = []
    for c in cs:
        sid = (c.get("ss") or {}).get("scene")
        m = proj["media"][c["media"]]
        key = m["path"]
        rng = (float(c["src_in"]), float(c["src_out"])) if m["kind"] == "video" else (0, 0)
        for osid, orng in seen.get(key, []):
            if osid != sid and (m["kind"] == "image" or (rng[0] < orng[1] - 0.05 and orng[0] < rng[1] - 0.05)):
                dup.append((sid, osid, m["name"], c["start"]))
        seen.setdefault(key, []).append((sid, rng))
    for sid, osid, name, t0 in dup:
        rep.add(REVIEW, "Trùng đoạn hình", f"{name} dùng lại ở cảnh {osid} (cùng đoạn / cùng ảnh)", sid, t0)
    if not dup:
        rep.add(PASS, "Trùng đoạn hình", "Không cảnh nào dùng lại cùng đoạn video / cùng ảnh")
    # giọng
    voice = sorted((c for t in proj["tracks"] if t["kind"] == "audio" for c in t["clips"]
                    if (c.get("ss") or {}).get("part") == "voice" and not c.get("mute")), key=lambda c: c["start"])
    if not voice:
        rep.add(FAIL, "Đủ giọng", "Không có clip giọng đọc trên timeline")
    else:
        ov = [(a["id"], b["id"]) for a, b in zip(voice, voice[1:]) if P.clip_end(a) > float(b["start"]) + 0.02]
        for a, b in ov:
            rep.add(FAIL, "Trùng giọng", f"Clip giọng {a} chồng lên {b}")
        if plan["voice"]["mode"] == "file":
            c = voice[0]
            full = abs(float(c["src_in"])) < 1e-3 and abs(float(c["src_out"]) - plan["voice"]["duration"]) < 0.05
            rep.add(PASS if full and len(voice) == 1 and abs(float(c["start"])) < 1e-3 else FAIL, "Đủ giọng",
                    "Giọng đọc đủ từ 0 đến hết, giữ nguyên tốc độ" if full else
                    f"Giọng bị cắt / dời: {c['src_in']}–{c['src_out']}s tại {c['start']}s")
        else:
            have = {(c.get("ss") or {}).get("for") for c in voice}
            miss = [sc["id"] for sc in plan["scenes"] if sc["id"] not in have]
            rep.add(PASS if not miss else FAIL, "Đủ giọng",
                    f"Đủ {len(plan['scenes'])} câu giọng" if not miss else "Thiếu giọng cảnh " + ", ".join(miss))
    return voice


def _timeline_texts(proj) -> list[tuple[float, float, str]]:
    out = []
    for t in proj["tracks"]:
        if t["kind"] != "text":
            continue
        for c in t["clips"]:
            txt = c.get("text") or ""
            if c.get("kind") == "mg":
                txt = " ".join(str(c["mg"].get(k) or "") for k in ("text", "text2"))
            out.append((float(c["start"]), P.clip_end(c), txt))
    return out


def check_content(rep: Report, plan, proj):
    ap = plan["approved"]
    texts = _timeline_texts(proj)
    allowed_prices = {p["amount"] for p in ap["prices"]}
    known = {PL.code_key(p["code"]) for p in ap["products"]}
    bad = []
    for a, _b, txt in texts + [(it["start"], it["end"], it["text"]) for it in proj["captions"]["items"]]:
        toks = txt.replace("\n", " ").split()
        for _i, amt in PL.find_prices(toks):
            if amt not in allowed_prices:
                bad.append((a, f"giá {PL.fmt_vnd(amt)}"))
        for w in toks:
            t = re.sub(r"[^A-Za-z0-9]", "", w).upper()
            if PL.CODE_LIKE.match(t) and PL.code_key(t) not in known:
                bad.append((a, f"mã {t}"))
        for p in re.findall(r"\d{1,3}(?:\.\d{3})+đ", txt):
            if int(p[:-1].replace(".", "")) not in allowed_prices:
                bad.append((a, f"giá {p}"))
    for a, what in bad:
        rep.add(FAIL, "Đúng dữ liệu đã duyệt", f"Chữ trên hình / phụ đề có {what} không có trong dữ liệu đã duyệt",
                _scene_at(plan, a), a)
    if not bad:
        rep.add(PASS, "Đúng dữ liệu đã duyệt", "Mọi mã / giá trên hình và phụ đề đều có trong dữ liệu đã duyệt")
    for sc in plan["scenes"]:
        on = [txt for a, b, txt in texts if a < sc["end"] - 1e-3 and b > sc["start"] + 1e-3]
        for o in sc["overlays"]:
            if o["type"] in ("code", "price") and o["type"] not in (sc.get("overlays_off") or []):
                shown = any(o["text"] in x for x in on)
                rep.add(PASS if shown else REVIEW, "Đủ mã / giá trên hình",
                        f"{'Hiện' if shown else 'Không thấy'} {o['text']} trong cảnh có lời nhắc tới", sc["id"], sc["start"])
    spoken = {o["text"] for sc in plan["scenes"] for o in sc["overlays"] if o["type"] == "code"}
    for p in ap["products"]:
        if p["code"] not in spoken:
            rep.add(REVIEW, "Đủ sản phẩm", f"Mã {p['code']} trong dữ liệu duyệt không được nhắc trong video")
    sp_prices = {o["amount"] for sc in plan["scenes"] for o in sc["overlays"] if o["type"] == "price"}
    for p in ap["prices"]:
        if p["amount"] not in sp_prices:
            rep.add(REVIEW, "Đủ giá", f"Giá {p['label']} {PL.fmt_vnd(p['amount'])} không xuất hiện trong video")


def check_safe_area(rep: Report, plan, proj):
    W, H = int(proj["settings"]["width"]), int(proj["settings"]["height"])
    safe = SAFE_916 if H > W else SAFE_OTHER
    clips = [(float(c["start"]), P.clip_end(c), c) for t in proj["tracks"] if t["kind"] == "text" for c in t["clips"]]
    times = set()
    for a, b, _c in clips:
        for t in (a + min(0.7, (b - a) / 2), (a + b) / 2, b - min(0.3, (b - a) / 4)):
            times.add(round(t, 2))
    for it in proj["captions"]["items"]:
        times.add(round((float(it["start"]) + float(it["end"])) / 2, 2))
    if not times:
        rep.add(PASS, "Vùng an toàn chữ", "Video không có chữ")
        return
    frames, (w, h) = render_text_frames(proj, sorted(times))
    x0, x1 = int(w * safe["left"]), int(w * (1 - safe["right"]))
    y0, y1 = int(h * safe["top"]), int(h * (1 - safe["bottom"]))
    bad, failed = 0, 0
    import numpy as np
    for t, mk in frames:
        if mk is None:
            failed += 1
            continue
        ys, xs = np.nonzero(mk)
        if len(xs) == 0:
            continue
        bx0, bx1, by0, by1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        active = [c.get("text") or (c.get("mg") or {}).get("text") for a, b, c in clips if a <= t < b]
        what = ", ".join(str(x)[:24] for x in active) or "phụ đề"
        if bx0 <= 1 or by0 <= 1 or bx1 >= w - 2 or by1 >= h - 2:
            rep.add(FAIL, "Chữ bị cắt", f"Chữ chạm mép khung ({what})", _scene_at(plan, t), t,
                    {"bbox": [bx0 / w, by0 / h, bx1 / w, by1 / h]})
            bad += 1
        elif bx0 < x0 or bx1 > x1 or by0 < y0 or by1 > y1:
            rep.add(FAIL, "Vùng an toàn chữ", f"Chữ ra ngoài vùng an toàn ({what}): khung chữ "
                    f"x {bx0 / w:.2f}–{bx1 / w:.2f}, y {by0 / h:.2f}–{by1 / h:.2f}", _scene_at(plan, t), t,
                    {"bbox": [bx0 / w, by0 / h, bx1 / w, by1 / h]})
            bad += 1
    if failed:
        rep.add(REVIEW, "Vùng an toàn chữ", f"{failed} thời điểm không vẽ được lớp chữ để đo")
    if not bad and not failed:
        rep.add(PASS, "Vùng an toàn chữ", f"Đo {len(frames)} thời điểm: mọi chữ trong vùng an toàn "
                f"(lề trái {safe['left']:.0%}, phải {safe['right']:.0%}, trên {safe['top']:.0%}, dưới {safe['bottom']:.0%})")


def check_sync(rep: Report, plan, proj, video, voice_clips, efps):
    """Đồng bộ tiếng–hình theo NỘI DUNG: đường bao giọng gốc (đặt đúng vị trí trên timeline) so với tiếng của bản
    xuất, từng cảnh. Lệch > 1 khung = FAIL; giọng không thấy trong bản xuất = FAIL (thiếu giọng)."""
    import numpy as np
    sr = 16000
    out = envelope(pcm(video, sr), sr)
    ref = np.zeros(len(out) + 400)
    for c in voice_clips:
        x = envelope(pcm(proj["media"][c["media"]]["path"], sr), sr)
        a = int(round(float(c["src_in"]) * 100))
        b = int(round(float(c["src_out"]) * 100))
        o = int(round(float(c["start"]) * 100))
        seg = x[a:b]
        n = max(0, min(len(seg), len(ref) - o))
        ref[o:o + n] += seg[:n]
    ref = ref[: len(out)]
    tol = 1.0 / efps
    worst, bad = 0.0, 0
    for sc in plan["scenes"]:
        a, b = int(sc["start"] * 100), min(int(sc["end"] * 100), len(ref) - 1)
        if b - a < 30 or ref[a:b].max() < 1e-3:
            continue
        lag, corr = lag_and_corr(ref, out, a, b)
        if lag is None:
            continue
        ms = lag * 10.0
        if corr < 0.35:
            rep.add(FAIL, "Đủ giọng (nghe bản xuất)", f"Không tìm thấy giọng của cảnh trong bản xuất (tương quan {corr:.2f})",
                    sc["id"], sc["start"], {"corr": round(corr, 3)})
            bad += 1
            continue
        worst = max(worst, abs(ms))
        if abs(ms) / 1000 > tol + 1e-6:
            rep.add(FAIL, "Đồng bộ tiếng–hình", f"Giọng lệch {ms:+.0f} ms so với cảnh (cho phép ≤ {tol * 1000:.0f} ms)",
                    sc["id"], sc["start"], {"lag_ms": ms, "corr": round(corr, 3)})
            bad += 1
    if not bad:
        rep.add(PASS, "Đồng bộ tiếng–hình", f"Đo từng cảnh: lệch lớn nhất {worst:.0f} ms (≤ 1 khung = {tol * 1000:.0f} ms)",
                measured={"max_lag_ms": worst})


def _cer(ref: str, hyp: str) -> float:
    a, b = ref, hyp
    if not a:
        return 0.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)


def _norm_text(s: str) -> str:
    s = PL.fold(s)
    s = re.sub(r"(\d)[.,](\d{3})", r"\1\2", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def check_asr(rep: Report, plan, video):
    try:
        from ..transcribe import transcribe_range
        from ..media import probe as mprobe
        d = float(mprobe(video)["duration"])
        words = transcribe_range(str(video), 0.0, d, language="vi")
    except Exception as e:
        rep.add(REVIEW, "Nghe lại lời", f"Không chạy được Whisper có sẵn: {str(e)[:160]}")
        return
    import difflib
    merged = []                            # Whisper hay tách "160 .000" thành 2 chữ -> gộp lại
    for w in words:
        if merged and re.match(r"^[.,]\d{3}", w["w"].strip()):
            merged[-1] = dict(merged[-1], w=merged[-1]["w"].rstrip() + w["w"].strip(), e=w["e"])
        else:
            merged.append(dict(w))
    words = merged
    rw = [(t, _norm_text(t)) for sc in plan["scenes"] for t in re.sub(r"(\d)[.,](\d{3})", r"\1\2", sc["text"]).split()]
    hw = [(w, _norm_text(re.sub(r"(\d)[.,]\s?(\d{3})", r"\1\2", w["w"]))) for w in words]
    rw = [x for x in rw if x[1]]
    hw = [x for x in hw if x[1]]
    sm = difflib.SequenceMatcher(a=[x[1] for x in rw], b=[x[1] for x in hw], autojunk=False)
    ops = sm.get_opcodes()
    # chữ máy "nghe" thêm SAU lời cuối (Whisper hay bịa câu kiểu "hãy subscribe…" ở đoạn nhạc cuối) -> báo riêng
    if ops and ops[-1][0] == "insert" and ops[-1][1] == len(rw):
        tail = hw[ops[-1][3]:]
        hw = hw[:ops[-1][3]]
        ops = ops[:-1]
        rep.add(REVIEW, "Nghe lại lời (sau lời cuối)",
                f"Máy nghe ra chữ sau khi lời đọc đã hết ({float(tail[0][0]['s']):.1f}s): "
                f"'{' '.join(x[0]['w'].strip() for x in tail)[:120]}' — thường là Whisper nghe nhầm nhạc nền; nghe lại đoạn cuối",
                t=float(tail[0][0]["s"]))
    ref = "".join(x[1] for x in rw)
    hyp = "".join(x[1] for x in hw)
    cer = _cer(ref, hyp)
    diffs = []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            continue
        t = hw[j1][0]["s"] if j1 < len(hw) else (hw[-1][0]["e"] if hw else None)
        diffs.append({"time": t, "loi": " ".join(x[0] for x in rw[i1:i2]),
                      "nghe": " ".join(x[0]["w"].strip() for x in hw[j1:j2])})
    st = PASS if cer <= CER_PASS else (REVIEW if cer <= CER_FAIL else FAIL)
    ex = "; ".join(f"{d['time']:.1f}s '{d['loi']}' → '{d['nghe']}'" if d["time"] is not None else f"'{d['loi']}' → ''"
                   for d in diffs[:8])
    rep.add(st, "Nghe lại lời", f"Sai {cer:.1%} ký tự so với kịch bản (đạt ≤ {CER_PASS:.0%}; > {CER_FAIL:.0%} = thiếu / "
            f"sai giọng). Khác: {ex or 'không'}" + (f" (+{len(diffs) - 8} chỗ)" if len(diffs) > 8 else ""),
            measured={"cer": round(cer, 4), "diffs": diffs[:40], "heard": " ".join(x[0]["w"] for x in hw)})


# ------------------------------------------------------------------ chạy
def run(proj: dict, plan: dict, video: str, draft: bool = False, asr: bool = True, sess_dir=None) -> dict:
    t0 = time.time()
    v = Path(video)
    rep = Report(plan)
    if not v.is_file():
        rep.add(FAIL, "File xuất", f"Không thấy file {v}")
        return _finish(rep, v, t0, draft)
    efps = None
    try:
        _vs, efps = check_format(rep, proj, probe(v), draft)
    except Exception as e:
        rep.add(FAIL, "Đọc file", f"ffprobe lỗi: {str(e)[:200]}")
    efps = efps or (min(int(proj["settings"]["fps"]), 24) if draft else int(proj["settings"]["fps"]))
    for name, fn in (("decode", lambda: check_decode(rep, v)), ("loud", lambda: check_loudness(rep, proj, v)),
                     ("black", lambda: check_black_freeze(rep, plan, proj, v))):
        try:
            fn()
        except Exception as e:
            rep.add(REVIEW, f"Không đo được ({name})", str(e)[:200])
    voice = []
    try:
        voice = check_timeline(rep, plan, proj, efps)
    except Exception as e:
        rep.add(REVIEW, "Không đo được (timeline)", str(e)[:200])
    for name, fn in (("content", lambda: check_content(rep, plan, proj)),
                     ("safe", lambda: check_safe_area(rep, plan, proj)),
                     ("sync", lambda: check_sync(rep, plan, proj, v, voice, efps) if voice else
                      rep.add(REVIEW, "Đồng bộ tiếng–hình", "Không có giọng để đo"))):
        try:
            fn()
        except Exception as e:
            rep.add(REVIEW, f"Không đo được ({name})", str(e)[:200])
    if asr:
        check_asr(rep, plan, v)
    else:
        rep.add(REVIEW, "Nghe lại lời", "Đã tắt — chưa đo")
    return _finish(rep, v, t0, draft)


def _finish(rep: Report, v: Path, t0: float, draft: bool) -> dict:
    counts = {s: sum(1 for i in rep.items if i["status"] == s) for s in (PASS, FAIL, REVIEW)}
    status = FAIL if counts[FAIL] else (REVIEW if counts[REVIEW] else PASS)
    return {"video": str(v), "draft": draft, "status": status, "counts": counts, "items": rep.items,
            "seconds": round(time.time() - t0, 1), "time": time.strftime("%Y-%m-%dT%H:%M:%S")}


def _t(t) -> str:
    return "" if t is None else f"{t:.2f}s"


def html(rep: dict) -> str:
    col = {PASS: "#1b7f3b", FAIL: "#b3261e", REVIEW: "#a15c00"}
    e = _html.escape
    rows = "".join(
        f"<tr><td style='color:{col[i['status']]};font-weight:600'>{i['status']}</td><td>{e(i['check'])}</td>"
        f"<td>{e(i['scene'] or '')}</td><td>{_t(i['time'])}</td>"
        f"<td>{e(i['detail'])}</td></tr>"
        for i in sorted(rep["items"], key=lambda i: ({FAIL: 0, REVIEW: 1, PASS: 2}[i["status"]], i["time"] or 0)))
    c = rep["counts"]
    return (f"<!doctype html><meta charset='utf-8'><title>QC KLACUT</title>"
            "<style>body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1d1d1f;background:#fff}"
            "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;"
            "vertical-align:top;font-size:14px}th{background:#f3f3f3}</style>"
            f"<h2>Báo cáo QC — <span style='color:{col[rep['status']]}'>{rep['status']}</span></h2>"
            f"<p>{e(rep['video'])}{' (bản nháp)' if rep['draft'] else ''} · {rep['time']} · đo {rep['seconds']}s<br>"
            f"PASS {c[PASS]} · FAIL {c[FAIL]} · NEEDS_REVIEW {c[REVIEW]}</p>"
            f"<table><tr><th>Kết quả</th><th>Phép kiểm</th><th>Cảnh</th><th>Thời điểm</th><th>Chi tiết</th></tr>{rows}</table>")


# ------------------------------------------------------------------ chuẩn hóa âm lượng sau xuất (không đụng engine xuất)
def _video_seconds(src: Path) -> float | None:
    r = _run([find_binary("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration",
              "-of", "csv=p=0", str(src)])
    try:
        return float(r.stdout.decode().strip().splitlines()[0])
    except Exception:
        return None


def _reencode_audio(src: Path, af: str, dst: Path) -> dict:
    d = _video_seconds(src)                 # tiếng không dài hơn hình (AAC hay đệm thêm 1 khung âm)
    if d:
        af = f"{af},atrim=0:{d:.3f}"
    r = _run(_ff("-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", af,
                 "-ar", "48000", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)))
    if r.returncode or not dst.is_file():
        raise RuntimeError("Chuẩn hóa âm lượng lỗi: " + r.stderr.decode("utf-8", "replace")[-300:])
    return loudness(dst)


def normalize_loudness(video: str | Path, target: float, tol: float = 0.3) -> dict:
    """Đo bản xuất; lệch chuẩn > tol LU hoặc đỉnh > TP_MAX -> chỉnh lại TIẾNG (hình giữ nguyên, -c:v copy):
    cách 1 loudnorm 2 lượt tuyến tính; chưa đạt -> cách 2 tăng/giảm dB + giới hạn đỉnh (alimiter), chỉnh lại 1 lần.
    Chọn bản đầu tiên đạt cả LUFS ± 0,5 và đỉnh ≤ TP_MAX; ghi đè file qua file tạm. Trả số đo từng bước."""
    v = Path(video)
    before = loudness(v)
    ok = lambda m: m["I"] is not None and abs(m["I"] - target) <= LUFS_TOL and m["TP"] is not None and m["TP"] <= TP_MAX
    if before["I"] is None:
        return {"changed": False, "before": before, "reason": "không đo được (im lặng?)"}
    if abs(before["I"] - target) <= tol and before["TP"] is not None and before["TP"] <= TP_MAX:
        return {"changed": False, "before": before}
    tries = []
    tmp = v.with_name(v.stem + ".lufs_tmp" + v.suffix)
    try:
        r = _run(_ff("-nostats", "-i", str(v), "-vn", "-af", f"loudnorm=I={target}:TP=-2:LRA=11:print_format=json",
                     "-f", "null", "-"))
        txt = r.stderr.decode("utf-8", "replace")
        js = json.loads(txt[txt.rfind("{"): txt.rfind("}") + 1])
        af = (f"loudnorm=I={target}:TP=-2:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
              f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:offset={js['target_offset']}:linear=true")
        m = _reencode_audio(v, af, tmp)
        tries.append({"cach": "loudnorm 2 lượt", **m})
        if not ok(m):
            gain = target - before["I"]
            lim = 10 ** (-2.4 / 20)
            for _ in range(2):
                af = f"volume={gain:.2f}dB,alimiter=limit={lim:.4f}:attack=1:release=60:level=disabled"
                m = _reencode_audio(v, af, tmp)
                tries.append({"cach": f"tăng {gain:+.1f} dB + giới hạn đỉnh", **m})
                if ok(m) or m["I"] is None:
                    break
                gain += target - m["I"]
        tmp.replace(v)
    finally:
        tmp.unlink(missing_ok=True)
    return {"changed": True, "before": before, "after": loudness(v), "tries": tries}
