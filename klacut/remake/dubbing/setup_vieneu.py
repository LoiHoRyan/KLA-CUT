"""Cài giọng đọc VieNeu-TTS v3 Turbo vào môi trường Python RIÊNG (chỉ chạy khi người dùng chủ động chạy).

    .venv\\Scripts\\python.exe -m klacut.remake.dubbing.setup_vieneu [--precision fp32|int8] [--max-mb 1500]

Các bước (dừng ngay khi có lỗi, không đụng .venv của KLACUT):
  1. Tạo ~/.klacut/envs/vieneu bằng Python gốc của máy.
  2. pip install vieneu==3.8.3 (--no-deps) + các thư viện tối thiểu chạy ONNX/CPU (KHÔNG cài PyTorch, gradio).
  3. Hỏi Hugging Face danh sách + dung lượng file mô hình; > giới hạn thì DỪNG, không tải.
  4. Tải mô hình vào ~/.klacut/models/hf.
  5. Chạy thử OFFLINE 1 câu, đo tốc độ; ghi trạng thái vào ~/.klacut/envs/vieneu/klacut_status.json.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import tts_env as E


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def run(cmd: list[str], env: dict | None = None) -> str:
    log("$ " + " ".join(str(c) for c in cmd))
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.stdout.strip():
        print(p.stdout[-4000:], flush=True)
    if p.returncode != 0:
        print(p.stderr[-6000:], flush=True)
        raise RuntimeError(f"Lệnh lỗi (mã {p.returncode}): {' '.join(str(c) for c in cmd[:4])} …")
    return p.stdout


def last_json(out: str) -> dict:
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError("Không đọc được kết quả JSON từ worker")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--precision", default="fp32", choices=["fp32", "int8"])
    ap.add_argument("--max-mb", type=float, default=E.MAX_MODEL_MB)
    a = ap.parse_args(argv)
    status = {"ok": False, "engine": E.ENGINE, "precision": a.precision, "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    sf = E.status_file()
    try:
        d = E.env_dir()
        py = E.env_python()
        if not py.exists():
            base = getattr(sys, "_base_executable", None) or sys.executable
            log(f"1/5 Tạo môi trường riêng {d} bằng {base}")
            d.parent.mkdir(parents=True, exist_ok=True)
            run([base, "-m", "venv", str(d)])
        else:
            log(f"1/5 Đã có môi trường riêng {d}")
        log("2/5 Cài thư viện (không PyTorch, không gradio)")
        run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip"])
        run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "--no-deps", E.ENGINE["package"]])
        run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", *E.DEPS])
        env = dict(os.environ, HF_HOME=str(E.hf_home()), PYTHONUTF8="1", HF_HUB_DISABLE_TELEMETRY="1")
        env.pop("HF_HUB_OFFLINE", None)
        env.pop("PYTHONPATH", None)
        E.hf_home().mkdir(parents=True, exist_ok=True)
        w = str(E.worker_script())
        log("3/5 Kiểm tra dung lượng mô hình trên Hugging Face")
        plan = last_json(run([str(py), "-X", "utf8", w, "plan", "--precision", a.precision], env))
        log(f"    Tổng {plan['total_mb']} MB, thiếu: {plan['missing'] or 'không'}")
        status["plan"] = plan
        if plan["total_mb"] > a.max_mb:
            raise RuntimeError(f"Mô hình {plan['total_mb']} MB vượt giới hạn {a.max_mb} MB — không tải.")
        log("4/5 Tải mô hình")
        fetched = last_json(run([str(py), "-X", "utf8", w, "fetch", "--precision", a.precision, "--max-mb",
                                 str(a.max_mb)], env))
        status["downloaded"] = [{k: f[k] for k in ("file", "size", "sha256", "sha256_verified") if k in f}
                                for f in fetched.get("downloaded", [])]
        nv = sum(1 for f in status["downloaded"] if f.get("sha256_verified"))
        log(f"    SHA-256 khớp Hugging Face: {nv}/{len(status['downloaded'])} file (file nhỏ không có SHA công bố "
            f"chỉ được ghi lại SHA tính được)")
        cache_mb = sum(f.stat().st_size for f in E.hf_home().rglob("*") if f.is_file() and not f.is_symlink()) / 1e6
        status["hf_cache_mb"] = round(cache_mb, 1)
        log(f"    Đã tải {len(status['downloaded'])} file · thư mục mô hình hiện {status['hf_cache_mb']} MB")
        info = last_json(run([str(py), "-X", "utf8", w, "info"], env))
        status["packages"], status["voices"] = info.get("packages"), info.get("voices")
        status["default_voice"] = info.get("default_voice")
        log("5/5 Chạy thử OFFLINE")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "thu.wav"
            req = Path(tmp) / "req.json"
            req.write_text(json.dumps({"precision": a.precision, "items": [
                {"id": "smoke", "text": "Xin chào, đây là giọng đọc thử của KLACUT.",
                 "voice": info.get("default_voice"), "out": str(out)}]}, ensure_ascii=False), encoding="utf-8")
            o = run([str(py), "-X", "utf8", w, "synth", str(req)], E.worker_env())
            events = [json.loads(x) for x in o.splitlines() if x.strip().startswith("{")]
            done = [e for e in events if e.get("event") == "done"]
            ready = next((e for e in events if e.get("event") == "ready"), {})
            if not done:
                raise RuntimeError(f"Chạy thử không ra âm thanh: {events}")
            summ = next((e for e in events if e.get("event") == "summary"), {})
            status["smoke"] = {**done[0], "load_seconds": ready.get("load_seconds"), "backend": ready.get("backend"),
                               "peak_rss_mb": summ.get("peak_rss_mb")}
            status["smoke"].pop("path", None)
        status["ok"] = True
        status["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        log(f"XONG: giọng đọc sẵn sàng · {len(status.get('voices') or [])} giọng · chạy thử "
            f"{status['smoke']['duration']}s âm thanh trong {status['smoke']['seconds']}s (RTF {status['smoke']['rtf']})")
        return 0
    except Exception as e:
        status["error"] = str(e)
        log(f"LỖI: {e}")
        return 1
    finally:
        try:
            sf.parent.mkdir(parents=True, exist_ok=True)
            sf.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
