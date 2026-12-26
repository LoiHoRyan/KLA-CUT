"""Phân tích VIDEO THAM CHIẾU bằng Claude Code / Codex / Antigravity (tài khoản đã đăng nhập trên máy, không cần
API key). Các CLI này không xem được video trực tiếp -> gửi: 2 ảnh lưới khung hình (có mốc giây), lời nói nhận dạng
bằng Whisper trên máy (có mốc giây), số đo nhịp cắt/BPM. Trả cùng BẢNG PROMPT như Gemini."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from . import agent_cli
from . import style as ST

ENGINES = {"gemini": "Gemini (xem cả hình + tiếng, có phí API)", "claude": "Claude Code (tài khoản Claude)",
           "codex": "Codex (tài khoản ChatGPT)", "agy": "Antigravity (tài khoản Google)"}
TIMEOUT = 600


def evidence(path: str, facts: dict, out_dir: Path, on_progress=None) -> dict:
    """Ảnh lưới (2 tấm x 12 khung) + lời nói có mốc giây. Ghi vào out_dir/cli/."""
    from .analysis import contact_sheet
    say = on_progress or (lambda s: None)
    d = out_dir / "cli"
    d.mkdir(parents=True, exist_ok=True)
    dur = float(facts.get("duration") or 0)
    sheets = []
    say("Đang chụp khung hình video mẫu…")
    half = dur / 2
    for i, (a, b) in enumerate(((0.0, half), (half, dur)), 1):
        r = contact_sheet(path, str(d / f"khung_{i}.jpg"), count=12, start=a, end=b, cols=4, thumb_w=300)
        sheets.append({"file": f"khung_{i}.jpg", "times": r["times"]})
    lines = []
    if facts.get("has_audio"):
        say("Đang nghe lời nói trong video mẫu (Whisper trên máy)…")
        try:
            from .transcribe import transcribe_range
            words = transcribe_range(path, 0.0, min(dur, 600.0))
            cur, t0, last = [], None, None
            for w in words:
                if cur and (w["s"] - last > 0.7 or len(cur) >= 14):
                    lines.append(f"{t0:.1f}–{last:.1f}s: {' '.join(cur)}")
                    cur = []
                if not cur:
                    t0 = w["s"]
                cur.append(w["w"].strip())
                last = w["e"]
            if cur:
                lines.append(f"{t0:.1f}–{last:.1f}s: {' '.join(cur)}")
        except Exception as e:                                   # noqa: BLE001 — thiếu Whisper vẫn phân tích hình
            lines = [f"(không nhận dạng được lời nói: {str(e)[:120]})"]
    return {"dir": d, "sheets": sheets, "transcript": lines}


def build_prompt(base_prompt: str, ev: dict) -> str:
    sh = "\n".join(f"- {s['file']}: 12 khung, trái→phải, trên→dưới, tại các giây {s['times']}" for s in ev["sheets"])
    tr = "\n".join(ev["transcript"]) or "(video không có lời nói / không có tiếng)"
    return (base_prompt + "\n\nCÁCH BẠN NHẬN VIDEO MẪU (không có file video):\n"
            f"1. Ảnh lưới khung hình trong thư mục hiện tại — HÃY MỞ XEM CẢ HAI ẢNH trước khi trả lời:\n{sh}\n"
            f"2. Lời nói nhận dạng tự động (có thể sai chính tả):\n{tr}\n"
            "3. Số đo nhịp cắt / BPM ở trên là đo bằng máy, tin cậy.\n"
            "Bạn KHÔNG nghe được nhạc / SFX: ô âm thanh chỉ suy ra từ số đo + lời nói, ghi rõ giới hạn này trong "
            "ghi_chu_them. Không bịa chi tiết không thấy. Không sửa file, không gọi công cụ nào khác ngoài đọc ảnh.\n"
            "CHỈ TRẢ VỀ 1 OBJECT JSON, không kèm lời giải thích.")


def _exe(backend: str) -> list[str]:
    p = agent_cli.find_cli(backend)
    if not p:
        raise RuntimeError(agent_cli.INSTALL_HINT[backend])
    return [p]


def command(backend: str, ev: dict) -> tuple[list[str], str | None]:
    """(lệnh, stdin). Lời nhắn dài nằm trong file yeu_cau.md (Antigravity nhận -p 1 dòng qua cmd.exe)."""
    exe = _exe(backend)
    imgs = [str(ev["dir"] / s["file"]) for s in ev["sheets"]]
    if backend == "codex":
        return (exe + ["-c", "mcp_servers.klacut.enabled=false", "-a", "never", "exec", "--ephemeral",
                       "--sandbox", "read-only", "--skip-git-repo-check", "--output-last-message",
                       str(ev["dir"] / "ket_qua.txt")] + [f"--image={p}" for p in imgs if "," not in p] + ["--", "-"],
                "PROMPT")
    if backend == "claude":
        return exe + ["-p", "--output-format", "text", "--allowedTools", "Read"], "PROMPT"
    if backend == "agy":
        return (exe + ["--sandbox", "--dangerously-skip-permissions", "-p",
                       "Doc file yeu_cau.md trong thu muc hien tai va lam dung yeu cau trong do. Mo xem cac anh "
                       "khung_1.jpg, khung_2.jpg. Chi tra ve 1 object JSON."], None)
    raise ValueError(f"Không hỗ trợ {backend}")


def run(backend: str, prompt: str, ev: dict, on_progress=None, cancelled=None) -> str:
    say = on_progress or (lambda s: None)
    (ev["dir"] / "yeu_cau.md").write_text(prompt, encoding="utf-8")
    out_f = ev["dir"] / "ket_qua.txt"
    out_f.unlink(missing_ok=True)
    cmd, stdin = command(backend, ev)
    say(f"{agent_cli.NAMES.get(backend, backend)} đang xem ảnh khung hình + lời nói (1–5 phút)…")
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, cwd=str(ev["dir"]), env=agent_cli.clean_env(),
                         creationflags=agent_cli.NO_WINDOW, encoding="utf-8", errors="replace")
    t0 = time.monotonic()
    try:
        out, _ = p.communicate(input=prompt if stdin else None, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        p.kill()
        raise RuntimeError(f"{agent_cli.NAMES.get(backend, backend)} chưa trả kết quả sau {TIMEOUT // 60} phút.")
    if backend == "codex" and out_f.is_file():
        text = out_f.read_text(encoding="utf-8", errors="replace")
    else:
        text = out or ""
    (ev["dir"] / f"log_{backend}.txt").write_text(out or "", encoding="utf-8")
    if p.returncode and "{" not in text:
        low = (out or "").lower()
        hint = ("chưa đăng nhập — vào tab Agent AI > Tài khoản… để đăng nhập" if "login" in low or "auth" in low
                else (out or "").strip()[-300:])
        raise RuntimeError(f"{agent_cli.NAMES.get(backend, backend)} lỗi (mã {p.returncode}): {hint}")
    say(f"Đã nhận kết quả sau {time.monotonic() - t0:.0f} giây.")
    return text


def analyze(backend: str, path: str, facts: dict, out_dir: Path, base_prompt: str, on_progress=None) -> tuple[dict, str]:
    from .reference import _parse_json
    ev = evidence(path, facts, out_dir, on_progress)
    text = run(backend, build_prompt(base_prompt, ev), ev, on_progress)
    raw = _parse_json(text)
    (out_dir / "ai_raw.json").write_text(text, encoding="utf-8")
    board = ST.normalize(raw)
    if facts.get("shot_avg") and not raw.get("cat_ghep", {}).get("shot_tb"):
        board["cat_ghep"]["shot_tb"] = facts["shot_avg"]
    if facts.get("bpm") and not board["am_thanh"]["bpm"]:
        board["am_thanh"]["bpm"] = facts["bpm"]
    return board, f"{agent_cli.NAMES.get(backend, backend)} (ảnh khung hình + lời nói, không nghe nhạc)"
