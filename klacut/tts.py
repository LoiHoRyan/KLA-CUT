"""Tao giong doc (TTS). Co 2 cach: edge-tts (mien phi, can mang) hoac lenh ngoai tuy y (vd. VieNeu cuc bo)."""
from __future__ import annotations

import asyncio
import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .util import CREATE_NO_WINDOW, load_config


class EdgeSynthesisError(RuntimeError):
    """Microsoft Edge TTS không tạo được bản âm thanh đầy đủ."""


def synthesize(text: str, out_dir: Path, *, voice: str | None = None, provider: str | None = None,
               rate: str | None = None) -> Path:
    cfg = load_config()
    provider = provider or cfg.get("tts_provider", "edge")
    voice = voice or cfg.get("tts_voice", "vi-VN-HoaiMyNeural")
    out_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1(f"{provider}|{voice}|{rate}|{text}".encode("utf-8")).hexdigest()[:10]
    if provider == "edge":
        out = out_dir / f"tts_{h}.mp3"
        if out.is_file() and out.stat().st_size > 0:
            return out
        try:
            import edge_tts
            from aiohttp import ClientConnectionError
            from edge_tts.exceptions import EdgeTTSException, IncompleteAudio, NoAudioReceived
        except ImportError as e:
            raise RuntimeError("Chưa cài edge-tts. Chạy: pip install -U edge-tts") from e

        with TemporaryDirectory(prefix="edge-tts-", dir=out_dir) as temp:
            pending = Path(temp) / out.name

            async def save_complete():
                for attempt in range(2):
                    try:
                        await edge_tts.Communicate(text, voice, rate=rate or "+0%", receive_timeout=15).save(str(pending))
                        if pending.is_file() and pending.stat().st_size > 0:
                            return
                        raise NoAudioReceived("Edge TTS trả file rỗng")
                    except (IncompleteAudio, NoAudioReceived, ClientConnectionError, TimeoutError, ConnectionError):
                        if attempt:
                            raise
                        pending.unlink(missing_ok=True)
                        await asyncio.sleep(0.6)

            try:
                asyncio.run(save_complete())
            except (EdgeTTSException, TimeoutError, ConnectionError) as e:
                raise EdgeSynthesisError(f"Microsoft Edge TTS chưa trả đủ âm thanh cho giọng {voice} sau khi thử lại.") from e
            except ClientConnectionError as e:
                raise EdgeSynthesisError(f"KLACUT không kết nối được với Microsoft Edge TTS cho giọng {voice}.") from e
            pending.replace(out)
        return out
    if provider == "command":
        tmpl = cfg.get("tts_command") or ""
        if not tmpl:
            raise RuntimeError('Chua dat "tts_command" trong ~/.klacut/config.json. Mau: '
                               '"python vieneu_cli.py --text-file {text_file} --voice {voice} --out {out}"')
        out = out_dir / f"tts_{h}.wav"
        if out.exists():
            return out
        tf = out_dir / f"tts_{h}.txt"
        tf.write_text(text, encoding="utf-8")
        cmd = tmpl.format(text_file=str(tf), out=str(out), voice=voice, rate=rate or "")
        p = subprocess.run(cmd, shell=True, capture_output=True, creationflags=CREATE_NO_WINDOW)
        if p.returncode != 0 or not out.exists():
            raise RuntimeError("Lenh TTS that bai: " + p.stderr.decode("utf-8", "replace")[-800:])
        return out
    raise RuntimeError(f"TTS provider không hỗ trợ: {provider} (dùng 'edge' hoặc 'command')")
