"""Lồng tiếng trên máy (Phase 3a): tạo giọng VieNeu-TTS (môi trường riêng, CPU, offline) + trộn âm / dựng bản xem trước.

Không gọi cloud. Không dùng GPU (VieNeu bản ONNX chạy CPU; FFmpeg chép nguyên hình) -> không tranh VRAM với job khác.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from .base import AIProviderAdapter, Cap, JobContext, ProviderError, ProviderInfo


def _duration(path: str) -> float | None:
    import subprocess
    from ...util import find_binary
    try:
        out = subprocess.run([find_binary("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", path], capture_output=True, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        return round(float(out), 3)
    except Exception:
        return None


def _rp_dir(ctx: JobContext) -> Path:
    return Path(ctx.out_dir).parents[1]


class LocalVieNeuTTS(AIProviderAdapter):
    info = ProviderInfo("local_tts_vieneu", "Giọng đọc AI trên máy (VieNeu-TTS v3 Turbo)", "local", "3.8.3",
                        [Cap.TTS], is_ai=True, needs_gpu=False, phase=3,
                        description="Tạo giọng tiếng Việt 48 kHz bằng VieNeu-TTS (Apache-2.0), chạy CPU, offline. "
                                    "Clone giọng chỉ khi có đồng ý giọng nói hợp lệ.")

    def detect(self) -> dict:
        from ..dubbing import tts_env
        st = tts_env.status()
        return {"available": bool(st["ready"]), "reason": st.get("reason", ""), "test_double": st.get("test_double")}

    def execute(self, job: dict, ctx: JobContext) -> dict:
        from ..dubbing import glossary as G
        from ..dubbing import my_voice as MV
        from ..dubbing import script as S
        from ..dubbing import tts_env
        dub = ctx.data.get("dub") or {}
        lines = dub.get("lines") or []
        if not lines:
            raise ProviderError("invalid_input", "Chưa có kịch bản lồng tiếng (bấm 'Lấy lời từ phân tích')")
        ids = set(ctx.params.get("ids") or [])
        force = bool(ctx.params.get("force"))
        entries = G.load()
        base_engine = tts_env.ENGINE["id"]
        prec = dub.get("precision", "fp32")
        takes_dir = _rp_dir(ctx) / "dub" / "takes"
        takes_dir.mkdir(parents=True, exist_ok=True)
        todo, takes, reused = [], {}, 0
        for ln in lines:
            if ln.get("mode", "dub") != "dub" or not ln["text"].strip():
                continue
            if ids and ln["id"] not in ids:
                continue
            voice, _ = S.effective(ln, dub)
            ref = S.ref_for(voice, dub)
            if voice and voice.startswith("clone:") and not ref:
                raise ProviderError("invalid_input", f"Câu {ln['id']}: không còn mẫu giọng {voice}")
            if MV.is_mine(voice):                      # giọng của tôi: phải được duyệt + hồ sơ / adapter còn hợp lệ
                try:
                    MV.check_voice(voice)
                except MV.MyVoiceError as e:
                    raise ProviderError("not_enabled", f"Câu {ln['id']}: {e}")
            engine = S.engine_for(base_engine, voice)
            ttxt = S.tts_text(ln, entries)
            key = S.take_key(ttxt, voice or "", (ref or {}).get("sha256"), engine, prec)
            cur = ln.get("take") or {}
            if not force and cur.get("key") == key and cur.get("path") and Path(cur["path"]).exists():
                takes[ln["id"]] = {**cur, "text": ln["text"], "voice": voice, "tts_text": ttxt, "key": key}
                reused += 1                              # giữ ĐÚNG bản người dùng đang dùng / đã chốt (kể cả bản chọn lại)
                continue
            if not force:                                # dùng lại bản đã tạo (file KHÔNG bao giờ bị ghi đè)
                old = sorted((m for m in takes_dir.glob(f"{key}*.json") if m.with_suffix(".wav").exists()),
                             key=lambda m: m.stat().st_mtime)
                if old:
                    rec = json.loads(old[-1].read_text(encoding="utf-8"))
                    takes[ln["id"]] = {**rec, "text": ln["text"], "voice": voice, "tts_text": ttxt, "key": key,
                                       "path": str(old[-1].with_suffix(".wav"))}
                    reused += 1
                    continue
            out = takes_dir / f"{key}_{uuid.uuid4().hex[:6]}.wav"     # tên riêng mỗi lần tạo
            base = {"key": key, "voice": voice, "text": ln["text"], "tts_text": ttxt, "path": str(out), "engine": engine}
            todo.append({"id": ln["id"], "text": ttxt, "voice": None if ref else voice,
                         "ref_audio": ref["path"] if ref else None, "out": str(out), "_base": base,
                         "_route": _route(voice, MV)})
        stats = {"requested": len(todo) + reused, "reused": reused, "generated": 0, "errors": [], "routes": {}}
        t_all = time.time()
        for route in ("old", "cpu", "gpu"):              # chạy lần lượt từng nhóm (mỗi nhóm 1 tiến trình)
            group = [t for t in todo if t["_route"] == route]
            if not group:
                continue
            if route == "old":                           # ĐƯỜNG CŨ — y nguyên như trước Phase 3A
                req = Path(ctx.out_dir) / "tts_request.json"
                req.write_text(json.dumps({"precision": prec, "items": [
                    {k: v for k, v in t.items() if not k.startswith("_")} for t in group]}, ensure_ascii=False,
                    indent=1), encoding="utf-8")
                self._run_group(tts_env.popen_synth(req), group, takes, stats, ctx, route, prec)
                continue
            from ..dubbing import my_voice_worker as W
            for vkey, sub in _by_voice(group):
                lock = None
                if route == "gpu":
                    lock = _gpu_lock(job, ctx)
                try:
                    reqf = Path(ctx.out_dir) / f"tts_request_{route}_{len(stats['routes'])}.json"
                    reqf.write_text(json.dumps(W.request(sub[0], sub, dub), ensure_ascii=False, indent=1),
                                    encoding="utf-8")
                    self._run_group(W.popen(route, reqf), sub, takes, stats, ctx, route, prec)
                finally:
                    if lock:
                        lock.release()
        if todo:
            stats["seconds"] = round(time.time() - t_all, 2)
            gen = [t for i, t in takes.items() if i in {x["id"] for x in todo}]
            audio_s = sum(t["duration"] for t in gen)
            stats["audio_seconds"] = round(audio_s, 2)
            stats["rtf"] = round(stats["seconds"] / audio_s, 3) if audio_s else None
        if stats["errors"] and not takes:
            raise ProviderError("internal", "Không tạo được câu nào: " + "; ".join(e["msg"] for e in stats["errors"][:3]))
        rep = Path(ctx.out_dir) / "tts_report.json"
        rep.write_text(json.dumps({"stats": stats, "takes": takes, "engine": tts_env.ENGINE,
                                   "my_voice": MV.settings() | {"history": None}}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tag = "WORKER GIẢ (kiểm thử) — " if tts_env.is_test_double() else ""
        note = (f"{tag}Giọng AI trên máy: {stats['generated']} câu mới, {reused} câu dùng lại"
                + (f", {len(stats['errors'])} lỗi" if stats["errors"] else "")
                + (f" · {stats.get('audio_seconds')}s âm thanh / {stats.get('seconds')}s (RTF {stats.get('rtf')})"
                   if stats["generated"] else "")
                + (f" · RAM đỉnh {stats['peak_rss_mb']} MB" if stats.get("peak_rss_mb") else "")
                + ("".join(f" · {ROUTE_LABELS[r]}: {n} câu" for r, n in stats["routes"].items() if r != "old")))
        return {"outputs": [{"path": str(rep), "kind": "analysis", "label": "Kết quả tạo giọng"}],
                "dub_takes": takes, "notes": note}

    def _run_group(self, p, group: list[dict], takes: dict, stats: dict, ctx: JobContext, route: str, prec: str):
        from ..dubbing import tts_env
        by_id = {t["id"]: t for t in group}
        stats["routes"][route] = stats["routes"].get(route, 0) + len(group)
        try:
            for raw in p.stdout:
                if ctx._cancelled():
                    raise ProviderError("cancelled", "Người dùng đã hủy")
                raw = raw.strip()
                if not raw.startswith("{"):
                    continue
                ev = json.loads(raw)
                if ev.get("event") == "ready":
                    stats["load_seconds"], stats["backend"] = ev.get("load_seconds"), ev.get("backend")
                    ctx.report(0.05, f"Đã mở {ROUTE_LABELS[route]} ({ev.get('load_seconds')}s)")
                elif ev.get("event") == "done":
                    b = by_id[ev["id"]]["_base"]
                    rec = {**b, "duration": ev["duration"], "sr": ev.get("sr"), "seconds": ev.get("seconds"),
                           "rtf": ev.get("rtf"), "engine": b.get("engine", tts_env.ENGINE["id"]), "precision": prec,
                           "test_double": tts_env.is_test_double(), "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
                    for k in ("trim", "lexicon_hits", "seed", "duration_ratio", "attempts", "tries"):
                        if ev.get(k) is not None:
                            rec[k] = ev[k]
                    Path(b["path"]).with_suffix(".json").write_text(json.dumps(rec, ensure_ascii=False), "utf-8")
                    takes[ev["id"]] = rec
                    stats["generated"] += 1
                    ctx.report(0.05 + 0.95 * ev["i"] / ev["n"], f"Đã tạo {ev['i']}/{ev['n']} câu ({ROUTE_LABELS[route]})")
                elif ev.get("event") == "summary":
                    stats["peak_rss_mb"] = max(stats.get("peak_rss_mb") or 0, ev.get("peak_rss_mb") or 0) or None
                    if ev.get("peak_vram_gb") is not None:
                        stats["peak_vram_gb"] = ev.get("peak_vram_gb")
                    if ev.get("retried") is not None:
                        stats["retried"] = stats.get("retried", 0) + ev["retried"]
                    if ev.get("trimmed_files") is not None:
                        stats["trimmed_files"] = stats.get("trimmed_files", 0) + ev["trimmed_files"]
                elif ev.get("event") == "error":
                    if ev.get("fatal"):
                        raise ProviderError("not_enabled", ev.get("msg", "Bộ tạo giọng lỗi"))
                    stats["errors"].append({"id": ev.get("id"), "msg": ev.get("msg")})
            p.wait()
            err_tail = p.stderr.read()[-1500:]
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            for f in (p.stdout, p.stderr):
                try:
                    f.close()
                except Exception:
                    pass
        if not any(t in takes for t in by_id) and not stats["errors"] and p.returncode not in (0, None):
            raise ProviderError("internal", f"Worker TTS thoát mã {p.returncode}: {err_tail}")


ROUTE_LABELS = {"old": "VieNeu-TTS (CPU)", "cpu": "VieNeu-TTS + từ điển (CPU)", "gpu": "giọng LoRA của tôi (GPU)"}


def _route(voice: str | None, MV) -> str:
    """old = đường cũ y nguyên; cpu = qua từ điển / clone hồ sơ (ONNX CPU); gpu = LoRA (PyTorch GPU)."""
    k = MV.kind(voice)
    if k == "lora":
        return "gpu"
    if k == "myclone" or MV.lexicon_applies(voice):
        return "cpu"
    return "old"


def _by_voice(group: list[dict]) -> list[tuple[str, list[dict]]]:
    out: dict[str, list[dict]] = {}
    for t in group:
        out.setdefault(f"{t['voice']}|{t['ref_audio']}", []).append(t)
    return list(out.items())


def _gpu_lock(job: dict, ctx: JobContext, wait_s: float = 600.0):
    """Giữ khóa GPU chung (~/.klacut/locks/gpu.lock) suốt lúc tạo giọng LoRA; GPU bận thì chờ (có thể hủy)."""
    from ..jobs import GpuLock
    from .. import sysinfo
    lock = GpuLock(f"dub_tts_lora:{job.get('id')}")
    t0 = time.time()
    while not lock.acquire():
        if ctx._cancelled():
            raise ProviderError("cancelled", "Người dùng đã hủy")
        if time.time() - t0 > wait_s:
            raise ProviderError("oom", f"GPU bận quá {wait_s:.0f}s ({(lock.holder() or {}).get('owner')}) — thử lại sau")
        ctx.report(0.01, f"Chờ GPU rảnh ({(lock.holder() or {}).get('owner', '?')})")
        time.sleep(2)
    g = sysinfo.gpu_info()
    if g is not None and g["free_mb"] < 1500:
        lock.release()
        raise ProviderError("oom", f"VRAM trống {g['free_mb']} MB < 1500 MB cho giọng LoRA — đóng ứng dụng dùng GPU rồi thử lại")
    return lock


class LocalDubMix(AIProviderAdapter):
    info = ProviderInfo("local_dub_mix", "Trộn lồng tiếng + bản xem trước (trên máy)", "local", "1.0",
                        [Cap.MIX], is_ai=True, needs_gpu=False, phase=3,
                        description="Giảm/tắt cả tiếng gốc (giọng + nhạc, chưa tách giọng) ở đoạn có lời, đặt giọng mới "
                                    "đúng thời điểm, chuẩn hóa -14 LUFS, chép nguyên hình. Bản có giọng AI -> gắn nhãn AI.")

    def execute(self, job: dict, ctx: JobContext) -> dict:
        from ..dubbing import glossary as G
        from ..dubbing import mix as M
        from ..dubbing import script as S
        from ..dubbing import tts_env
        from .local import _ffmpeg
        src = (ctx.data.get("source") or {}).get("path")
        if not src or not Path(src).exists():
            raise ProviderError("invalid_input", "Chưa có video nguồn")
        info = ((ctx.data.get("source") or {}).get("check") or {}).get("info") or {}
        dur = float(info.get("duration") or 0)
        dub = ctx.data.get("dub") or {}
        lines = [ln for ln in dub.get("lines", []) if ln.get("mode", "dub") == "dub" and ln["text"].strip()]
        if not lines:
            raise ProviderError("invalid_input", "Không có câu nào để lồng tiếng")
        entries = G.load()
        from ..dubbing import my_voice as MV          # giọng của tôi chỉ được trộn vào video khi đã duyệt
        for ln in lines:
            v, _ = S.effective(ln, dub)
            if MV.is_mine(v):
                try:
                    MV.check_voice(v)
                except MV.MyVoiceError as e:
                    raise ProviderError("not_enabled", f"Câu {ln['id']}: {e} — chọn lại giọng cũ để dựng")
        missing = [ln["id"] for ln in lines if S.stale(ln, dub, entries, tts_env.ENGINE["id"])
                   or not Path((ln.get("take") or {}).get("path", "")).exists()]
        if missing:
            raise ProviderError("invalid_input", f"{len(missing)} câu chưa tạo giọng hoặc đã sửa sau khi tạo "
                                                 f"({', '.join(missing[:6])}…) — bấm 'Tạo giọng' trước")
        bad = []
        for ln in lines:                               # file giọng phải đúng như lúc tạo (không bị thay/ghi đè)
            real = _duration(ln["take"]["path"])
            if real is None or abs(real - float(ln["take"]["duration"])) > 0.05:
                bad.append(f"{ln['id']} ({real}s ≠ {ln['take']['duration']}s)")
        if bad:
            raise ProviderError("invalid_input", "File giọng không khớp lúc tạo: " + ", ".join(bad[:4])
                                + " — bấm 'Tạo giọng' (bỏ qua bộ đệm) để tạo lại")
        placed, fit_rows = [], []
        for ln in lines:
            ft = S.fit(ln, dub)
            placed.append({"id": ln["id"], "path": ln["take"]["path"], **ft})
            fit_rows.append({"id": ln["id"], "scene": ln["scene"], "text": ln["text"], **ft})
        allow_long = bool(ctx.params.get("allow_long"))
        long_ids = [r for r in fit_rows if r["status"] == "long" and not allow_long
                    and not next((x for x in lines if x["id"] == r["id"]), {}).get("long_ok")]
        if long_ids:                                   # KHÔNG tự xử lý câu dài: người dùng chọn cách làm
            raise ProviderError("invalid_input", "Câu dài hơn cảnh: " + "; ".join(
                f"{r['id']} thừa {r['overflow']:.2f}s" for r in long_ids[:6])
                + " — chọn cho từng câu: sửa lời ngắn lại / tăng tốc câu cho vừa / cho phép tràn (giữ đủ lời) / "
                  "giữ lời gốc. Không tự cắt lời.")
        cut = [f"{p['id']} ({p['place'] + p['out_duration'] - dur:.2f}s)" for p in placed
               if dur and p["place"] + p["out_duration"] > dur + 0.05]
        if cut:                                        # KHÔNG tự cắt lời ở cuối video
            raise ProviderError("invalid_input", "Câu vượt quá cuối video, dựng sẽ mất lời: " + ", ".join(cut)
                                + " — rút gọn câu hoặc tăng tốc độ câu đó (không tự cắt lời)")
        span = {p["id"]: p for p in placed}            # vùng giảm tiếng gốc phủ cả phần mượn khoảng lặng / đọc sớm
        regions = M.duck_regions([{**ln, "start": min(ln["start"], span[ln["id"]]["place"]),
                                   "end": max(ln["end"], span[ln["id"]]["place"] + span[ln["id"]]["out_duration"])}
                                  for ln in lines], dur)
        bg = dub.get("background", "duck")
        args = (len(placed), placed, regions, bg, float(dub.get("duck_db", -20)), bool(info.get("has_audio", True)),
                dur, float(dub.get("voice_gain_db", 0.0)))
        ctx.report(0.01, "Đo độ to (lượt 1)")
        fc1, _, _ = M.build_filter(*args, loudnorm=M.LOUD + ":print_format=json")
        try:
            meas = M.measure_loudness(src, [p["path"] for p in placed], fc1)
            ln = M.loudnorm_second_pass(meas)
        except Exception as e:                         # không đo được -> chuẩn hóa 1 lượt, ghi rõ
            meas, ln = {"error": str(e)[:300]}, M.LOUD
        ctx.check_cancel()
        fc, mix_l, voice_l = M.build_filter(*args, loudnorm=ln)
        ext = ".mp4" if Path(src).suffix.lower() in (".mp4", ".m4v", ".mov") else ".mkv"
        out_dir = Path(ctx.out_dir)
        (out_dir / "filter.txt").write_text(fc, encoding="utf-8")
        ctx.report(0.02, f"Trộn {len(placed)} câu")
        _ffmpeg(M.ffmpeg_args(src, [p["path"] for p in placed], fc, mix_l, voice_l, out_dir, ext), ctx, dur)
        video = out_dir / f"dub_preview{ext}"
        long_ = [r for r in fit_rows if r["status"] == "long"]
        rep = {"signature": S.mix_signature(placed, dub),
               "takes": {p["id"]: p["path"] for p in placed},
               "confirmed_all": all(S.is_confirmed(ln, False) for ln in lines),
               "unconfirmed": [ln["id"] for ln in lines if not S.is_confirmed(ln, False)],
               "lines": fit_rows, "regions": regions, "background": bg, "duck_db": dub.get("duck_db", -20),
               "loudness_target_lufs": -14, "loudness_pass1": meas, "video_copied": True, "test_double": tts_env.is_test_double(),
               "warnings": [f"{r['id']}: {r['note']}" for r in fit_rows if r["note"]]}
        (out_dir / "dub_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        tag = "WORKER GIẢ (kiểm thử) — " if tts_env.is_test_double() else ""
        note = (f"{tag}Bản lồng tiếng: {len(placed)} câu · giọng gốc: {S.BACKGROUNDS.get(bg, bg)}"
                + (f" · ⚠ {len(long_)} câu dài hơn cảnh (đã cho tràn, giữ đủ lời)" if long_ else " · mọi câu vừa thời lượng")
                + ("" if rep["confirmed_all"] else f" · {len(rep['unconfirmed'])} câu chưa chốt (chỉ xem trước, chưa xuất được)"))
        return {"outputs": [{"path": str(video), "kind": "video", "label": "Bản xem trước lồng tiếng"},
                            {"path": str(out_dir / "dub_mix.wav"), "kind": "audio", "label": "Âm thanh đã trộn"},
                            {"path": str(out_dir / "dub_report.json"), "kind": "analysis", "label": "Báo cáo căn thời lượng"}],
                "notes": note}
