"""Trạng thái môi trường AI MC (~/.klacut/envs/aimc) và model Ditto (~/.klacut/models/ditto). Không chạy gì nặng."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..util import home_dir

ENGINE = {"id": "ditto_pytorch_v0.4_hubert", "name": "Ditto (Ant Group) · PyTorch · HuBERT",
          "license": "Apache-2.0 (mã + model). Không dùng 2 model InsightFace (cấm thương mại) — thay bằng MediaPipe (Apache-2.0)",
          "source": "github.com/antgroup/ditto-talkinghead @ c3e47ee · huggingface.co/digital-avatar/ditto-talkinghead @ e4a2f60"}
SETUP_BAT = r"tools\aimc_cai_dat.bat"


def env_dir() -> Path:
    return home_dir() / "envs" / "aimc"


def model_dir() -> Path:
    return home_dir() / "models" / "ditto"


def env_python() -> Path:
    o = os.environ.get("KLACUT_AIMC_PYTHON")            # chỉ cho KIỂM THỬ (worker giả có nhãn rõ)
    if o:
        return Path(o)
    d = env_dir()
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def worker_script() -> Path:
    o = os.environ.get("KLACUT_AIMC_WORKER")
    if o:
        return Path(o)
    return Path(__file__).resolve().parents[2] / "tools" / "aimc" / "ditto_worker.py"


def is_test_double() -> bool:
    return bool(os.environ.get("KLACUT_AIMC_WORKER"))


def status() -> dict:
    st = {"engine": ENGINE, "python": str(env_python()), "models": str(model_dir()), "test_double": is_test_double()}
    if is_test_double():
        st.update(ready=True, reason="")
        return st
    if not env_python().exists():
        st.update(ready=False, reason=f"Chưa cài model AI MC — chạy {SETUP_BAT} (một lần, ~2,3 GB)")
        return st
    try:
        s = json.loads((env_dir() / "klacut_status.json").read_text(encoding="utf-8"))
    except Exception:
        st.update(ready=False, reason=f"Cài đặt AI MC chưa hoàn tất — chạy lại {SETUP_BAT}")
        return st
    st["install"] = {k: s.get(k) for k in ("finished", "model_mb", "selftest", "error")}
    st["ready"] = bool(s.get("ok"))
    st["reason"] = "" if st["ready"] else (s.get("error") or "Cài đặt chưa hoàn tất")
    return st
