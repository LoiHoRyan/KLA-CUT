"""Môi trường TTS riêng cho VieNeu-TTS: đường dẫn, trạng thái cài đặt, danh sách giọng, chạy tiến trình worker.

- Môi trường Python riêng: ~/.klacut/envs/vieneu  (không đụng .venv của KLACUT)
- Mô hình (Hugging Face cache): ~/.klacut/models/hf
- Khi tạo giọng luôn đặt HF_HUB_OFFLINE=1 -> không gọi mạng. Chỉ bộ cài (setup) mới được tải.
Biến môi trường KLACUT_TTS_PYTHON / KLACUT_TTS_WORKER chỉ dùng cho KIỂM THỬ (thay bằng worker giả có nhãn rõ).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ...util import home_dir

ENGINE = {"id": "vieneu_v3_turbo", "name": "VieNeu-TTS v3 Turbo (ONNX, CPU)", "package": "vieneu==3.8.3",
          "license": "Apache-2.0 (mã nguồn + trọng số, theo model card)", "sample_rate": 48000,
          "repo": "pnnbao-ump/VieNeu-TTS-v3-Turbo", "codec": "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"}
DEPS = ["sea-g2p>=0.9.1", "onnxruntime>=1.20.0", "numpy", "soundfile", "soxr", "kaldi-native-fbank>=1.20",
        "tokenizers>=0.20", "huggingface_hub", "PyYAML"]
MAX_MODEL_MB = 1500.0
# Giọng có sẵn của VieNeu v3 Turbo (dự phòng khi chưa cài; danh sách thật đọc từ gói sau khi cài)
FALLBACK_VOICES = [("Hải Đăng", "male", "Nam · Bắc · Tự nhiên"), ("Trúc Ly", "female", "Nữ · Bắc · Tự nhiên"),
                   ("Mai Anh", "female", "Nữ · Bắc · Tin tức"), ("Thùy Dung", "female", "Nữ · Nam · Tin tức"),
                   ("Ngọc Huyền", "female", "Nữ · Bắc · Tự nhiên"), ("Ngọc Trân", "female", "Nữ · Trung · Tự nhiên"),
                   ("Thiện Minh", "male", "Nam · Bắc · Kể chuyện"), ("Quang Sơn", "male", "Nam · Trung · Tự nhiên"),
                   ("Kim Thanh", "female", "Nữ · Nam · Đọc truyện"), ("Minh Triết", "male", "Nam · Nam · Tin tức")]
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def env_dir() -> Path:
    return home_dir() / "envs" / "vieneu"


def hf_home() -> Path:
    return home_dir() / "models" / "hf"


def env_python() -> Path:
    o = os.environ.get("KLACUT_TTS_PYTHON")
    if o:
        return Path(o)
    d = env_dir()
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_script() -> Path:
    o = os.environ.get("KLACUT_TTS_WORKER")
    return Path(o) if o else Path(__file__).with_name("tts_worker.py")


def status_file() -> Path:
    return env_dir() / "klacut_status.json"


def is_test_double() -> bool:
    return bool(os.environ.get("KLACUT_TTS_WORKER"))


def status() -> dict:
    """{'ready', 'reason', 'python', 'voices', 'smoke', ...} — không chạy gì nặng."""
    py = env_python()
    st = {"engine": ENGINE, "python": str(py), "env": str(env_dir()), "hf_home": str(hf_home()),
          "test_double": is_test_double()}
    if is_test_double():
        st.update(ready=True, reason="", voices=[{"id": v, "gender": g, "description": d} for v, g, d in FALLBACK_VOICES])
        return st
    if not py.exists():
        st.update(ready=False, reason="Chưa cài giọng đọc VieNeu-TTS — chạy tools\\cai_giong_vieneu.bat (một lần)")
        return st
    try:
        s = json.loads(status_file().read_text(encoding="utf-8"))
    except Exception:
        st.update(ready=False, reason="Cài đặt VieNeu-TTS chưa hoàn tất — chạy lại tools\\cai_giong_vieneu.bat")
        return st
    st.update(s)
    st["ready"] = bool(s.get("ok"))
    st["reason"] = "" if st["ready"] else (s.get("error") or "Cài đặt chưa hoàn tất")
    return st


def voices() -> list[dict]:
    v = status().get("voices")
    return v or [{"id": n, "gender": g, "description": d} for n, g, d in FALLBACK_VOICES]


def worker_env() -> dict:
    env = dict(os.environ)
    env["HF_HOME"] = str(hf_home())
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)                  # không lẫn thư viện của KLACUT vào môi trường riêng
    return env


def popen_synth(request_path: Path) -> subprocess.Popen:
    return subprocess.Popen([str(env_python()), "-X", "utf8", str(worker_script()), "synth", str(request_path)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            env=worker_env(), creationflags=_NOWIN, text=True, encoding="utf-8", errors="replace")
