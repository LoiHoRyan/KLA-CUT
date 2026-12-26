"""Chạy worker tools/voicetrain/zt_dub_worker.py cho lồng tiếng (Phase 3A): giọng của tôi (LoRA / clone hồ sơ) và
giọng cũ khi bật từ điển phát âm cho mọi giọng. Cùng giao thức sự kiện với tts_worker.py."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from ...util import home_dir
from . import my_voice as MV
from . import tts_env

ROOT = Path(__file__).resolve().parents[3]
WORKER = ROOT / "tools" / "voicetrain" / "zt_dub_worker.py"
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Độ dài bản LoRA so với dự kiến (âm tiết ÷ 4,2 âm tiết/s — tốc độ đo được của LoRA 120 kể cả ngắt nghỉ): ngoài 0,6–1,35
# là dấu hiệu lặp / lẫn tiếng / mất lời (đo trên video Comfort: câu l003, l004 lần lỗi có tỉ lệ 1,42–1,45).
LORA_RETRY = {"max": 2, "syl_s": 4.2, "lo": 0.6, "hi": 1.35}


def env_python(route: str) -> Path:
    o = os.environ.get("KLACUT_MYVOICE_PYTHON")               # CHỈ dùng cho kiểm thử (worker giả có nhãn)
    if o:
        return Path(o)
    name = "voicetrain" if route == "gpu" else "vieneu"
    d = home_dir() / "envs" / name
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_script() -> Path:
    o = os.environ.get("KLACUT_MYVOICE_WORKER")
    return Path(o) if o else WORKER


def voice_spec(voice: str | None, ref_audio: str | None) -> dict:
    k = MV.kind(voice)
    if ref_audio:
        return {"kind": "ref", "ref_audio": ref_audio}
    if k in ("lora", "myclone"):
        st = MV.check_voice(voice)
        from ...voicestudio import store as VS
        vp = VS.VoiceProfile.open(st["profile"])
        spec = {"kind": k, "training_dir": str(vp.dir / "training"), "profile_id": vp.id}
        if k == "lora":
            spec.update(adapter=st["adapter"], adapter_sha256=st["adapter_sha256"])
        return spec
    if not voice:
        voice = tts_env.status().get("default_voice") or (tts_env.voices() or [{}])[0].get("id")
    return {"kind": "preset", "name": voice}


def request(first: dict, items: list[dict], dub: dict) -> dict:
    voice = first.get("voice")
    k = MV.kind(voice)
    lex = MV.lexicon_info()
    return {"voice": voice_spec(voice, first.get("ref_audio")),
            "lexicon": lex["path"] if MV.lexicon_applies(voice) else None, "lexicon_version": lex["version"],
            "trim": k == "lora", "temperature": 0.8,
            "max_chars": MV.settings()["lora_max_chars"] if k == "lora" else 256,
            # hạt giống mới mỗi lần tạo (bấm "tạo lại" ra bản khác); LoRA: bản dài/ngắn bất thường -> tự tạo lại tối đa 2 lần
            "seed": int(time.time() * 1000) % 1_000_000,
            "retry": LORA_RETRY if k == "lora" else None,
            "items": [{"id": t["id"], "text": t["text"], "out": t["out"]} for t in items]}


def popen(route: str, request_path: Path) -> subprocess.Popen:
    env = tts_env.worker_env()
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["KLACUT_HOME"] = str(home_dir())
    return subprocess.Popen([str(env_python(route)), "-X", "utf8", str(worker_script()), str(request_path)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env,
                            cwd=str(worker_script().parent), creationflags=_NOWIN, text=True, encoding="utf-8",
                            errors="replace")
