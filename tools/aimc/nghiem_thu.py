"""Nghiệm thu AI MC với model Ditto THẬT trên máy (không phải worker giả).

Đầu vào (đều có quyền dùng): ảnh + giọng mẫu đi kèm mã nguồn Ditto (Apache-2.0, example/image.png + audio.wav) —
âm thanh đổi sang MP3 trước khi đưa vào như người dùng thật; ảnh bối cảnh tự tạo.
Chạy trên DỰ ÁN THỬ MỚI ở _acceptance/aimc/proj_<giờ> (không đụng dự án cũ). Kết quả: docs/ai-mc/acceptance.json.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from klacut import media as M  # noqa: E402
from klacut.aimc import env as E  # noqa: E402
from klacut.aimc import render as R  # noqa: E402
from klacut.aimc.backgrounds import render_preset  # noqa: E402
from klacut.aimc.store import AimcStore, add_character  # noqa: E402
from klacut.session import Session  # noqa: E402
from klacut.util import CREATE_NO_WINDOW, find_binary  # noqa: E402

OUT = ROOT / "docs" / "ai-mc"
FF = find_binary("ffmpeg")


def sh(*a):
    subprocess.run([FF, "-v", "error", "-y", *a], check=True, creationflags=CREATE_NO_WINDOW)


class VramWatch(threading.Thread):
    """Đo VRAM toàn GPU (nvidia-smi) mỗi 0,5 s — gồm cả tiến trình worker."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.base, self.stop_ev = 0, None, threading.Event()

    def read(self):
        o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, creationflags=CREATE_NO_WINDOW).stdout.strip().split(",")
        return int(o[0]), int(o[1])

    def run(self):
        self.base, self.total = self.read()
        while not self.stop_ev.wait(0.5):
            self.peak = max(self.peak, self.read()[0])


def probe_streams(p):
    o = subprocess.run([find_binary("ffprobe"), "-v", "error", "-count_frames", "-print_format", "json", "-show_streams",
                        "-show_format", str(p)], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW).stdout
    j = json.loads(o)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    a = next(s for s in j["streams"] if s["codec_type"] == "audio")
    return {"w": v["width"], "h": v["height"], "fps": v["avg_frame_rate"], "frames": int(v["nb_read_frames"]),
            "v_dur": float(v.get("duration") or 0), "a_dur": float(a.get("duration") or 0), "a_codec": a["codec_name"],
            "a_rate": a.get("sample_rate"), "file_dur": float(j["format"]["duration"])}


def frames_sheet(video, out_png, times):
    sel = "+".join(f"between(t\\,{t - 0.02:.2f}\\,{t + 0.02:.2f})" for t in times)
    sh("-i", str(video), "-vf", f"select='{sel}',scale=-2:360,tile={len(times)}x1", "-frames:v", "1", "-fps_mode", "vfr",
       str(out_png))


def main():
    st = E.status()
    assert st["ready"] and not st["test_double"], st
    src = E.model_dir() / "src"
    ex = next(src.glob("ditto-talkinghead-*")) / "example"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    work = ROOT / "_acceptance" / "aimc" / f"proj_{stamp}"
    inp = work.parent / f"inputs_{stamp}"
    inp.mkdir(parents=True)
    mp3 = inp / "mc_mau.mp3"
    sh("-i", str(ex / "audio.wav"), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3))
    mp3_long = inp / "mc_mau_dai.mp3"                       # ~4 lần -> kiểm tra âm thanh dài, không nhảy khung
    sh("-stream_loop", "3", "-i", str(ex / "audio.wav"), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_long))
    bg = inp / "boi_canh.jpg"
    sh("-i", str(render_preset("showroom", 1280, 720)), "-q:v", "2", str(bg))
    sess = Session.create(work, "Nghiệm thu AI MC", 1080, 1920, 30)
    store = AimcStore(sess.dir)
    ch = add_character(ex / "image.png", "MC mẫu Ditto", "Ảnh mẫu kèm mã nguồn Ditto (Apache-2.0)", True)
    store.set_character({"id": ch["id"], "name": ch["name"]})
    report = {"started": stamp, "engine": st, "runs": []}
    cases = [
        ("1_giu_nen_9x16_1080p_chuan", mp3, dict(bg_mode="keep", aspect="9:16", resolution="1080p", quality="standard")),
        ("2_boi_canh_anh_16x9_720p_chuan", mp3, dict(bg_mode="custom", aspect="16:9", resolution="720p",
                                                    quality="standard", char_scale=0.85, char_x=0.32, char_y=1.0)),
        ("3_am_thanh_dai_9x16_720p_nhanh", mp3_long, dict(bg_mode="preset", bg_preset="newsroom", aspect="9:16",
                                                         resolution="720p", quality="fast", char_scale=0.75)),
    ]
    for name, audio, settings in cases:
        store.set_audio(str(audio), M.probe(audio), consent=True)
        if settings["bg_mode"] == "custom":
            store.set_background(str(bg), "image")
        store.set_settings(**{**{"char_scale": 1.0, "char_x": 0.5, "char_y": 1.0}, **settings})
        vw = VramWatch()
        vw.start()
        steps = []
        t0 = time.time()
        try:
            rec = R.render(sess.dir, progress=lambda i, f, m: steps.append((round(time.time() - t0, 1), i, round(f, 2))))
            err = None
        except Exception as e:
            rec, err = None, f"{type(e).__name__}: {e}"
        vw.stop_ev.set()
        vw.join()
        run = {"case": name, "settings": settings, "audio_s": round(M.probe(audio)["duration"], 2), "error": err,
               "wall_s": round(time.time() - t0, 1), "vram_base_mb": vw.base, "vram_peak_mb": vw.peak,
               "vram_total_mb": getattr(vw, "total", None),
               "step_times": {R.STEPS[i]: next(t for t, j, f in steps if j == i) for i in range(len(R.STEPS))
                              if any(j == i for _, j, _ in steps)}}
        if rec:
            run["out"] = rec["out"]
            run["ditto"] = rec.get("ditto")
            run["probe"] = probe_streams(rec["out"])
            run["expected_frames"] = int(round(run["audio_s"] * 25))
            run["av_diff_ms"] = round(abs(run["probe"]["v_dur"] - run["probe"]["a_dur"]) * 1000)
            d = run["audio_s"]
            frames_sheet(rec["out"], OUT / f"acc_{name}.png", [0.3, d * 0.25, d * 0.5, d * 0.75, max(0.3, d - 0.4)])
        report["runs"].append(run)
        (OUT / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(run, ensure_ascii=False)[:1500], flush=True)
    # timeline: đưa 2 bản vào timeline, hoàn tác / làm lại, xuất thử
    ok = [r for r in report["runs"] if r.get("out")]
    tl = {}
    if ok:
        r1 = sess.execute("aimc_to_timeline", {"path": ok[0]["out"], "start": 0.0})
        r2 = sess.execute("aimc_to_timeline", {"path": ok[0]["out"], "start": 2.0})        # chồng -> track mới
        p = sess.load()
        tl["first"], tl["second"] = r1, r2
        tl["tracks"] = [(t["id"], t["kind"], len(t["clips"])) for t in p["tracks"]]
        tl["audio_clips"] = sum(len(t["clips"]) for t in p["tracks"] if t["kind"] == "audio")
        sess.undo()
        tl["after_undo_tracks"] = [(t["id"], len(t["clips"])) for t in sess.load()["tracks"]]
        sess.redo()
        tl["after_redo_tracks"] = [(t["id"], len(t["clips"])) for t in sess.load()["tracks"]]
        t0 = time.time()
        ex_out = sess.execute("export", {"out": "exports/nghiem_thu_ai_mc.mp4", "preset": "tiktok"})
        tl["export_s"] = round(time.time() - t0, 1)
        tl["export"] = probe_streams(sess.dir / "exports" / "nghiem_thu_ai_mc.mp4")
        tl["export_result"] = {k: ex_out.get(k) for k in ("encoder", "duration") if isinstance(ex_out, dict)}
    report["timeline"] = tl
    report["project"] = str(sess.dir)
    report["finished"] = time.strftime("%Y%m%d_%H%M%S")
    (OUT / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(tl, ensure_ascii=False)[:2000])
    return 0 if len(ok) == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
