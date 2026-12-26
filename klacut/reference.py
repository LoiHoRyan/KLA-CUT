"""VIDEO THAM CHIẾU: lấy video mẫu (file hoặc link TikTok / YouTube / Facebook), đo nhịp dựng bằng máy
(cắt cảnh, độ dài shot, BPM), rồi cho Gemini xem cả hình lẫn tiếng để viết BẢNG PROMPT (style board).

Kết quả lưu ở ~/.klacut/references/<mã>/ : ref.mp4 (video), proxy.mp4 (bản nhẹ gửi AI), sheet.jpg, facts.json,
board.json — phân tích 1 lần, sửa bảng và dựng lại bao nhiêu lần cũng được.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from . import style as ST
from .util import find_binary, home_dir, run

URL_RE = re.compile(r"^https?://", re.I)


def is_url(s: str) -> bool:
    return bool(URL_RE.match((s or "").strip()))


def ref_id(source: str) -> str:
    s = source.strip()
    if not is_url(s):
        p = Path(s).expanduser().resolve()
        st = p.stat()
        s = f"{p}|{st.st_size}|{int(st.st_mtime)}"
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]


def ref_dir(rid: str) -> Path:
    d = home_dir() / "references" / rid
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ tải link
YTDLP_MISSING = ("Máy chưa có yt-dlp để tải link. KLACUT không tự cài thư viện. Cách xử lý: tải video về máy rồi "
                 "dùng 'Chọn video…' (MP4/MOV), hoặc tự cài yt-dlp vào môi trường KLACUT nếu bạn muốn.")


def _yt_dlp():
    try:
        import yt_dlp
    except ImportError as e:
        raise RuntimeError(YTDLP_MISSING) from e
    return yt_dlp


def _explain(msg: str) -> str:
    m = msg.lower()
    if any(k in m for k in ("login", "cookies", "sign in", "private", "members", "age")):
        return (" — Video cần đăng nhập / riêng tư / giới hạn. KLACUT không vượt qua đăng nhập hoặc giới hạn truy cập: "
                "hãy dùng file MP4/MOV bạn có quyền dùng.")
    if "drm" in m:
        return " — Video có DRM, không tải / phân tích được. Dùng file MP4/MOV bạn có quyền."
    if any(k in m for k in ("unsupported url", "no video", "unable to extract")):
        return " — Trang này không hỗ trợ hoặc không có video công khai."
    return ""


URL_OK = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.I)


def check_url(url: str, timeout: float = 30) -> dict:
    """Kiểm tra link: định dạng, khả năng truy cập, thông tin video — KHÔNG tải video, không dùng cookie đăng nhập."""
    url = (url or "").strip()
    if not URL_OK.match(url):
        return {"ok": False, "url": url, "error": "Link không hợp lệ (cần http/https)"}
    try:
        yt_dlp = _yt_dlp()
    except RuntimeError as e:
        return {"ok": False, "url": url, "error": str(e)}
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True, "socket_timeout": timeout}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        msg = str(e)
        return {"ok": False, "url": url, "error": f"Không truy cập được: {msg[:250]}{_explain(msg)}"}
    return {"ok": True, "url": url, "title": info.get("title"), "uploader": info.get("uploader"),
            "duration": info.get("duration"), "extractor": info.get("extractor_key"),
            "thumbnail": info.get("thumbnail"), "drm": bool(info.get("has_drm"))}


def download(url: str, out_dir: Path, on_progress=None) -> dict:
    from .media import probe

    out_dir = Path(out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    # Hậu xử lý/ghép luồng có thể đổi tên và đuôi file tải về.
    downloaded_paths = []

    def remember(d):
        if isinstance(d, dict):
            for key in ("filepath", "filename", "_filename"):
                if d.get(key):
                    downloaded_paths.append(Path(d[key]))
            remember(d.get("info_dict"))
            for key in ("requested_downloads", "entries"):
                for item in d.get(key) or []:
                    remember(item)

    say = on_progress or (lambda s: None)
    yt_dlp = _yt_dlp()                      # không tự cài / cập nhật (Mốc 4)

    def hook(d):
        if d.get("status") == "finished":
            remember(d)
        if d.get("status") == "downloading":
            say(f"Đang tải… {d.get('_percent_str', '').strip()}")

    ff = Path(find_binary("ffmpeg")).parent
    opts = {"outtmpl": str(out_dir / "ref.%(ext)s"), "format": "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b",
            "merge_output_format": "mp4", "noplaylist": True, "quiet": True, "no_warnings": True,
            "ffmpeg_location": str(ff), "progress_hooks": [hook],
            "postprocessor_hooks": [remember], "retries": 3}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:
        msg = str(e)
        raise RuntimeError(f"Không tải được link: {msg[:300]}{_explain(msg)}")
    if not isinstance(info, dict):
        raise RuntimeError("Link không trả về thông tin video. Hãy dán link của một video TikTok cụ thể.")
    remember(info)
    # Ưu tiên đường dẫn cuối cùng (sau ghép), rồi mới tìm file theo tên dự phòng.
    files = sorted(out_dir.glob("ref.*"), key=lambda p: p.stat().st_mtime, reverse=True)
    candidates = list(reversed(downloaded_paths)) + files
    seen = set()
    video = None
    for candidate in candidates:
        candidate = candidate if candidate.is_absolute() else out_dir / candidate.name
        candidate = candidate.resolve()
        if candidate in seen or candidate.suffix.lower() in (".part", ".ytdl", ".json", ".jpg", ".png"):
            continue
        seen.add(candidate)
        if not candidate.is_file() or candidate.stat().st_size == 0:
            continue
        try:
            details = probe(candidate)
        except Exception:
            continue
        if details.get("kind") == "video":
            video = candidate
            break
    if video is None:
        names = ", ".join(p.name for p in files[:8]) or "không có file"
        if any(p.suffix.lower() in (".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wav") for p in files) or "/photo/" in url:
            raise RuntimeError(
                "Link này là bài đăng ẢNH LƯỚT (slideshow) — TikTok chỉ cho tải phần nhạc, không có hình "
                f"(Thư mục tải: {out_dir}. File tìm thấy: {names}). Cách làm: quay màn hình bài đó trên điện thoại, "
                "gửi file về máy rồi bấm 'Chọn video…'.")
        raise RuntimeError(
            "Không nhận được file video hợp lệ từ link (đã kiểm tra bằng FFprobe). "
            f"Thư mục tải: {out_dir}. File tìm thấy: {names}. "
            "Hãy dùng link của một video cụ thể; nếu video cần đăng nhập, tải về máy rồi chọn 'Chọn video…'.")
    return {"path": str(video), "title": info.get("title") or "", "uploader": info.get("uploader") or "",
            "url": info.get("webpage_url") or url, "duration": info.get("duration")}


# ------------------------------------------------------------------ đo bằng máy
def _scenes_fast(path: str, threshold: float = 0.32) -> list[float]:
    """Dò điểm cắt trên ảnh thu nhỏ (nhanh hơn nhiều so với độ phân giải gốc)."""
    err = run([find_binary("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-an",
               "-vf", f"scale=192:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]).stderr
    err = err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err)
    return [round(float(m.group(1)), 3) for m in re.finditer(r"pts_time:([\d.]+)", err)]


def measure(path: str, out_dir: Path) -> dict:
    from . import analysis, media
    info = media.probe(path)
    dur = float(info.get("duration") or 0)
    if dur <= 0:
        raise RuntimeError("Không đọc được thời lượng video tham chiếu")
    cuts = [t for t in _scenes_fast(path) if 0.15 < t < dur - 0.15]
    # gộp các cắt quá sát (chớp sáng/hiệu ứng)
    merged: list[float] = []
    for t in cuts:
        if not merged or t - merged[-1] > 0.25:
            merged.append(round(t, 2))
    bounds = [0.0] + merged + [dur]
    shots = [b - a for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    facts = {"duration": round(dur, 2), "width": info.get("width"), "height": info.get("height"),
             "fps": info.get("fps"), "has_audio": info.get("has_audio"),
             "aspect": "9:16" if (info.get("height") or 0) > (info.get("width") or 0) * 1.2 else
                       ("1:1" if abs((info.get("height") or 1) - (info.get("width") or 1)) < 50 else "16:9"),
             "cuts": merged[:300], "shots": len(shots),
             "shot_avg": round(sum(shots) / len(shots), 2) if shots else round(dur, 2),
             "shot_min": round(min(shots), 2) if shots else round(dur, 2),
             "cuts_per_min": round(len(merged) / dur * 60, 1)}
    if info.get("has_audio") and dur >= 4:
        try:
            from . import beats
            b = beats.analyze(path, 0.0, min(dur, 120.0))
            facts["bpm"], facts["beat_conf"] = b["bpm"], b["confidence"]
            if facts["cuts"] and b["beats"]:             # cắt có trùng beat không?
                bt = b["beats"]
                near = sum(1 for c in merged if min(abs(c - x) for x in bt) < 0.09)
                facts["cuts_on_beat"] = round(near / max(1, len(merged)), 2)
        except Exception:
            pass
    sheet = out_dir / "sheet.jpg"
    try:
        analysis.contact_sheet(path, str(sheet), count=16, duration=dur, cols=4, thumb_w=240)
        facts["sheet"] = str(sheet)
    except Exception:
        pass
    return facts


def make_proxy(path: str, out_dir: Path, max_seconds: float = 600) -> str:
    """Bản nhẹ để gửi AI: cạnh ngắn 480px, 24fps, âm thanh mono 64k."""
    out = out_dir / "proxy.mp4"
    if out.exists() and out.stat().st_mtime >= Path(path).stat().st_mtime:
        return str(out)
    run([find_binary("ffmpeg"), "-v", "error", "-y", "-i", path, "-t", f"{max_seconds:.0f}",
         "-vf", "scale='if(gt(iw,ih),-2,480)':'if(gt(iw,ih),480,-2)',fps=24",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-c:a", "aac", "-b:a", "64k", "-ac", "1",
         "-movflags", "+faststart", str(out)])
    return str(out)


# ------------------------------------------------------------------ AI viết bảng prompt
PROMPT = """Bạn là đạo diễn dựng video ngắn (TikTok/Reels/Shorts) người Việt. Hãy XEM KỸ video mẫu này (cả hình, chữ trên
màn, chuyển động, âm thanh, nhạc, SFX, lời nói) và rút ra Ý TƯỞNG + THIẾT KẾ để tôi dựng lại phong cách tương tự cho
video CỦA TÔI (nội dung khác) bằng phần mềm KLACUT.

Số đo bằng máy của video mẫu (tin cậy, dùng để điền các số):
{facts}
{notes}
YÊU CẦU:
- Trả về DUY NHẤT 1 object JSON đúng khuôn dưới đây (khóa tiếng Việt không dấu như mẫu), giá trị viết tiếng Việt có dấu.
- Với ô "MỘT trong [...]" phải chọn đúng 1 giá trị trong danh sách; "DANH SÁCH con của [...]" chỉ dùng giá trị trong danh sách.
- Chọn mẫu đồ họa (mau_mg), kiểu phụ đề, chuyển cảnh, hiệu ứng… GẦN NHẤT với cái thấy trong video.
- "cau_truc": chia video mẫu thành các cảnh/ý theo thời gian thật (5-14 cảnh), ghi nguyên văn chữ trên màn nếu đọc được.
- Ghi chú (ghi_chu) phải CỤ THỂ, dùng được ngay: cỡ chữ to/nhỏ, chữ hiện kiểu gì, màu gì, nằm đâu, nhịp ra sao.
- Màu dạng #RRGGBB đo từ video. Không bịa thứ không thấy.

KHUÔN JSON:
{schema}
"""


def _parse_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            s = re.sub(r",\s*([}\]])", r"\1", m.group(0))       # bỏ dấu phẩy thừa
            return json.loads(s)
        raise RuntimeError("AI trả về không phải JSON:\n" + text[:600])


def board_from_facts(facts: dict) -> dict:
    """Không có AI: điền những gì đo được."""
    sa = float(facts.get("shot_avg") or 3)
    pace = "rất nhanh" if sa < 1.2 else "nhanh" if sa < 2.5 else "vừa" if sa < 5 else "chậm"
    b = {"tong_quan": {"ten": "Mẫu từ video tham chiếu", "nhip": pace, "thoi_luong": facts.get("duration") or 0},
         "cat_ghep": {"shot_tb": sa, "theo_beat": (facts.get("cuts_on_beat") or 0) > 0.5,
                      "zoom_xen_ke": 1.12 if sa < 2.5 else 1.0},
         "am_thanh": {"bpm": facts.get("bpm") or 0},
         "ghi_chu_them": "Chưa có AI phân tích — mới điền số đo nhịp. Thêm Gemini API key rồi bấm Phân tích để có đủ."}
    return ST.normalize(b)


def analyze(path: str, facts: dict, out_dir: Path, notes: str = "", model: str | None = None,
            on_progress=None, allow_fallback: bool = False, engine: str = "gemini") -> tuple[dict, str]:
    """Gemini (cloud). Mốc 4: lỗi thì BÁO LỖI, không tự chuyển sang nhà cung cấp AI khác (allow_fallback mặc định tắt).
    engine = claude / codex / agy: dùng CLI đã đăng nhập (ảnh khung hình + lời nói), xem reference_cli."""
    if engine and engine != "gemini":
        from . import reference_cli as RC
        f = {k: v for k, v in facts.items() if k not in ("sheet", "cuts")}
        f["cuts_first_40"] = facts.get("cuts", [])[:40]
        base = PROMPT.format(facts=json.dumps(f, ensure_ascii=False),
                             notes=(f"\nGhi chú của tôi về video của tôi / điều muốn học: {notes}\n" if notes else ""),
                             schema=ST.schema_text())
        return RC.analyze(engine, path, facts, out_dir, base, on_progress)
    from .llm import gemini_video, LLM, APIError
    from .util import load_config
    import urllib.error
    say = on_progress or (lambda s: None)
    say("Đang tạo bản nhẹ để gửi AI…")
    proxy = make_proxy(path, out_dir)
    f = {k: v for k, v in facts.items() if k not in ("sheet", "cuts")}
    f["cuts_first_40"] = facts.get("cuts", [])[:40]
    prompt = PROMPT.format(facts=json.dumps(f, ensure_ascii=False),
                           notes=(f"\nGhi chú của tôi về video của tôi / điều muốn học: {notes}\n" if notes else ""),
                           schema=ST.schema_text())
    fps = 2.0 if facts.get("duration", 60) <= 90 else None
    from .ai_hub import cost
    cfg = load_config()
    gm = model or cfg.get("ref_model") or (cfg.get("models") or {}).get("gemini") or "gemini"
    dur = float(facts.get("duration") or 60)
    task = cost.llm_task("gemini", gm, "Phân tích video tham chiếu (hình + tiếng) -> bảng prompt / phong cách",
                         f"bản nhẹ của video ({dur:.0f} s, 480p, tiếng mono) + số đo nhịp", chars=len(prompt),
                         video_s=min(dur, 600), max_requests=4, out_tokens=8192)
    try:
        with cost.ensure(task):
            text, used = gemini_video(prompt, proxy, model=model, fps=fps, on_progress=say)
    except (APIError, TimeoutError, ConnectionError, urllib.error.URLError) as e:
        if not allow_fallback:
            raise RuntimeError(f"Gemini lỗi: {str(e)[:300]}. KLACUT không tự chuyển sang dịch vụ AI khác — "
                               "hãy thử lại, hoặc chọn AI LOCAL (trên máy, không phí).") from e
        if not load_config().get('ai_fallback', True):
            raise
        sheet = Path(facts.get('sheet') or out_dir / 'sheet.jpg')
        if not sheet.is_file():
            from .analysis import contact_sheet
            contact_sheet(proxy, str(sheet), count=16, cols=4)
        say('Gemini xem video gặp lỗi. Đang chuyển sang phân tích ảnh mẫu và số đo (không nghe âm thanh)…')
        llm = LLM.from_config()
        image_prompt = (prompt + '\n\nCHẾ ĐỘ DỰ PHÒNG: Bạn chỉ nhận ảnh lưới theo thứ tự thời gian và số đo. '
                        'Không được khẳng định đã xem video hoặc nghe tiếng. Không bịa lời thoại, SFX, '
                        'âm nhạc hay thời điểm cảnh chính xác. Ghi rõ giới hạn này trong ghi_chu_them. '
                        'Vẫn trả duy nhất JSON theo khuôn.')
        with cost.ensure(cost.llm_task(llm.provider, llm.model, "Phân tích ảnh mẫu video tham chiếu (dự phòng)",
                                       "1 ảnh lưới khung hình + số đo nhịp", chars=len(image_prompt), images=1)):
            text = llm.vision(image_prompt, [str(sheet)])
        used = f'{llm.provider}/{llm.model} (ảnh mẫu; không nghe âm thanh)'
    raw = _parse_json(text)
    (out_dir / "ai_raw.json").write_text(text, encoding="utf-8")
    board = ST.normalize(raw)
    sa = facts.get("shot_avg")
    if sa and not raw.get("cat_ghep", {}).get("shot_tb"):
        board["cat_ghep"]["shot_tb"] = sa
    if facts.get("bpm") and not board["am_thanh"]["bpm"]:
        board["am_thanh"]["bpm"] = facts["bpm"]
    return board, used


def add(source: str, on_progress=None) -> dict:
    """Lấy video mẫu + đo nhịp (chưa gọi AI). Trả về bản ghi tham chiếu."""
    say = on_progress or (lambda s: None)
    source = source.strip().strip('"')
    rid = ref_id(source)
    d = ref_dir(rid)
    meta_f = d / "meta.json"
    if meta_f.exists():
        meta = json.loads(meta_f.read_text(encoding="utf-8"))
        if Path(meta.get("path", "")).exists() and meta.get("facts"):
            return meta
    if is_url(source):
        say("Đang tải video từ link…")
        info = download(source, d, say)
    else:
        p = Path(source).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Không thấy file: {p}")
        info = {"path": str(p), "title": p.stem, "url": "", "uploader": ""}
    say("Đang tạo bản nhẹ (proxy)…")
    proxy = make_proxy(info["path"], d)
    say("Đang đo nhịp cắt, beat…")
    facts = measure(proxy, d)
    meta = {"id": rid, "source": source, **info, "facts": facts}
    meta_f.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def clear_cache(rid: str) -> None:
    shutil.rmtree(home_dir() / "references" / rid, ignore_errors=True)
