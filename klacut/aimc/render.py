"""Quy trình render AI MC (chạy trong luồng nền của KLACUT, giao diện không bị khóa).

1. Kiểm tra: âm thanh, nhân vật, bối cảnh, xác nhận quyền, model đã cài.
2. Chuẩn bị: âm thanh -> WAV 16 kHz mono (chỉ để model đọc); ảnh nhân vật -> PNG đúng chiều.
3. Chuyển động + khẩu hình: worker Ditto trong môi trường riêng (tiến trình con, hủy được).
4. Ghép bối cảnh: giữ nền ảnh / nền có sẵn / ảnh-video của bạn (tách người bằng RVM có sẵn) + vị trí, tỷ lệ.
5. Ghép lại ÂM THANH GỐC (không tạo lại giọng): AAC/M4A chép nguyên, định dạng khác mã hóa AAC 320 kbps.
6. Xuất MP4 vào <dự án>/aimc/renders/<id>/ — không ghi đè, không tự xóa bản cũ.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path

from .. import media as M
from ..util import CREATE_NO_WINDOW, find_binary
from . import env as E
from .store import EMOTIONS, QUALITY, AimcStore, canvas_size, get_character, now

STEPS = ["Kiểm tra đầu vào", "Chuẩn bị dữ liệu", "Chuyển động & khẩu hình", "Ghép bối cảnh", "Ghép âm thanh gốc",
         "Xuất MP4"]
MAX_AUDIO_S = 30 * 60
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VID_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


class Cancelled(Exception):
    pass


class RenderError(RuntimeError):
    pass


def _run(cmd: list, cancel: threading.Event | None, on_line=None, timeout: float | None = None) -> str:
    """Chạy tiến trình con; hủy được giữa chừng; trả stderr cuối nếu lỗi."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", creationflags=CREATE_NO_WINDOW)
    err: list[str] = []
    t_err = threading.Thread(target=lambda: err.extend(p.stderr), daemon=True)
    t_err.start()
    t0 = time.time()
    try:
        for line in p.stdout:
            if on_line:
                on_line(line.rstrip("\n"))
            if cancel is not None and cancel.is_set():
                break
            if timeout and time.time() - t0 > timeout:
                break
        if cancel is not None and cancel.is_set():
            p.kill()
            p.wait()
            raise Cancelled()
        rc = p.wait()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        t_err.join(timeout=5)
        p.stdout.close()
        p.stderr.close()
    if rc != 0:
        raise RenderError(f"{Path(cmd[0]).name} lỗi (mã {rc}): {''.join(err)[-1200:]}")
    return "".join(err)


def check(project_dir: str | Path) -> dict:
    """Kiểm tra đầu vào + điều kiện render. {'ok', 'problems': [...], 'cfg': {...}}"""
    st = AimcStore(project_dir).load()
    probs = []
    a, ch, bg, s = st.get("audio"), st.get("character"), st.get("background"), st["settings"]
    if not a or not Path(a.get("path", "")).exists():
        probs.append("Chưa chọn file âm thanh")
    else:
        if not a.get("consent"):
            probs.append("Chưa xác nhận quyền dùng giọng nói trong file âm thanh")
        if not (a.get("duration") or 0) > 0.3:
            probs.append("File âm thanh quá ngắn hoặc không đọc được")
        elif a["duration"] > MAX_AUDIO_S:
            probs.append(f"File âm thanh dài {a['duration'] / 60:.0f} phút — tối đa 30 phút mỗi lần render")
    if not ch:
        probs.append("Chưa chọn nhân vật")
    else:
        lib = get_character(ch.get("id", ""))
        if not lib or not Path(lib["image"]).exists():
            probs.append("Ảnh nhân vật không còn trong thư viện")
        elif not (lib.get("consent") or {}).get("attested"):
            probs.append("Nhân vật chưa có xác nhận quyền sử dụng hình ảnh")
    if s["bg_mode"] == "custom" and (not bg or not Path(bg.get("path", "")).exists()):
        probs.append("Chưa chọn ảnh / video bối cảnh")
    envst = E.status()
    if not envst["ready"]:
        probs.append(envst["reason"])
    return {"ok": not probs, "problems": probs, "state": st, "env": envst}


def render(project_dir: str | Path, progress=None, cancel: threading.Event | None = None) -> dict:
    """progress(step_index, fraction_0_1, message). Trả bản ghi render (đã lưu vào lịch sử)."""
    from ..license import require                # bản cài hết dùng thử: khóa AI MC
    require("ai")
    cancel = cancel or threading.Event()
    store = AimcStore(project_dir)
    t0 = time.time()

    def rep(step, frac, msg=""):
        if progress:
            progress(step, max(0.0, min(1.0, frac)), msg)

    def stop():
        if cancel.is_set():
            raise Cancelled()

    rep(0, 0.0, STEPS[0])
    chk = check(project_dir)
    if not chk["ok"]:
        raise RenderError("Chưa render được:\n- " + "\n- ".join(chk["problems"]))
    st = chk["state"]
    s, a = st["settings"], st["audio"]
    ch = get_character(st["character"]["id"])
    W, H = canvas_size(s["aspect"], s["resolution"])
    rid = store.new_render_id()
    out_dir = store.renders_dir() / rid
    out_dir.mkdir(parents=True, exist_ok=False)
    work = out_dir / "work"
    work.mkdir()
    rec = {"id": rid, "created": now(), "status": "running", "settings": dict(s),
           "audio": {"name": a["name"], "path": a["path"], "duration": a["duration"]},
           "character": {"id": ch["id"], "name": ch["name"], "image": ch["image"]},
           "background": st.get("background") if s["bg_mode"] == "custom" else
           ({"preset": s["bg_preset"]} if s["bg_mode"] == "preset" else {"keep": True}),
           "canvas": f"{W}x{H}", "engine": E.ENGINE["id"]}
    store.add_render(rec)
    ff = find_binary("ffmpeg")
    try:
        # 2. chuẩn bị
        rep(1, 0.1, "Chuyển âm thanh sang 16 kHz cho model…")
        wav16 = work / "audio16k.wav"
        _run([ff, "-v", "error", "-y", "-i", a["path"], "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav16)],
             cancel)
        img = work / "character.png"
        _run([ff, "-v", "error", "-y", "-i", ch["image"], "-frames:v", "1",
              "-vf", f"scale='min({max(W, H)},iw)':'min({max(W, H)},ih)':force_original_aspect_ratio=decrease"
                     ":force_divisible_by=2",          # không lớn hơn khung xuất (ảnh to chỉ làm chậm, không nét hơn)
              str(img)], cancel)
        rep(1, 1.0, "Đã chuẩn bị")
        stop()
        # 3. Ditto
        raw = work / "talking_raw.mp4"
        cancel_file = work / "CANCEL"
        job = {"model_dir": str(E.model_dir()), "image": str(img), "audio16k": str(wav16), "out": str(raw),
               "cancel_file": str(cancel_file), "emo": EMOTIONS[s["emotion"]][1],
               "sampling_timesteps": QUALITY[s["quality"]][1], "max_size": 1920}
        (work / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
        result = {}

        def on_line(line):
            if not line.startswith("@@"):
                return
            try:
                m = json.loads(line[2:])
            except Exception:
                return
            if "ok" in m:
                result.update(m)
            else:
                rep(2, float(m.get("progress", 0)), m.get("msg", ""))

        lock = _gpu_lock(cancel, lambda m: rep(2, 0.0, m))
        t_d = time.time()
        done = threading.Event()
        holder: dict = {}
        watcher = threading.Thread(target=_watch_cancel, args=(cancel, done, cancel_file, holder), daemon=True)
        watcher.start()
        try:
            envx = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            p = subprocess.Popen([str(E.env_python()), "-X", "utf8", str(E.worker_script()), str(work / "job.json")],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                 errors="replace", creationflags=CREATE_NO_WINDOW, env=envx)
            holder["p"] = p
            err: list[str] = []
            te = threading.Thread(target=lambda: err.extend(p.stderr), daemon=True)
            te.start()
            for line in p.stdout:
                on_line(line.rstrip("\n"))
            rc = p.wait()
            te.join(timeout=5)
            p.stdout.close()
            p.stderr.close()
        finally:
            done.set()
            if lock is not None:
                lock.release()
        (work / "worker_stderr.txt").write_text("".join(err)[-20000:], encoding="utf-8")
        if cancel.is_set() or result.get("cancelled"):
            raise Cancelled()
        if rc != 0 or not result.get("ok") or not raw.exists():
            msg = result.get("error") or "".join(err)[-800:]
            if result.get("no_face"):
                msg = ("Không tìm thấy khuôn mặt trong ảnh nhân vật. Dùng ảnh chân dung hoặc nửa người, mặt nhìn thẳng, "
                       "đủ sáng, không che mặt.")
            raise RenderError(f"Model Ditto lỗi: {msg}")
        rec["ditto"] = {k: result.get(k) for k in ("frames", "render_s", "rtf", "total_s", "vram_peak_torch_mb",
                                                   "vram_total_used_mb", "load", "settings")}
        rec["ditto"]["wall_s"] = round(time.time() - t_d, 1)
        stop()
        # 4. ghép bối cảnh (chưa có tiếng)
        dur = float(a["duration"])
        vid = work / "composed.mp4"
        _compose(ff, raw, vid, s, st.get("background"), W, H, dur, work, cancel, lambda f, m: rep(3, f, m))
        stop()
        # 5. ghép âm thanh gốc
        rep(4, 0.2, "Ghép âm thanh gốc…")
        out = out_dir / f"AI_MC_{rid}.mp4"
        src_ext = Path(a["path"]).suffix.lower()
        acodec = ["-c:a", "copy"] if src_ext in (".m4a", ".aac") else ["-c:a", "aac", "-b:a", "320k"]
        tmp_out = out.with_name(out.stem + ".part.mp4")
        _run([ff, "-v", "error", "-y", "-i", str(vid), "-i", a["path"], "-map", "0:v:0", "-map", "1:a:0",
              "-c:v", "copy", *acodec, "-t", f"{dur:.3f}", "-movflags", "+faststart", str(tmp_out)], cancel)
        rep(4, 1.0, "Đã ghép âm thanh")
        # 6. xuất
        rep(5, 0.5, "Kiểm tra file xuất…")
        tmp_out.replace(out)
        info = M.probe(out)
        rec.update(status="done", out=str(out), duration=round(info["duration"], 3), size=f"{info['width']}x{info['height']}",
                   mb=round(out.stat().st_size / 1e6, 1), seconds=round(time.time() - t0, 1), finished=now())
        store.patch_render(rid, **{k: rec[k] for k in ("status", "out", "duration", "size", "mb", "seconds", "finished",
                                                       "ditto")})
        rep(5, 1.0, "✓ Render hoàn tất")
        return rec
    except Cancelled:
        store.patch_render(rid, status="cancelled", finished=now(), seconds=round(time.time() - t0, 1))
        raise
    except Exception as e:
        store.patch_render(rid, status="error", error=str(e)[:1500], finished=now(), seconds=round(time.time() - t0, 1))
        raise


def _watch_cancel(cancel: threading.Event, done: threading.Event, cancel_file: Path, holder: dict):
    """Khi bấm Hủy: báo worker dừng êm (file CANCEL); quá 20 s chưa dừng thì buộc dừng tiến trình."""
    while not done.is_set():
        if cancel.wait(0.3):
            break
    if done.is_set() and not cancel.is_set():
        return
    cancel_file.write_text("1", encoding="utf-8")
    if done.wait(20):
        return
    p = holder.get("p")
    if p is not None and p.poll() is None:
        p.kill()


def _gpu_lock(cancel: threading.Event, say):
    """Khóa GPU chung với AI Remake (Whisper, LoRA…): chờ tới khi rảnh, hủy được."""
    from ..remake.jobs import GpuLock
    lock = GpuLock("aimc_ditto")
    t = time.time()
    while not lock.acquire():
        if cancel.is_set():
            raise Cancelled()
        h = lock.holder() or {}
        say(f"GPU đang bận ({h.get('owner', '?')}) — đang chờ… {int(time.time() - t)} s")
        time.sleep(1.5)
    return lock


def layout(W: int, H: int, cw0: int, ch0: int, s: dict) -> tuple[int, int, int, int]:
    """Kích thước + vị trí nhân vật trên khung. Tỷ lệ 1.0 = VỪA KHUNG (cao tối đa = khung, không tràn ngang),
    nên ảnh vuông / ngang không bị cắt mất 2 bên. char_x = tâm ngang, char_y = mép dưới (0..1 theo khung)."""
    base_h = min(H, W * ch0 / cw0)
    CH = max(2, int(round(base_h * float(s["char_scale"]) / 2)) * 2)
    CW = max(2, int(round(cw0 * CH / ch0 / 2)) * 2)
    X = int(round(float(s["char_x"]) * W - CW / 2))
    Y = int(round(float(s["char_y"]) * H - CH))
    return CW, CH, X, Y


def _compose(ff, raw: Path, out: Path, s: dict, bg: dict | None, W: int, H: int, dur: float, work: Path,
             cancel, rep) -> None:
    info = M.probe(raw)
    cw0, ch0 = info["width"], info["height"]
    CW, CH, X, Y = layout(W, H, cw0, ch0, s)
    mode = s["bg_mode"]
    inputs: list[str] = []
    if mode == "keep":
        inputs = ["-i", str(raw)]
        fc = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:2,"
              f"eq=brightness=-0.06,setsar=1[bg];[b]scale={CW}:{CH},setsar=1[c];[bg][c]overlay={X}:{Y}:shortest=1,"
              f"format=yuv420p[v]")
    else:
        rep(0.05, "Tách nhân vật khỏi nền ảnh (RVM)…")
        from .. import matte as MT
        mt = MT.create(str(raw), work / "matte", cw0, ch0, 25.0, dur, progress=lambda f: rep(0.05 + 0.5 * f, "Tách nền…"))
        if cancel.is_set():
            raise Cancelled()
        if mode == "preset":
            from .backgrounds import render_preset
            bgp = render_preset(s["bg_preset"], W, H)
            inputs = ["-loop", "1", "-framerate", "25", "-t", f"{dur + 0.5:.3f}", "-i", str(bgp)]
        else:
            p = Path(bg["path"])
            if p.suffix.lower() in IMG_EXT:
                inputs = ["-loop", "1", "-framerate", "25", "-t", f"{dur + 0.5:.3f}", "-i", str(p)]
            else:
                inputs = ["-stream_loop", "-1", "-t", f"{dur + 0.5:.3f}", "-i", str(p)]
        inputs += ["-i", str(raw), "-i", mt["path"]]
        fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=25,setsar=1,format=yuv420p[bg];"
              f"[2:v]scale={CW}:{CH},format=gray[m];[1:v]scale={CW}:{CH},format=rgba[c];[c][m]alphamerge[ca];"
              f"[bg][ca]overlay={X}:{Y}:shortest=1,format=yuv420p[v]")
    rep(0.6, "Ghép nhân vật vào bối cảnh…")
    total_ms = max(1.0, dur * 1000)

    def on_line(line):
        if line.startswith("out_time_ms="):
            try:
                rep(0.6 + 0.39 * min(1.0, int(line.split("=")[1]) / 1000 / total_ms), "Ghép nhân vật vào bối cảnh…")
            except ValueError:
                pass
    _run([ff, "-v", "error", "-y", *inputs, "-filter_complex", fc, "-map", "[v]", "-an", "-r", "25",
          "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", "-t", f"{dur:.3f}",
          "-progress", "pipe:1", "-nostats", str(out)], cancel, on_line)
    rep(1.0, "Đã ghép bối cảnh")
