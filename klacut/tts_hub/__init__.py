"""TTS chung của KLACUT: một chỗ chọn engine / giọng -> tạo -> nghe -> chọn bản tốt -> đưa vào Timeline.

KHÔNG có logic tạo giọng riêng: mỗi engine gọi lại đúng bộ tạo giọng đã nghiệm thu
  - voice_v2   : klacut.voice_v2.synthesize (AI Render Server máy phụ hoặc máy này, LoRA bước 126, từ điển, cắt lặng)  [mặc định]
  - voice_v3   : klacut.voice_v3.synthesize (cùng máy phụ + LoRA 126, câu tham chiếu diễn cảm chọn theo từng câu)
  - voice_v4   : klacut.voice_v4.synthesize (cùng máy phụ + LoRA 126, 5 kiểu giọng đã nghe mù, chọn theo từng câu)
  - lora120    : bộ tạo giọng Lồng tiếng của AI Remake (LocalVieNeuTTS -> worker LoRA 120, cần công tắc "Giọng của tôi")
  - elevenlabs : ElevenLabs API chính thức (cloud, tính phí, cần xác nhận)
Bản đã tạo lưu trong dự án: assets/tts/ + meta.tts.takes (engine, giọng, tham số, lời, đường dẫn) — không lưu API key.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from ..util import home_dir

DEFAULT_ENGINE = "voice_v2"


def default_engine() -> str:
    """Giọng mặc định: nguồn 'Tạo giọng đọc' người dùng chọn ở AI & Chi phí (nếu là engine có thật), không thì V2."""
    try:
        from ..ai_hub.router import default_for
        eid = default_for("tts")
    except Exception:                         # cấu hình hỏng -> giữ mặc định cũ
        eid = None
    return eid if eid in ENGINES else DEFAULT_ENGINE
STATES = {"ready": "Sẵn sàng", "not_connected": "Chưa kết nối", "loading": "Đang tải", "error": "Lỗi"}


class TTSError(RuntimeError):
    pass


# ------------------------------------------------------------------ tiện ích
def split_sentences(text: str) -> list[str]:
    """Chia câu theo dấu kết câu và xuống dòng (giữ nguyên chữ)."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"(?<=[.!?…])\s+", line)
        out += [p.strip() for p in parts if p.strip()]
    return out


def sha256(p: str | Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def request_key(engine: str, text: str, voice: str | None, params: dict | None) -> str:
    p = {k: v for k, v in (params or {}).items() if k not in ("confirm_paid", "regen")}
    return hashlib.sha1(json.dumps([engine, text.strip(), voice, p], sort_keys=True, ensure_ascii=False)
                        .encode("utf-8")).hexdigest()[:16]


def duration(path: str | Path) -> float | None:
    from ..media import probe
    try:
        return round(float(probe(str(path))["duration"]), 3)
    except Exception:
        return None


def _trim_module():
    """Bộ cắt lặng đã nghiệm thu của Voice V2 (ai_render_server/engines/trim.py) — dùng chung, không chép."""
    f = Path(__file__).resolve().parents[2] / "ai_render_server" / "engines" / "trim.py"
    if not f.is_file():
        return None
    spec = importlib.util.spec_from_file_location("klacut_shared_trim", f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def to_wav_trimmed(src: Path, dst: Path, trim: bool = True) -> dict:
    """Giải mã (FFmpeg, giữ nguyên tốc độ / cao độ) -> WAV PCM16; cắt lặng đầu/cuối có chừa đệm nếu bật."""
    import numpy as np
    from ..util import find_binary
    r = subprocess.run([find_binary("ffmpeg"), "-v", "error", "-i", str(src), "-ac", "1", "-ar", "48000", "-f", "f32le",
                        "-"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise TTSError("Không giải mã được âm thanh: " + r.stderr.decode("utf-8", "replace")[-300:])
    x = np.frombuffer(r.stdout, dtype=np.float32).copy()
    info = {"trimmed": False, "reason": "tắt"}
    if trim:
        tm = _trim_module()
        if tm is None:
            info = {"trimmed": False, "reason": "không có bộ cắt lặng"}
        else:
            x, info = tm.trim_silence(x, 48000)
    import wave
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    tmp = dst.with_suffix(".part")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm)
    tmp.replace(dst)
    return info


# ------------------------------------------------------------------ engine
class Engine:
    id = ""
    name = ""
    where = "local"             # local | cloud
    paid = False

    def status(self) -> dict:
        raise NotImplementedError

    def voices(self) -> list[dict]:
        return []

    def models(self) -> list[dict]:
        return []

    def synthesize(self, text: str, out_dir: Path, voice: str | None, params: dict, progress=None,
                   cancelled=None) -> dict:
        raise NotImplementedError


def _gpu_slot(eid: str, progress=None, cancelled=None):
    """Hàng đợi GPU của KLACUT cho giọng chạy trên AI Render Server MÁY NÀY (máy phụ: không cần)."""
    import contextlib
    try:
        from .. import voice_v2 as V2
        if V2.settings().get("mode") != "local":
            return contextlib.nullcontext()
    except Exception as e:                             # cấu hình hỏng: vẫn tạo giọng như cũ
        print(f"[tts_hub] không đọc được cấu hình máy render: {e}", file=sys.stderr)
        return contextlib.nullcontext()
    from .. import gpu_guard as G
    from ..quickedit.script import _tts_need
    return G.slot("tts", need_mb=_tts_need(eid), progress=progress, cancel=cancelled)


def _render_where() -> str:
    """Nơi chạy AI Render Server theo cấu hình (máy này / máy phụ) — nhãn thật, không ghi cứng."""
    from .. import voice_v2 as V2
    try:
        return V2.where()
    except Exception as e:                 # cấu hình hỏng: vẫn hiện nhãn, báo lỗi ra stderr
        import sys
        print(f"[tts_hub] không đọc được cấu hình máy render: {e}", file=sys.stderr)
        return "máy render"


class VoiceV2Engine(Engine):
    id, name = "voice_v2", "KLACUT Voice V2 – Fine-tune (mặc định)"
    where = property(lambda self: _render_where())      # máy này / máy phụ theo cấu hình

    def status(self) -> dict:
        from .. import voice_v2 as V2
        st = V2.status()
        if st.get("ok"):
            eng = (st["health"].get("tts_engine") or {})
            return {"state": "ready", "detail": f"{_render_where().capitalize()} sẵn sàng · tham chiếu {eng.get('ref')} · "
                                                f"model {'đã nạp' if eng.get('running') else 'tự nạp khi tạo (~15s)'}"}
        err = str(st.get("error") or "")
        return {"state": "not_connected" if ("token" in err or "kết nối" in err or "timed out" in err
                                             or "refused" in err.lower() or "Errno" in err) else "error",
                "detail": err[:200]}

    def voices(self) -> list[dict]:
        return [{"id": "s0522", "name": "Giọng KLACUT (tham chiếu s0522 đã nghiệm thu)"}]

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from .. import voice_v2 as V2
        with _gpu_slot("voice_v2", progress, cancelled):
            r = V2.synthesize(text, out_dir, seed=params.get("seed"), progress=progress, cancelled=cancelled)
        m = r["meta"]
        return {"path": str(r["path"]), "text_tts": m.get("text_tts"), "seed": m.get("seed"), "trim": m.get("trim"),
                "sample_rate": m.get("sample_rate"), "seconds": m.get("seconds"), "cached": r.get("cached", False),
                "engine_detail": {"engine_id": V2.ENGINE_ID, "job": m.get("job_id")}}


class VoiceV3Engine(Engine):
    id, name = "voice_v3", "KLACUT Voice V3 – Diễn cảm"
    where = property(lambda self: _render_where())      # máy này / máy phụ theo cấu hình

    def status(self) -> dict:
        from .. import voice_v3 as V3
        st = V3.status()
        if st.get("ok"):
            eng = st.get("engine") or {}
            return {"state": "ready", "detail": f"{_render_where().capitalize()} sẵn sàng · tham chiếu mặc định {eng.get('ref')} · "
                                                f"model {'đã nạp' if eng.get('running') else 'tự nạp khi tạo (~15s)'}"}
        err = str(st.get("error") or "")
        return {"state": "not_connected" if ("token" in err or "kết nối" in err or "timed out" in err
                                             or "refused" in err.lower() or "Errno" in err) else "error",
                "detail": err[:200]}

    def voices(self) -> list[dict]:
        from .. import voice_v3 as V3
        return [{"id": k, "name": n} for k, n in V3.PRESETS]

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from .. import voice_v3 as V3
        with _gpu_slot("voice_v3", progress, cancelled):
            r = V3.synthesize(text, out_dir, seed=params.get("seed"), ref=voice or V3.DEFAULT_REF, progress=progress,
                              cancelled=cancelled)
        m = r["meta"]
        return {"path": str(r["path"]), "text_tts": m.get("text_tts"), "seed": m.get("seed"), "trim": m.get("trim"),
                "sample_rate": m.get("sample_rate"), "seconds": m.get("seconds"), "cached": r.get("cached", False),
                "engine_detail": {"engine_id": V3.ENGINE_ID, "ref": m.get("ref"), "job": m.get("job_id")}}


class VoiceV4Engine(Engine):
    id, name = "voice_v4", "KLACUT Voice V4 – 5 kiểu giọng"
    where = property(lambda self: _render_where())      # máy này / máy phụ theo cấu hình

    def status(self) -> dict:
        from .. import voice_v4 as V4
        st = V4.status()
        if st.get("ok"):
            eng = st.get("engine") or {}
            return {"state": "ready", "detail": f"{_render_where().capitalize()} sẵn sàng · kiểu mặc định {eng.get('ref')} · "
                                                f"model {'đã nạp' if eng.get('running') else 'tự nạp khi tạo (~15s)'}"}
        err = str(st.get("error") or "")
        return {"state": "not_connected" if ("token" in err or "kết nối" in err or "timed out" in err
                                             or "refused" in err.lower() or "Errno" in err) else "error",
                "detail": err[:200]}

    def voices(self) -> list[dict]:
        from .. import voice_v4 as V4
        return [{"id": k, "name": n} for k, n in V4.PRESETS]

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from .. import voice_v4 as V4
        with _gpu_slot("voice_v4", progress, cancelled):
            r = V4.synthesize(text, out_dir, seed=params.get("seed"), ref=voice or V4.DEFAULT_REF, progress=progress,
                              cancelled=cancelled)
        m = r["meta"]
        return {"path": str(r["path"]), "text_tts": m.get("text_tts"), "seed": m.get("seed"), "trim": m.get("trim"),
                "sample_rate": m.get("sample_rate"), "seconds": m.get("seconds"), "cached": r.get("cached", False),
                "engine_detail": {"engine_id": V4.ENGINE_ID, "ref": m.get("ref"), "job": m.get("job_id")}}


class Lora120Engine(Engine):
    id, name, where = "lora120", "KLACUT LoRA 120 (Giọng của tôi)", "máy chính"

    def _opt(self) -> dict | None:
        from ..remake.dubbing import my_voice as MV
        return next((o for o in MV.options() if o["kind"] == "lora"), None)

    def status(self) -> dict:
        from ..remake.dubbing import my_voice as MV
        try:
            s = MV.settings()
            if not s["lora_video"]:
                return {"state": "not_connected", "detail": "Công tắc 'Giọng LoRA của tôi' đang tắt (Voice Studio)"}
            st = MV.lora_status()
            if not st["available"]:
                return {"state": "error", "detail": st.get("reason") or "LoRA không dùng được"}
            return {"state": "ready", "detail": f"LoRA {st.get('checkpoint')} · chạy GPU máy chính"}
        except Exception as e:
            return {"state": "error", "detail": str(e)[:200]}

    def voices(self) -> list[dict]:
        o = self._opt()
        return [{"id": o["id"], "name": o["label"]}] if o else []

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from ..remake.providers.base import JobContext, ProviderError
        from ..remake.providers.local_tts import LocalVieNeuTTS
        o = self._opt()
        if not o:
            raise TTSError(self.status()["detail"])
        voice = voice or o["id"]
        uid = uuid.uuid4().hex[:10]
        work = home_dir() / "tts_hub" / "lora"
        jobdir = work / "jobs" / uid
        jobdir.mkdir(parents=True, exist_ok=True)
        line = {"id": "t1", "text": text, "mode": "dub", "voice": voice}
        if params.get("speed"):
            line["speed"] = float(params["speed"])
        dub = {"lines": [line], "voice": voice, "speed": 1.0, "precision": "fp32"}
        ctx = JobContext({"dub": dub}, str(jobdir), lambda p, m="": progress and progress(m),
                         lambda: bool(cancelled and cancelled()), {"force": bool(params.get("regen"))})
        try:
            res = LocalVieNeuTTS().execute({"id": f"tts_hub_{uid}"}, ctx)
        except ProviderError as e:
            raise TTSError(str(e)) from e
        t = (res.get("dub_takes") or {}).get("t1")
        if not t:
            raise TTSError("Bộ tạo giọng LoRA không trả bản nào")
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"lora_{uid}.wav"
        shutil.copy2(t["path"], dst)
        return {"path": str(dst), "text_tts": t.get("tts_text"), "seed": t.get("seed"), "trim": t.get("trim"),
                "sample_rate": t.get("sr"), "seconds": t.get("duration"),
                "engine_detail": {"engine_id": t.get("engine"), "source_take": t["path"], "notes": res.get("notes")}}


class ElevenLabsEngine(Engine):
    id, name, where, paid = "elevenlabs", "ElevenLabs – Cloud API", "cloud", True
    _cache: dict = {}

    def status(self) -> dict:
        from . import elevenlabs as EL
        if not EL.has_key():
            return {"state": "not_connected", "detail": "Chưa nhập API key (Cài đặt ElevenLabs)"}
        c = self._cache.get("check")
        if c is None:
            return {"state": "ready", "detail": "Đã có API key — bấm Kiểm tra kết nối để xác minh"}
        if c.get("ok"):
            s = c.get("subscription")
            if s is None:
                return {"state": "ready", "detail": "Đã đọc được danh sách giọng và model. Key không có quyền xem hạn mức."}
            rem = s.get("remaining")
            return {"state": "ready", "detail": f"Gói {s.get('tier')} · còn {rem:,} / {s.get('character_limit'):,} ký tự"
                    if rem is not None else f"Gói {s.get('tier')}", "subscription": s}
        return {"state": "error", "detail": c.get("error")}

    def check(self) -> dict:
        from . import elevenlabs as EL
        try:
            self._cache["check"] = EL.check()
            for key in ("voices", "models"):
                if key in self._cache["check"]:
                    self._cache[key] = self._cache["check"][key]
        except EL.ElevenLabsError as e:
            self._cache["check"] = {"ok": False, "error": str(e)}
        return self.status()

    def voices(self) -> list[dict]:
        from . import elevenlabs as EL
        if "voices" not in self._cache:
            self._cache["voices"] = EL.voices()
        return self._cache["voices"]

    def models(self) -> list[dict]:
        from . import elevenlabs as EL
        if "models" not in self._cache:
            self._cache["models"] = EL.models()
        return self._cache["models"]

    def estimate(self, text: str, model_id: str | None) -> dict:
        from . import elevenlabs as EL
        m = next((x for x in self._cache.get("models", []) if x["id"] == model_id), None)
        est = EL.estimate(text, m)
        sub = (self._cache.get("check") or {}).get("subscription") or {}
        est["remaining"] = sub.get("remaining")
        est["max_chars"] = (m or {}).get("max_chars")
        return est

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from . import elevenlabs as EL
        if not params.get("confirm_paid"):
            raise TTSError("ElevenLabs tính phí: cần xác nhận trước khi tạo giọng")
        if not voice or not params.get("model_id"):
            raise TTSError("Chọn voice và model ElevenLabs")
        out_dir.mkdir(parents=True, exist_ok=True)
        uid = uuid.uuid4().hex[:10]
        mp3 = out_dir / f"el_{uid}.mp3"
        if progress:
            progress("Đang gửi lời lên ElevenLabs (cloud)…")
        from ..ai_hub import cost
        est = self.estimate(text, params["model_id"])
        task = cost.PaidTask("elevenlabs", params["model_id"], "Tạo giọng đọc ElevenLabs",
                             f"{len(text)} ký tự lời đọc", f"{est['chars']} ký tự",
                             estimate=(f"≈ {est['charged_chars']:,} ký tự (credit) trừ vào gói" if est.get("charged_chars")
                                       is not None else None),
                             warning=None if est.get("charged_chars") is not None else
                             "Chưa có hệ số tính phí của model (bấm Kiểm tra kết nối để tải) — tối đa bằng số ký tự")
        try:
            with cost.ensure(task):            # trong lượt đã duyệt thì dùng chung vé, không thì hỏi duyệt
                r = EL.synthesize(text, voice, params["model_id"], mp3, settings=params.get("voice_settings"),
                                  seed=params.get("seed"), language_code=params.get("language_code") or None)
        except EL.ElevenLabsError as e:
            raise TTSError(str(e)) from e
        except cost.PaidNotApproved as e:
            raise TTSError(str(e)) from e
        wav = out_dir / f"el_{uid}.wav"
        trim = to_wav_trimmed(mp3, wav, trim=params.get("trim", True))
        return {"path": str(wav), "original": str(mp3), "text_tts": text, "seed": params.get("seed"), "trim": trim,
                "sample_rate": 48000, "seconds": duration(wav),
                "engine_detail": {"request_id": r.get("request_id"), "character_cost": r.get("character_cost"),
                                  "recovered_from_history": r.get("recovered")}}



class MyVoiceEngine(Engine):
    """Giọng của khách tạo bằng nút 'Tạo giọng nhanh' (clone VoxCPM2 từ 1 câu mẫu, có đồng ý chủ giọng)."""
    id, name, where = "my_voice", "Giọng của tôi (tạo nhanh)", "máy này"

    def status(self) -> dict:
        from .. import myvoice as MV
        try:
            vs = MV.voices()
            rt = MV.runtime()
        except Exception as e:
            return {"state": "error", "detail": str(e)[:200]}
        if not vs:
            return {"state": "not_connected", "detail": "Chưa có giọng — bấm 'Tạo giọng nhanh…'"}
        if not rt["ok"]:
            return {"state": "error", "detail": rt["reason"]}
        return {"state": "ready", "detail": f"{len(vs)} giọng · VoxCPM2 trên GPU máy này"}

    def voices(self) -> list[dict]:
        from .. import myvoice as MV
        try:
            return [{"id": v["id"], "name": v["name"]} for v in MV.voices()]
        except Exception as e:
            print(f"[tts_hub] không đọc được danh sách giọng của tôi: {e}", file=sys.stderr)
            return []

    def synthesize(self, text, out_dir, voice, params, progress=None, cancelled=None) -> dict:
        from .. import myvoice as MV
        vs = self.voices()
        voice = voice or (vs[0]["id"] if vs else None)
        if not voice:
            raise TTSError("Chưa có giọng — bấm 'Tạo giọng nhanh…'")
        out_dir = Path(out_dir)
        dst = out_dir / f"myvoice_{uuid.uuid4().hex[:10]}.wav"
        try:
            r = MV.synthesize(voice, text, dst, seed=params.get("seed"), progress=progress, cancelled=cancelled)
        except MV.MyVoiceError as e:
            raise TTSError(str(e)) from e
        wav = out_dir / (dst.stem + "_48k.wav")
        r["trim"] = to_wav_trimmed(dst, wav, trim=True)
        dst.unlink(missing_ok=True)
        r["path"], r["sample_rate"], r["seconds"] = str(wav), 48000, duration(wav)
        return r


ENGINES: dict[str, Engine] = {e.id: e for e in (VoiceV2Engine(), VoiceV3Engine(), VoiceV4Engine(), Lora120Engine(),
                                                ElevenLabsEngine(), MyVoiceEngine())}


def engine(eid: str) -> Engine:
    if eid not in ENGINES:
        raise TTSError(f"Không có engine {eid}")
    return ENGINES[eid]


def text_for(engine_id: str, text: str, lexicon: bool) -> str:
    """Lời gửi engine. Voice V2 / LoRA tự áp từ điển KLACUT bên trong (không áp 2 lần); ElevenLabs áp ở đây nếu bật."""
    if engine_id == "elevenlabs" and lexicon:
        from .. import voice_v2 as V2
        return V2.to_tts(text)[0]
    return text.strip()
