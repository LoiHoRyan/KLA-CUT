"""Cho agent (Codex / Claude Code / Antigravity / API) NHÌN được: ảnh tham chiếu người dùng đính kèm và hình KẾT QUẢ
timeline (đủ chữ, đồ họa, phụ đề, hiệu ứng). MCP server trả kèm ảnh (image content) cho 2 công cụ này."""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import project as P
from .commands import A, I, N, S, Ctx, command

THUMB_W = 360
MAX_FRAMES = 12


def grid(items: list[tuple[str, str]], out: Path, cols: int = 4, thumb_w: int = THUMB_W) -> Path:
    """Ghép ảnh (đường dẫn, nhãn) thành 1 lưới JPG có nhãn (giây / tên) ở góc trên."""
    from PIL import Image, ImageDraw, ImageFont
    ims = []
    for path, label in items:
        try:
            with Image.open(path) as src:                  # đóng file ngay (Windows khóa file đang mở)
                im = src.convert("RGB")
        except OSError:
            continue                                       # ảnh hỏng / chưa ghi xong -> bỏ ảnh đó, ghép phần còn lại
        h = max(1, round(im.height * thumb_w / im.width))
        ims.append((im.resize((thumb_w, h)), label))
    if not ims:
        raise RuntimeError("Không mở được ảnh nào để ghép")
    cols = max(1, min(cols, len(ims)))
    rows = (len(ims) + cols - 1) // cols
    cell_h = max(im.height for im, _ in ims)
    pad = 6
    sheet = Image.new("RGB", (cols * (thumb_w + pad) + pad, rows * (cell_h + pad) + pad), (18, 18, 22))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.load_default(size=18)
    except TypeError:                                    # Pillow cũ
        font = ImageFont.load_default()
    for i, (im, label) in enumerate(ims):
        x = pad + (i % cols) * (thumb_w + pad)
        y = pad + (i // cols) * (cell_h + pad)
        sheet.paste(im, (x, y))
        if label:
            box = d.textbbox((0, 0), label, font=font)
            d.rectangle((x, y, x + box[2] - box[0] + 10, y + box[3] - box[1] + 8), fill=(0, 0, 0))
            d.text((x + 5, y + 3), label, fill=(255, 230, 0), font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, "JPEG", quality=82)
    return out


def _ref_sets(proj_dir: Path) -> list[Path]:
    base = proj_dir / "agent_refs"
    return sorted([d for d in base.iterdir() if d.is_dir()], key=lambda d: d.name) if base.is_dir() else []


@command("ref_view", "THAM CHIẾU: XEM ảnh / khung hình chính của ảnh-video tham chiếu người dùng đính kèm ở tab Agent AI "
         "(1 ảnh lưới có ghi giây) + số đo nhịp dựng (thời lượng, số cảnh, độ dài cảnh TB, mốc cắt, BPM). Gọi TRƯỚC khi "
         "dựng theo mẫu và khi tự so kết quả với mẫu.",
         {"set": S("thư mục agent_refs/<thời điểm> (bỏ trống = lần đính kèm mới nhất)"),
          "video": I("chỉ xem video tham chiếu thứ mấy (1, 2…)")}, [], "query")
def ref_view(ctx: Ctx, set=None, video=None):
    proj_dir = Path(ctx.sess.dir)
    sets = _ref_sets(proj_dir)
    if set:
        job = Path(set)
        job = job if job.is_absolute() else proj_dir / job
        if not job.is_dir() and (proj_dir / "agent_refs" / str(set)).is_dir():
            job = proj_dir / "agent_refs" / str(set)
    else:
        job = sets[-1] if sets else None
    if not job or not job.is_dir():
        raise RuntimeError("Chưa có tham chiếu nào được đính kèm trong dự án này (thư mục agent_refs trống).")
    refs = job / "refs"
    items, images, videos = [], [], []
    if video is None:
        for f in sorted((refs / "images").glob("*")) if (refs / "images").is_dir() else []:
            items.append((str(f), f.stem))
            images.append(str(f))
    vdirs = sorted(refs.glob("video*")) if refs.is_dir() else []
    if video is not None:
        vdirs = [d for d in vdirs if d.name == f"video{int(video):02d}"]
        if not vdirs:
            raise RuntimeError(f"Không có video tham chiếu số {video}")
    for vd in vdirs:
        facts = {}
        try:
            facts = json.loads((vd / "facts.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        frames = sorted((vd / "frames").glob("*.jpg"))
        for f in frames:
            t = f.stem.split("_", 1)[-1].rstrip("s")
            items.append((str(f), f"{vd.name[-2:]} {t}s"))
        videos.append({"dir": str(vd), "facts": facts, "frames": [str(f) for f in frames]})
    if not items:
        raise RuntimeError(f"Không thấy ảnh / khung hình trong {job}")
    sources = {}
    try:
        sources = json.loads((job / "refs.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    out = grid(items[:24], job / f"ref_view{'_v' + str(video) if video else ''}.jpg")
    return {"path": str(out), "set": str(job), "images": images, "videos": videos,
            "sources": sources.get("sources") or {}, "note": "Ảnh lưới: nhãn vàng = ảnh mẫu (refNN) hoặc 'số video + giây'."}


@command("timeline_frames", "TỰ KIỂM: chụp hình KẾT QUẢ timeline đã dựng (đủ video, chữ, đồ họa, phụ đề, hiệu ứng) tại "
         "các mốc giây → 1 ảnh lưới có ghi giây để so với yêu cầu / tham chiếu. Gọi sau khi sửa, trước khi báo xong.",
         {"times": A("các mốc giây trên timeline", {"type": "number"}),
          "count": I(f"không truyền times thì rải đều N mốc (mặc định 6, tối đa {MAX_FRAMES})"),
          "scale": N("tỉ lệ độ phân giải (mặc định 0.5)")}, [], "query")
def timeline_frames(ctx: Ctx, times=None, count=6, scale=0.5):
    from .preview import render_still
    dur = float(P.timeline_duration(ctx.p))
    if dur <= 0:
        raise RuntimeError("Timeline đang trống.")
    if times:
        ts = [min(max(0.0, float(t)), max(0.0, dur - 0.05)) for t in list(times)[:MAX_FRAMES]]
    else:
        n = max(1, min(MAX_FRAMES, int(count or 6)))
        ts = [round(dur * (i + 0.5) / n, 2) for i in range(n)]
    out_dir = Path(ctx.sess.dir) / "assets" / "agent_check" / time.strftime("%Y%m%d_%H%M%S")
    shots = []
    for i, t in enumerate(ts, 1):
        r = render_still(ctx.p, t, out_dir / f"f{i:02d}_{t:07.2f}s.png", scale=float(scale or 0.5))
        shots.append((r["path"], f"{t:.2f}s"))
    out = grid(shots, out_dir / "timeline_frames.jpg", cols=min(4, len(shots)))
    return {"path": str(out), "times": ts, "duration": round(dur, 2), "frames": [p for p, _ in shots]}


# ------------------------------------------------------------------ so bằng SỐ ĐO (cách làm của skill reanimate)
def _ref_video(proj_dir: Path, set_name, video) -> tuple[Path, dict, Path | None, list[tuple[float, Path]]]:
    sets = _ref_sets(proj_dir)
    job = (proj_dir / "agent_refs" / str(set_name)) if set_name else (sets[-1] if sets else None)
    if job is None or not job.is_dir():
        raise RuntimeError("Chưa có video tham chiếu nào được đính kèm trong dự án này.")
    vd = job / "refs" / f"video{int(video or 1):02d}"
    if not vd.is_dir():
        raise RuntimeError(f"Lần đính kèm {job.name} không có video tham chiếu số {int(video or 1)}.")
    facts = json.loads((vd / "facts.json").read_text(encoding="utf-8"))
    src = None
    try:
        p = json.loads((job / "refs.json").read_text(encoding="utf-8")).get("paths", {}).get(vd.relative_to(job).as_posix())
        src = Path(p) if p and Path(p).is_file() else None
    except (OSError, ValueError):
        src = None
    frames = []
    for f in sorted((vd / "frames").glob("*.jpg")):
        try:
            frames.append((float(f.stem.split("_", 1)[-1].rstrip("s")), f))
        except ValueError:
            continue
    return job, facts, src, frames


def _clip_at(proj: dict, t: float) -> dict | None:
    """Clip hình (video / ảnh) trên cùng đang hiện tại t — để gợi ý giá trị clip_color tuyệt đối cho đúng clip."""
    for tr in reversed([x for x in proj.get("tracks", []) if x.get("kind") == "video" and not x.get("hidden")]):
        for c in tr.get("clips", []):
            if c.get("media") and c.get("kind") not in ("text", "mg") and c["start"] <= t < P.clip_end(c):
                return c
    return None


def _ref_motion(vd: Path, src: Path | None) -> list[float] | None:
    """Mốc thay đổi hình của video mẫu (đọc từ file gốc 5 khung / giây, khung xám 64 px), lưu đệm motion.json."""
    import numpy as np
    from . import style_compare as SC
    from .util import find_binary, run
    cache = vd / "motion.json"
    try:
        return json.loads(cache.read_text(encoding="utf-8"))["events"]
    except (OSError, ValueError, KeyError):
        pass
    if src is None:
        return None
    r = run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", str(src), "-an", "-vf",
             f"fps={SC.EFFECT_FPS},scale=64:112,format=gray", "-f", "rawvideo", "-"], check=False)
    raw = r.stdout if isinstance(r.stdout, bytes) else b""
    if r.returncode != 0 or len(raw) < 64 * 112 * 3:
        return None
    n = len(raw) // (64 * 112)
    frames = np.frombuffer(raw[:n * 64 * 112], dtype=np.uint8).reshape(n, 112, 64).astype(np.float32) / 255.0
    ev = SC.motion_events(frames, SC.EFFECT_FPS)
    try:
        cache.write_text(json.dumps({"events": ev}), encoding="utf-8")
    except OSError:
        pass
    return ev


_POS_Y = {"top": 0.12, "center": 0.5, "middle": 0.5, "bottom": 0.82}


def _overlay_rows(proj: dict, t: float) -> list[int]:
    """Hàng (0 trên / 1 giữa / 2 dưới) của lớp chữ, đồ họa, phụ đề đang hiện tại t — đọc từ timeline."""
    ys = []
    for tr in proj.get("tracks", []):
        if tr.get("hidden"):
            continue
        for c in tr.get("clips", []):
            if c.get("kind") not in ("text", "mg") or not (c["start"] <= t < P.clip_end(c)):
                continue
            st = c.get("style") or c.get("mg") or {}
            y = st.get("y")
            ys.append(float(y) if y is not None else _POS_Y.get(st.get("position") or "bottom", 0.82))
    cap = proj.get("captions") or {}
    if any(float(i.get("start", 0)) <= t < float(i.get("end", 0)) for i in cap.get("items") or []):
        ys.append(_POS_Y.get((cap.get("style") or {}).get("position") or "bottom", 0.82))
    return [min(2, int(max(0.0, min(0.999, y)) * 3)) for y in ys]


@command("ref_compare", "SO VỚI MẪU BẰNG SỐ ĐO (như reanimate: dựng → chụp lại → so → sửa → lặp): đặt từng khung KẾT QUẢ "
         "timeline cạnh khung VIDEO THAM CHIẾU, đo độ sáng, tương phản, bão hòa, ấm/lạnh, bảng màu, bố cục chữ/đồ họa "
         "(lưới 3×3) và nhịp cắt; trả điểm 0–100, mục ĐẠT / LỆCH, gợi ý lệnh sửa + 1 ảnh ghép MẪU | BẠN. Gọi sau mỗi "
         "vòng sửa đến khi điểm ≥ 80 hoặc hết 3 vòng.",
         {"set": S("thư mục agent_refs/<thời điểm> (bỏ trống = lần đính kèm mới nhất)"),
          "video": I("video tham chiếu số mấy (mặc định 1)"),
          "pairs": A("các cặp [giây trong mẫu, giây trên timeline] cần so; bỏ trống = tự ghép theo tỉ lệ thời lượng",
                     {"type": "array", "items": {"type": "number"}}),
          "count": I("số cặp tự ghép khi không truyền pairs (mặc định 6, tối đa 12)")}, [], "query")
def ref_compare(ctx: Ctx, set=None, video=1, pairs=None, count=6):
    from . import style_compare as SC
    from .preview import render_still
    from .util import find_binary, run
    proj_dir = Path(ctx.sess.dir)
    job, facts, src, frames = _ref_video(proj_dir, set, video)
    dur = float(P.timeline_duration(ctx.p))
    if dur <= 0:
        raise RuntimeError("Timeline đang trống.")
    rdur = float(facts.get("duration") or 0) or (frames[-1][0] if frames else 1.0)
    out_dir = proj_dir / "assets" / "agent_check" / ("so_mau_" + time.strftime("%Y%m%d_%H%M%S"))
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = []
    if pairs:
        for p in list(pairs)[:MAX_FRAMES]:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValueError("Mỗi cặp phải là [giây trong mẫu, giây trên timeline].")
            plan.append((min(max(0.0, float(p[0])), max(0.0, rdur - 0.05)), min(max(0.0, float(p[1])), dur - 0.05)))
    else:
        if not frames:
            raise RuntimeError("Video tham chiếu chưa có khung hình chính — đính kèm lại video.")
        n = max(1, min(MAX_FRAMES, int(count or 6)))
        pick = [frames[round(i * (len(frames) - 1) / max(1, n - 1))] for i in range(min(n, len(frames)))]
        plan = [(t, min(dur - 0.05, t * dur / rdur)) for t, _ in dict.fromkeys(pick)]
    shots, tiles = [], []
    for i, (tr, tt) in enumerate(plan, 1):
        ref_img = None
        if src is not None and pairs:                        # cặp tự chọn: lấy đúng khung trong file gốc
            ref_img = out_dir / f"mau_{i:02d}_{tr:07.2f}s.jpg"
            r = run([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{tr:.3f}", "-i",
                     str(src), "-frames:v", "1", "-vf", "scale='min(720,iw)':-2", "-q:v", "3", str(ref_img)], check=False)
            if r.returncode != 0 or not ref_img.is_file():
                ref_img = None
        if ref_img is None:                                  # khung chính đã trích gần nhất
            tr, ref_img = min(frames, key=lambda f: abs(f[0] - tr))
        ours = render_still(ctx.p, tt, out_dir / f"ban_{i:02d}_{tt:07.2f}s.png", scale=0.5)["path"]
        shots.append((tr, tt, SC.metrics(SC.load(ref_img)), SC.metrics(SC.load(ours)), _clip_at(ctx.p, tt)))
        tiles += [(str(ref_img), f"MAU {tr:.2f}s"), (ours, f"BAN {tt:.2f}s")]
    mismatch = SC.video_mismatch([x[2] for x in shots], [x[3] for x in shots])
    rows = []
    for tr, tt, mr, mo, clip in shots:
        cmp = SC.compare_pair(mr, mo, (clip or {}).get("color_adjust") or {}, (clip or {}).get("id"), mismatch)
        if mismatch:                                         # mẫu đồ họa vs cảnh quay: so vị trí lớp chữ đọc từ timeline
            cmp["items"] = [SC.overlay_item(mr, _overlay_rows(ctx.p, tt)) if it["key"] == "layout" else it
                            for it in cmp["items"]]
            cmp["ok"] = all(it["dat"] is not False for it in cmp["items"])
        rows.append({"t_mau": round(tr, 2), "t_timeline": round(tt, 2), "clip": (clip or {}).get("id"),
                     "dat": cmp["ok"], "items": cmp["items"], "khac_loai": cmp["khac_loai"],
                     "loai_mau": cmp["loai_mau"], "mau_nhan": cmp["mau_nhan"], "vung_chu_mau": cmp["vung_chu_mau"]})
    pace = SC.compare_pace(facts, SC.timeline_cuts(ctx.p), dur)
    ref_ev = _ref_motion(job / "refs" / f"video{int(video or 1):02d}", src)
    our_ev, kinds = SC.timeline_events(ctx.p)
    if ref_ev is not None:
        effects = SC.compare_effects(ref_ev, rdur, our_ev, dur, kinds)
    else:
        effects = {"muc": "Mật độ hiệu ứng (thay đổi hình / 10 giây)", "key": "effects", "mau": None, "cua_ban": None,
                   "dat": None, "goi_y": "không đo được: không còn file video mẫu gốc — xem ref_view và tự đếm hiệu ứng",
                   "dang_co": kinds}
    summary = []
    for key in ("brightness", "contrast", "saturation", "warmth", "hist", "layout"):
        its = [it for r in rows for it in r["items"] if it["key"] == key]
        used = [it for it in its if it["dat"] is not None]
        bad = [it for it in used if not it["dat"]]
        summary.append({"muc": its[0]["muc"], "dat": f"{len(used) - len(bad)}/{len(used)}" if used else "không áp dụng",
                        "goi_y": bad[0]["goi_y"] if bad else ("" if used else its[0]["goi_y"])})
    summary.append({"muc": pace["muc"], "dat": "1/1" if pace["dat"] else "0/1", "goi_y": pace["goi_y"],
                    "mau": pace["mau"], "cua_ban": pace["cua_ban"]})
    ovs = SC.overlays(ctx.p)
    sync = SC.speech_sync(ovs, (ctx.p.get("captions") or {}).get("items") or [])
    clut = SC.clutter(ovs, dur)
    for it in (sync, clut):
        summary.append({"muc": it["muc"], "dat": "không đo được" if it["dat"] is None else ("1/1" if it["dat"] else "0/1"),
                        "goi_y": it["goi_y"], "mau": it["mau"], "cua_ban": it["cua_ban"]})
    summary.append({"muc": effects["muc"], "dat": "không đo được" if effects["dat"] is None else
                    ("1/1" if effects["dat"] else "0/1"), "goi_y": effects["goi_y"],
                    "mau": effects["mau"], "cua_ban": effects["cua_ban"], "dang_co": effects["dang_co"]})
    point = SC.score(rows + [pace, effects, effects, sync, sync, clut])  # hiệu ứng + khớp lời: nặng gấp đôi
    graphic = [r for r in rows if r["loai_mau"] == "do_hoa"] if mismatch else []
    accents = [r["mau_nhan"] for r in rows if r["mau_nhan"]]
    huong_dan = ""
    if mismatch:
        areas = sorted({a for r in graphic for a in r["vung_chu_mau"]})
        huong_dan = ("Mẫu là video ĐỒ HỌA / SLIDE (nền phẳng tối + chữ, thẻ), video của bạn là CẢNH QUAY: giống mẫu = THÊM "
                     "LỚP CHỮ / ĐỒ HỌA kiểu mẫu lên cảnh quay, KHÔNG chỉnh màu cả khung cho tối như nền mẫu. Làm theo skill "
                     "explainer-graphics / motion-graphics: tiêu đề từng bước bằng NỘI DUNG CỦA BẠN (lấy từ lời nói / phụ đề), "
                     f"đặt ở vùng {', '.join(areas)}" + (f", màu nhấn {accents[0]}" if accents else "") +
                     ", chữ đậm có nền khối tối bán trong suốt cho dễ đọc trên cảnh quay; giữ màu cảnh quay tự nhiên.")
    sheet = grid(tiles, out_dir / "so_mau.jpg", cols=2)
    log_f = job / "compare_log.json"
    try:
        log = json.loads(log_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log = []
    log.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "video": int(video or 1), "score": point})
    log_f.write_text(json.dumps(log[-50:], ensure_ascii=False, indent=1), encoding="utf-8")
    return {"path": str(sheet), "diem": point,
            "dat_nguong": point >= 80 and effects["dat"] is not False and sync["dat"] is not False,
            "vong": len(log),
            "loai_mau": "đồ họa / slide (video của bạn là cảnh quay)" if mismatch else "cùng loại với video của bạn",
            "mau_nhan": accents[0] if accents else None, "huong_dan": huong_dan,
            "diem_cac_lan": [x["score"] for x in log if x["video"] == int(video or 1)][-6:],
            "tong_hop": summary, "cap_khung": rows, "nhip_cat": pace, "hieu_ung": effects, "khop_loi": sync,
            "chong_chu": clut,
            "ghi_chu": "So PHONG CÁCH (nội dung 2 video khác nhau). Ảnh ghép: cột trái MẪU, cột phải BẠN cùng hàng. "
                       "Đọc huong_dan trước (nếu có). goi_y là giá trị ĐÍCH (đặt thẳng, không cộng dồn). Sửa các mục LỆCH "
                       "rồi gọi lại ref_compare; dừng khi dat_nguong = true (điểm ≥ 80 VÀ đủ hiệu ứng) hoặc sau 3 vòng. "
                       "Mục 'không áp dụng' không tính điểm."}
