"""Lệnh KLACUT Voice V2 – Fine-tune (VoxCPM2 + LoRA, chạy trên máy phụ qua AI Render Server). Module độc lập:
chỉ lệnh 'voice_v2_add' sửa project.json (qua Session.execute -> Hoàn tác / Làm lại được). Không đụng TTS cũ, LoRA 120,
AI MC, AI Remake."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import project as P
from .commands import I, N, S, Ctx, _add_clip, command

EPS = 1e-3


def _free(track: dict, a: float, b: float) -> bool:
    return all(P.clip_end(c) <= a + EPS or c["start"] >= b - EPS for c in track["clips"])


def pick_audio_track(ctx: Ctx, start: float, end: float, track: str | None = None, name: str = "Giọng đọc") -> dict:
    """Track audio cho giọng: track chỉ định, hoặc track audio đầu tiên (không khóa) còn trống đúng khoảng [start, end],
    không có thì tạo track mới. Dùng chung cho Voice V2 và TTS chung (không đè clip có sẵn)."""
    if track:
        return P.get_track(ctx.p, track)
    # 24/11: giọng -> track GIỌNG ĐỌC còn trống [start, end] (không còn lấy track audio đầu tiên = âm thanh gốc)
    return P.audio_track(ctx.p, "voice", float(start), float(end))


@command("render_server_mode",
         "Máy chạy AI Render Server cho KLACUT Voice V2/V3/V4: 'local' (máy này, 127.0.0.1) hoặc 'remote' (máy phụ "
         "trong LAN). Không truyền mode = chỉ xem. Chỉ đổi khóa render_server_mode; URL / token hai bên giữ nguyên.",
         {"mode": S("local | remote (bỏ trống = xem)")}, [], "query")
def render_server_mode(ctx: Ctx, mode=None):
    from . import voice_v2 as V2
    st = V2.set_mode(mode) if mode else V2.settings()
    return {"mode": st["mode"], "mode_name": st["mode_name"], "url": st["url"],
            "local_url": st["local"]["url"], "remote_url": st["remote"]["url"],
            "token_file_exists": st["token_file"].is_file()}


@command("voice_v2_status", "KLACUT Voice V2 – Fine-tune: tình trạng AI Render Server / engine (máy này hoặc máy phụ).", {}, [],
         "query")
def voice_v2_status(ctx: Ctx):
    from . import voice_v2 as V2
    return V2.status()


@command("voice_v2_add",
         "KLACUT Voice V2 – Fine-tune: tạo giọng (AI Render Server) cho lời thoại rồi đặt lên track audio tại 'start' (giây). "
         "Có 'file' (bản đã nghe thử, cùng lời + seed) thì dùng lại, không tạo lại. Chọn track audio đầu tiên còn trống "
         "đúng khoảng đó, không có thì tạo track mới. role=voice (nhạc nền tự hạ). Hoàn tác được.",
         {"text": S("lời thoại"), "seed": I("seed (giữ nguyên = cùng bản đã nghe thử)"), "start": N("giây trên timeline"),
          "track": S("track audio (tùy chọn)"), "volume": N("âm lượng, mặc định 1"),
          "file": S("WAV đã tạo trước (zv2_*.wav) — tùy chọn")}, ["text"])
def voice_v2_add(ctx: Ctx, text, seed=None, start=None, track=None, volume=1.0, file=None):
    from . import voice_v2 as V2
    from .commands_vlog import _import_path
    folder = ctx.sess.assets / "voice_v2"
    folder.mkdir(parents=True, exist_ok=True)
    if file:
        src = Path(file)
        side = src.with_suffix(".json")
        if not src.is_file() or not side.is_file():
            raise FileNotFoundError(f"Không thấy bản đã tạo: {src}")
        meta = json.loads(side.read_text(encoding="utf-8"))
        if meta.get("text") != text.strip() or (seed is not None and int(seed) != meta.get("seed")):
            raise RuntimeError("Bản đã tạo không khớp lời thoại / seed — bấm Tạo giọng lại")
        dst = folder / src.name
        if src.resolve() != dst.resolve():
            if not dst.exists():
                shutil.copy2(src, dst)
                shutil.copy2(side, dst.with_suffix(".json"))
        wav = dst
    else:
        r = V2.synthesize(text, folder, seed=seed)
        wav, meta = r["path"], r["meta"]
    start = max(0.0, float(start or 0.0))
    mid = _import_path(ctx, wav)
    m = ctx.p["media"][mid]
    m["name"] = "KLACUT V2: " + text.strip()[:30]
    m["voice_v2"] = {k: meta.get(k) for k in ("engine", "name", "text", "text_tts", "seed", "sha256",
                                              "lexicon_version", "trim", "created")}
    end = start + float(m["duration"])
    tr = pick_audio_track(ctx, start, end, track, "KLACUT Voice V2")
    c = _add_clip(ctx, mid, track=tr["id"], start=start, role="voice", mute=False, volume=float(volume or 1.0),
                  name=m["name"])
    ctx.label = f"KLACUT Voice V2 {c['id']} ({tr['id']} @ {start:.2f}s)"
    return {"media": mid, "clip": c["id"], "track": tr["id"], "start": round(start, 3), "end": round(end, 3),
            "seed": meta.get("seed"), "file": str(wav)}
