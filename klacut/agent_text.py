"""Hỏi AI 1 lượt, nhận chữ (thường là JSON): Codex / Claude Code / Antigravity (tài khoản đã đăng nhập, không API key)
hoặc 'local' (Ollama trên máy). Không cấp công cụ sửa file / dự án."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import agent_cli

ENGINES = {"chatgpt_web": "ChatGPT (web — tự mở trình duyệt)", "codex": "Codex (tài khoản ChatGPT)", "claude": "Claude Code (tài khoản Claude)",
           "agy": "Antigravity (tài khoản Google)", "local": "Máy local (Ollama)"}
TIMEOUT = 600


class AskError(RuntimeError):
    pass


def _exe(backend: str) -> list[str]:
    p = agent_cli.find_cli(backend)
    if not p:
        raise AskError(agent_cli.INSTALL_HINT[backend])
    return [p]


def _local(prompt: str) -> str:
    from .quickedit.deep import settings
    st = settings()
    body = json.dumps({"model": st["vl_model"], "prompt": prompt, "stream": False,
                       "options": {"num_ctx": 8192, "temperature": 0.9}}).encode("utf-8")
    req = urllib.request.Request(f"{st['ollama_url']}/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read()).get("response", "")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AskError(f"Không gọi được Ollama ({st['ollama_url']}, model {st['vl_model']}): {e}. Cài ở "
                       "☰ > Thiết lập thành phần > Ollama.") from e


def _local_images(prompt: str, images: list[str]) -> str:
    """Ollama + model đọc hình (Qwen3-VL): ảnh gửi kèm (base64)."""
    import base64
    from .quickedit.deep import settings
    st = settings()
    body = json.dumps({"model": st["vl_model"], "prompt": prompt, "stream": False, "format": "json",
                       "keep_alive": "10m", "images": [base64.b64encode(Path(f).read_bytes()).decode() for f in images],
                       "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": 1500}}).encode("utf-8")
    req = urllib.request.Request(f"{st['ollama_url']}/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read()).get("response", "")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AskError(f"Không gọi được Ollama ({st['ollama_url']}, model {st['vl_model']}): {e}. Cài ở "
                       "☰ > Thiết lập thành phần > Ollama + Qwen3-VL.") from e


def ask(backend: str, prompt: str, workdir: Path | None = None, on_progress=None, runner=None,
        images: list[str] | None = None) -> str:
    """Trả lời dạng chữ. images: ảnh cho AI xem (chép vào thư mục làm việc). runner(cmd, stdin, cwd) -> (mã, stdout)
    thay được khi kiểm thử."""
    say = on_progress or (lambda s: None)
    name = ENGINES.get(backend, backend)
    if backend == "local":
        say(f"{name} đang {'xem ảnh' if images else 'viết'}…")
        return _local_images(prompt, images) if images else _local(prompt)
    if backend not in ("codex", "claude", "agy"):
        raise AskError(f"Không hỗ trợ {backend}")
    d = Path(workdir or tempfile.mkdtemp(prefix="klacut_ask_"))
    d.mkdir(parents=True, exist_ok=True)
    names = []
    for f in images or []:                              # ảnh nằm trong thư mục làm việc -> AI mở được bằng tên file
        dst = d / Path(f).name
        if Path(f).resolve() != dst.resolve():
            dst.write_bytes(Path(f).read_bytes())
        names.append(dst.name)
    if names:
        prompt += ("\n\nẢNH CẦN XEM (trong thư mục hiện tại — HÃY MỞ XEM TỪNG ẢNH trước khi trả lời): "
                   + ", ".join(names))
    (d / "yeu_cau.md").write_text(prompt, encoding="utf-8")
    out_f = d / "ket_qua.txt"
    out_f.unlink(missing_ok=True)
    exe = [backend] if runner else _exe(backend)
    if backend == "codex":
        cmd, stdin = exe + ["-c", "mcp_servers.klacut.enabled=false", "-a", "never", "exec", "--ephemeral",
                            "--sandbox", "read-only", "--skip-git-repo-check", "--output-last-message", str(out_f)] + \
            [f"--image={n}" for n in names if "," not in n] + ["--", "-"], prompt
    elif backend == "claude":
        cmd, stdin = exe + ["-p", "--output-format", "text"] + (["--allowedTools", "Read"] if names else []), prompt
    else:
        cmd, stdin = exe + ["--sandbox", "--dangerously-skip-permissions", "-p",
                            "Doc file yeu_cau.md trong thu muc hien tai va lam dung yeu cau (mo xem cac anh duoc liet "
                            "ke trong do). Chi tra ve ket qua."], None
    say(f"{name} đang viết (1–5 phút)…")
    t0 = time.monotonic()
    if runner:
        code, out = runner(cmd, stdin, d)
    else:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, cwd=str(d), env=agent_cli.clean_env(),
                             creationflags=agent_cli.NO_WINDOW, encoding="utf-8", errors="replace")
        try:
            out, _ = p.communicate(input=stdin, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill()
            raise AskError(f"{name} chưa trả lời sau {TIMEOUT // 60} phút.")
        code = p.returncode
    text = out_f.read_text(encoding="utf-8", errors="replace") if backend == "codex" and out_f.is_file() else (out or "")
    (d / f"log_{backend}.txt").write_text(out or "", encoding="utf-8")
    if code and not text.strip():
        low = (out or "").lower()
        hint = ("chưa đăng nhập — vào tab Agent AI > Tài khoản… để đăng nhập" if "login" in low or "auth" in low
                else (out or "").strip()[-300:])
        raise AskError(f"{name} lỗi (mã {code}): {hint}")
    say(f"Đã nhận trả lời sau {time.monotonic() - t0:.0f} giây.")
    return text


def parse_json(text: str):
    from .reference import _parse_json
    return _parse_json(text)
