"""Chạy agent bằng TÀI KHOẢN (Codex = ChatGPT, Claude Code = Claude, Antigravity = Google) thay vì API key tính phí.

KLACUT không giữ phiên đăng nhập của ai: chỉ gọi chính chương trình `codex` / `claude` đã cài và đăng nhập
trên máy, cho nó điều khiển dự án qua MCP server `klacut` (cùng bộ công cụ với agent trong app).
Sự kiện trả về giống agent API: text / tool / result / error / info."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

BACKENDS = {
    "api": "API key (tính phí)",
    "codex": "Codex (ChatGPT)",
    "claude": "Claude Code",
    "agy": "Antigravity (Google)",
}
ACCOUNT_BACKENDS = ("codex", "claude", "agy")
NAMES = {"codex": "Codex (ChatGPT)", "claude": "Claude Code", "agy": "Antigravity"}
INSTALL_HINT = {
    "codex": "Chưa thấy Codex trên máy.\n1. Cài Node.js LTS (nodejs.org).\n2. Mở PowerShell, chạy:  npm install -g @openai/codex\n"
             "3. Bấm 'Tài khoản…' > 'Đăng nhập Codex' và chọn 'Sign in with ChatGPT'.",
    "claude": "Chưa thấy Claude Code trên máy.\n1. Mở PowerShell, chạy:  irm https://claude.ai/install.ps1 | iex\n"
              "   (hoặc có Node.js thì:  npm install -g @anthropic-ai/claude-code)\n"
              "2. Bấm 'Tài khoản…' > 'Đăng nhập Claude Code', đăng nhập bằng tài khoản Claude (Pro/Max).",
    "agy": "Chưa thấy Antigravity CLI (lệnh agy) trên máy.\n1. Mở PowerShell, chạy:  irm https://antigravity.google/cli/install.ps1 | iex\n"
           "2. Mở PowerShell MỚI, gõ  agy  rồi đăng nhập tài khoản Google (1 lần), gõ /exit để thoát.\n"
           "   (hoặc bấm 'Tài khoản…' > 'Đăng nhập Antigravity').",
}
# biến môi trường làm CLI tính phí API thay vì dùng tài khoản đăng nhập -> bỏ khi chạy
_BILLING_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------------ MCP server của KLACUT
def mcp_command(project: str | Path | None = None) -> tuple[list[str], dict]:
    """Lệnh chạy MCP server (bản cài .exe: KLACUT.exe --mcp; mã nguồn: python -m klacut.mcp_server) + env thêm."""
    extra = ["--project", str(Path(project).resolve())] if project else []
    if getattr(sys, "frozen", False):
        return [sys.executable, "--mcp"] + extra, {}
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    root = str(Path(__file__).resolve().parents[1])            # thư mục chứa gói klacut
    return [str(py), "-m", "klacut.mcp_server"] + extra, {"PYTHONPATH": root, "PYTHONIOENCODING": "utf-8"}


def ensure_stdio() -> None:
    """Bản .exe dạng cửa sổ (không console): sys.stdin/stdout có thể là None dù tiến trình cha đã nối ống.
    Mở lại từ handle chuẩn của Windows để MCP stdio chạy được."""
    if sys.stdin is not None and sys.stdout is not None:
        return
    import io
    if os.name == "nt":
        import ctypes
        import msvcrt
        k = ctypes.windll.kernel32
        k.GetStdHandle.restype = ctypes.c_void_p

        def fd(n, flags):
            h = k.GetStdHandle(n)
            if h in (None, 0, ctypes.c_void_p(-1).value):
                raise RuntimeError("Không có ống nhập/xuất chuẩn cho MCP")
            return msvcrt.open_osfhandle(h, flags)
        if sys.stdin is None:
            sys.stdin = io.TextIOWrapper(io.FileIO(fd(-10, os.O_RDONLY), "rb", closefd=False), encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = io.TextIOWrapper(io.FileIO(fd(-11, os.O_WRONLY), "wb", closefd=False), encoding="utf-8",
                                          line_buffering=True)
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
    else:
        sys.stdin = sys.stdin or io.TextIOWrapper(io.FileIO(0, "rb", closefd=False), encoding="utf-8")
        sys.stdout = sys.stdout or io.TextIOWrapper(io.FileIO(1, "wb", closefd=False), encoding="utf-8",
                                                    line_buffering=True)


# ------------------------------------------------------------------ tìm CLI
def find_cli(backend: str) -> str | None:
    p = shutil.which(backend)
    if p:
        return p
    cands = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            cands += [Path(appdata) / "npm" / f"{backend}.cmd"]
        cands += [Path.home() / ".local" / "bin" / f"{backend}.exe"]
    else:
        cands += [Path.home() / ".local" / "bin" / backend, Path.home() / ".npm-global" / "bin" / backend]
    for c in cands:
        if c.exists():
            return str(c)
    return None


def clean_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    for k in _BILLING_ENV:
        env.pop(k, None)
    env.update({"NO_COLOR": "1", "FORCE_COLOR": "0", "PYTHONIOENCODING": "utf-8"})
    env.update(extra or {})
    return env


AUTO_NOTE = ("[KLACUT – chạy nền từ tab Agent AI: KHÔNG có hộp duyệt kế hoạch. Người dùng đã đồng ý cho bạn làm luôn: "
             "tự lên kế hoạch rồi thực hiện ngay bằng công cụ klacut (mọi thay đổi Hoàn tác được), không dừng lại xin "
             "duyệt; chỉ hỏi lại khi yêu cầu thật sự mơ hồ. Các công cụ klacut (text_add, mg_add, clip_*, captions_*, "
             "od_generate, od_place…) ĐÃ ĐƯỢC CẤP QUYỀN SỬA dự án — gọi trực tiếp, không cần quyền ghi file; "
             "KHÔNG tự sửa project.json bằng lệnh shell. Xong thì kiểm tra bằng timeline_show và tóm tắt ngắn.]\n\n")


DEV_NOTE = ("[KLACUT – CHẾ ĐỘ SỬA APP (chạy từ tab Agent AI). Bạn đang sửa MÃ NGUỒN của chính ứng dụng KLACUT "
            "(PySide6, giao diện tối) trong thư mục hiện tại. Quy tắc bắt buộc:\n"
            "1. Màu / font lấy từ klacut/gui/theme.py (T.C), icon từ klacut/gui/icons.py (thêm SVG vào dict SVG nếu cần).\n"
            "2. GIỮ NGUYÊN mọi chức năng; không đổi tên / xóa thuộc tính, hàm, signal mà file khác hoặc tests/ đang dùng "
            "(grep trước khi đổi). Không sửa logic khi chỉ được yêu cầu sửa giao diện.\n"
            "3. Không đặt stylesheet trần (vd setStyleSheet('background:transparent;')) lên widget có con — luôn dùng #objectName.\n"
            "4. Phải đẹp ở cửa sổ 1366x768 và 1920x1080, DPI 100/125/150%: không chồng nút, không cắt chữ, không tràn ngang.\n"
            "5. Chữ tiếng Việt có dấu. Không thêm thư viện. Không git commit / checkout / reset (app tự quản lý nhánh).\n"
            "6. KHÔNG tự chạy Python / test (sandbox chặn) — app KLACUT sẽ tự chạy kiểm thử + chụp màn hình rồi gửi kết quả "
            "cho bạn. Tự soát cú pháp bằng cách đọc lại code.\n"
            "7. Xong thì tóm tắt ngắn: file đã sửa, thay đổi chính.]\n\n")


def repo_root() -> Path | None:
    """Thư mục mã nguồn KLACUT (có .git) — chỉ khi chạy từ mã nguồn, KHÔNG có ở bản cài .exe."""
    if getattr(sys, "frozen", False):
        return None
    root = Path(__file__).resolve().parents[1]
    return root if (root / ".git").exists() and (root / "klacut" / "gui").is_dir() else None


def guide_text(project: str | Path) -> str:
    """Lời dặn đầu cuộc: 2 skill lõi (làm đúng yêu cầu, học tham chiếu) + danh sách skill (đọc khi cần)."""
    from .agent_skills import guide
    return guide(project)


# ------------------------------------------------------------------ tham chiếu (ảnh / video mẫu)
def prepare_refs(project: str | Path, paths: list[str], stamp: str | None = None) -> tuple[str, list[str]]:
    """Chép ảnh + trích khung hình chính / số đo nhịp của video vào <dự án>/agent_refs/<thời điểm>/ (không sửa
    file gốc). Trả (đoạn mô tả gắn vào yêu cầu, danh sách ảnh để đính kèm trực tiếp cho Codex)."""
    import time
    from .opendesign import refs as RF
    if not paths:
        return "", []
    imgs = [p for p in paths if Path(p).suffix.lower() in RF.IMAGE_OK | RF.IMAGE_CONVERT]
    vids = [p for p in paths if Path(p).suffix.lower() in RF.VIDEO_EXT]
    job = Path(project) / "agent_refs" / (stamp or time.strftime("%Y%m%d_%H%M%S"))
    r = RF.prepare(job, imgs, vids)
    try:
        (job / "refs.json").write_text(json.dumps({"sources": {**{x["file"]: x["source"] for x in r["images"]},
                                                               **{v["dir"]: v["source"] for v in r["videos"]}},
                                                   "paths": {v["dir"]: str(Path(p).resolve()) for v, p in zip(r["videos"], vids)}},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass                                               # chỉ là ghi chú tên file gốc cho ref_view, thiếu không sao
    ab = lambda rel: str((job / rel).resolve())                           # noqa: E731
    lines = ["", "THAM CHIẾU người dùng đính kèm (chỉ học PHONG CÁCH — không chép logo, tên thương hiệu, chữ, "
             f"người trong mẫu). Làm theo skill hoc-tham-chieu: gọi công cụ ref_view (set=\"{job.name}\") để XEM khung "
             "hình + số đo trước khi dựng, cuối cùng so lại bằng timeline_frames. Các file:"]
    attach: list[str] = []
    for x in r["images"]:
        lines.append(f"- Ảnh mẫu `{x['source']}`: {ab(x['file'])} — học màu sắc, bố cục, kiểu chữ, đồ họa.")
        attach.append(ab(x["file"]))
    for src, v in zip(vids, r["videos"]):
        f = v["facts"]
        pace = f"dài {f.get('duration')} s, {f.get('shots')} cảnh, mỗi cảnh trung bình {f.get('shot_avg')} s"
        if f.get("bpm"):
            pace += f", nhạc ~{f['bpm']} BPM"
        frames = ", ".join(f"{ab(x['file'])} ({x['t']:.2f}s)" for x in v["frames"])
        lines.append(f"- Video mẫu `{v['source']}` ({pace}). Khung hình chính theo thứ tự thời gian: {frames}"
                     + (f"; ảnh tổng quan: {ab(v['sheet'])}" if v.get("sheet") else "")
                     + f"; số đo nhịp dựng: {ab(v['dir'] + '/facts.json')}. File gốc: {src} — có thể dùng công cụ "
                     "reference_add(source=file gốc) để đưa vào dự án làm mẫu nhịp cắt. Học nhịp cắt, chuyển cảnh, "
                     "chữ & đồ họa chuyển động, phụ đề.")
        attach.append(ab(v["sheet"]) if v.get("sheet") else ab(v["frames"][0]["file"]))
    od = []
    if imgs:
        od.append("ref_images=" + json.dumps([str(Path(p)) for p in imgs], ensure_ascii=False))
    if vids:
        od.append("ref_videos=" + json.dumps([str(Path(p)) for p in vids], ensure_ascii=False))
    lines.append("- Nếu làm đồ họa / intro / thumbnail bằng Open Design (od_generate) thì truyền luôn " + ", ".join(od)
                 + " để Open Design dùng cùng tham chiếu; xong dùng od_place đưa lên timeline.")
    return "\n".join(lines), attach


# ------------------------------------------------------------------ dựng lệnh
def codex_command(exe: list[str], project: str | Path, resume: str | None, images: list[str] | None = None) -> list[str]:
    """codex exec [-C dir] - ; nối tiếp: codex exec resume [OPTIONS] <id> -  (resume KHÔNG nhận -C: thư mục làm
    việc lấy từ cwd của tiến trình, Runner đã đặt cwd = thư mục dự án). Ảnh đính kèm: --image=<file> (mỗi file 1
    lần, bỏ file có dấu phẩy vì Codex tách theo dấu phẩy) rồi '--' trước các đối số vị trí."""
    img = [f"--image={p}" for p in (images or []) if "," not in p]
    # Mặc định exec chạy sandbox CHỈ ĐỌC -> Codex tự cho là "không được sửa" và từ chối dựng. Cho ghi trong
    # thư mục dự án (cwd); -c dùng được cho cả exec lẫn resume (resume không có --sandbox).
    sb = ["-c", 'sandbox_mode="workspace-write"']
    if resume:
        return exe + ["exec", "resume", "--skip-git-repo-check", "--json"] + sb + img + ["--", resume, "-"]
    return exe + ["exec", "--skip-git-repo-check", "--json", "-C", str(Path(project).resolve())] + sb + img + ["--", "-"]


def claude_dev_command(exe: list[str], resume: str | None) -> list[str]:
    """Claude Code sửa mã nguồn: chỉ công cụ đọc / sửa file (không chạy lệnh), tự nhận sửa file."""
    cmd = exe + ["-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
                 "--allowedTools", "Read,Edit,Write,Glob,Grep,MultiEdit"]
    return cmd + (["--resume", resume] if resume else [])


def claude_command(exe: list[str], mcp_config: str | Path, resume: str | None) -> list[str]:
    cmd = exe + ["-p", "--output-format", "stream-json", "--verbose", "--mcp-config", str(mcp_config),
                 "--allowedTools", "mcp__klacut,Skill,Read"]
    return cmd + (["--resume", resume] if resume else [])


def agy_command(exe: list[str], resume: str | None, dev: bool = False) -> list[str]:
    """Antigravity CLI chế độ headless; lời nhắn nối vào cuối bằng -p <text> (Runner._run_once).
    Chạy nền không có ai bấm duyệt -> tự duyệt công cụ; bật --sandbox để lệnh terminal bị giới hạn."""
    cmd = exe + ["--output-format", "stream-json", "--dangerously-skip-permissions", "--sandbox"]
    return cmd + (["--conversation", resume] if resume else [])


def write_agy_mcp_config(project: str | Path) -> Path:
    """MCP klacut cho Antigravity: <dự án>/.agents/mcp_config.json (giữ nguyên server khác nếu người dùng đã thêm)."""
    cmd, env = mcp_command(project)
    srv = {"command": cmd[0], "args": cmd[1:]}
    if env:
        srv["env"] = env
    path = Path(project) / ".agents" / "mcp_config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            path.replace(path.with_suffix(".json.hong"))      # file hỏng: giữ lại bản cũ, ghi bản mới
            cfg = {}
    cfg.setdefault("mcpServers", {})["klacut"] = srv
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def write_claude_mcp_config(project: str | Path, path: Path | None = None) -> Path:
    cmd, env = mcp_command(project)
    srv = {"type": "stdio", "command": cmd[0], "args": cmd[1:]}
    if env:
        srv["env"] = env
    path = path or Path(tempfile.gettempdir()) / "klacut_claude_mcp.json"
    path.write_text(json.dumps({"mcpServers": {"klacut": srv}}, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


# ------------------------------------------------------------------ đọc đầu ra -> sự kiện
def _short(v, n=400) -> str:
    if isinstance(v, list):
        v = " ".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in v)
    elif isinstance(v, dict):
        v = v.get("text") or json.dumps(v, ensure_ascii=False)
    return str(v or "")[:n]


def _tool_name(n: str) -> str:
    return n.split("__", 2)[-1] if n.startswith("mcp__") else n


def _reset_text(ts) -> str:
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(int(ts)).strftime("%H:%M ngày %d/%m")
    except Exception:
        return ""


def limit_message(who: str, reset: str = "") -> str:
    other = " / ".join(n for n in ("Codex (ChatGPT)", "Claude Code", "Antigravity") if n != who)
    return (f"Tài khoản {who} đã HẾT LƯỢT dùng trong khung giờ hiện tại"
            + (f" — mở lại lúc {reset}" if reset else "") + f". Chờ tới giờ đó rồi bấm Gửi lại, hoặc đổi 'Chạy bằng' "
            f"sang {other}. Lưu ý: Open Design cũng dùng tài khoản Claude nên hết lượt cùng lúc.")


_LIMIT_RE = re.compile(r"usage limit|hit your .*limit|rate.?limit|out of (usage )?credits|quota", re.I)


def parse_claude(line: str, st: dict) -> list[tuple[str, dict]]:
    try:
        d = json.loads(line)
    except Exception:
        return [("info", {"text": line})] if line.strip() else []
    t, out = d.get("type"), []
    if d.get("session_id"):
        st["session"] = d["session_id"]
    if t == "rate_limit_event":
        info = d.get("rate_limit_info") or {}
        if info.get("status") == "rejected" and not st.get("limit"):
            st["limit"] = True
            out.append(("error", {"text": limit_message("Claude Code", _reset_text(info.get("resetsAt")))}))
        return out
    if d.get("error") == "rate_limit" or d.get("api_error_status") == 429:
        if not st.get("limit"):
            st["limit"] = True
            out.append(("error", {"text": limit_message("Claude Code")}))
        st["done"] = True
        return out
    if t == "system" and d.get("subtype") == "init":
        for s in d.get("mcp_servers") or []:
            if s.get("name") == "klacut" and s.get("status") not in ("connected", None):
                out.append(("error", {"text": f"Claude Code không nối được KLACUT (MCP: {s.get('status')})."}))
    elif t == "assistant":
        for c in (d.get("message") or {}).get("content") or []:
            if c.get("type") == "text" and c.get("text", "").strip():
                out.append(("text", {"text": c["text"].strip()}))
            elif c.get("type") == "tool_use":
                out.append(("tool", {"name": _tool_name(c.get("name", "")), "args": c.get("input") or {}}))
    elif t == "user":
        for c in (d.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_result":
                out.append(("result", {"ok": not c.get("is_error"), "content": _short(c.get("content"))}))
    elif t == "result":
        st["done"] = True
        if d.get("is_error") or (d.get("subtype") or "success") != "success":
            msg = str(d.get("result") or d.get("subtype") or "Claude Code báo lỗi")
            if _LIMIT_RE.search(msg) or d.get("api_error_status") == 429:
                if not st.get("limit"):
                    st["limit"] = True
                    out.append(("error", {"text": limit_message("Claude Code")}))
            else:
                st["reported"] = True
                out.append(("error", {"text": _short(msg, 800)}))
    return out


_MODEL_RE = re.compile(r"model is not supported when using Codex with a ChatGPT account|model_not_found|"
                       r"model_not_in_accessible_catalog", re.I)


def codex_model_message(raw: str) -> str:
    m = re.search(r"The '([^']+)' model", raw)
    name = m.group(1) if m else "đang chọn"
    return (f"Model '{name}' trong cấu hình Codex KHÔNG dùng được với tài khoản ChatGPT của bạn.\n"
            "Cách sửa (1 lần): bấm 'Tài khoản' > 'Mở CMD dùng Codex tại dự án này' → trong cửa sổ Codex gõ  /model  "
            "→ chọn model có sẵn cho tài khoản (thường là mục đầu, có chữ default / recommended) → gõ  /exit  → quay lại "
            "đây bấm Gửi.\n(Hoặc sửa dòng  model = \"…\"  trong file  %USERPROFILE%\\.codex\\config.toml.)")


def parse_codex(line: str, st: dict) -> list[tuple[str, dict]]:
    try:
        d = json.loads(line)
    except Exception:
        return [("info", {"text": line})] if line.strip() else []
    if not isinstance(d, dict):
        return []
    if _MODEL_RE.search(line):                         # model không có trong gói ChatGPT -> báo 1 lần, dễ hiểu
        if not st.get("model_err"):
            st["model_err"] = st["reported"] = True
            return [("error", {"text": codex_model_message(line)})]
        return []
    t, out = d.get("type") or "", []
    item0 = d.get("item") or {}
    if (item0.get("type") == "error" or t == "error") and "Model metadata for" in line:
        return []                                      # cảnh báo phụ của Codex khi model lạ — lỗi chính báo ở trên
    if t == "thread.started" and d.get("thread_id"):
        st["session"] = d["thread_id"]
    item = d.get("item") or {}
    it = item.get("type") or item.get("item_type") or ""
    if t == "item.started" and it == "mcp_tool_call":
        out.append(("tool", {"name": item.get("tool", ""), "args": item.get("arguments") or {}}))
    elif t == "item.completed":
        if it in ("agent_message", "assistant_message") and (item.get("text") or "").strip():
            out.append(("text", {"text": item["text"].strip()}))
        elif it == "mcp_tool_call":
            err = item.get("error") or item.get("status") == "failed"
            out.append(("result", {"ok": not err, "content": _short(item.get("result") or item.get("error") or "")}))
        elif it == "command_execution":
            out.append(("info", {"text": "$ " + _short(item.get("command"), 200)}))
        elif it == "file_change":
            for ch in item.get("changes") or []:
                out.append(("tool", {"name": "sửa file", "args": {"file": ch.get("path", ""), "kind": ch.get("kind", "")}}))
        elif it == "error":
            out.append(("error", {"text": _short(item.get("message"), 800)}))
    elif t in ("turn.failed", "error"):
        err = d.get("error")
        msg = d.get("message") or (err.get("message") if isinstance(err, dict) else err)
        if _LIMIT_RE.search(str(msg or "")):
            if not st.get("limit"):
                st["limit"] = True
                out.append(("error", {"text": limit_message("Codex (ChatGPT)")}))
        else:
            st["reported"] = True
            out.append(("error", {"text": _short(msg or line, 800)}))
    elif t == "turn.completed":
        st["done"] = True
    msg = d.get("msg")                                     # định dạng cũ: {"msg": {"type": ...}}
    if isinstance(msg, dict):
        mt = msg.get("type")
        if mt == "agent_message" and msg.get("message"):
            out.append(("text", {"text": msg["message"].strip()}))
        elif mt == "mcp_tool_call_begin":
            inv = msg.get("invocation") or {}
            out.append(("tool", {"name": inv.get("tool", ""), "args": inv.get("arguments") or {}}))
        elif mt == "mcp_tool_call_end":
            out.append(("result", {"ok": "Err" not in json.dumps(msg.get("result"))[:10],
                                   "content": _short(json.dumps(msg.get("result"), ensure_ascii=False))}))
        elif mt == "error":
            out.append(("error", {"text": _short(msg.get("message"), 800)}))
    return out


def _agy_tool(n: str) -> str:
    n = str(n or "")
    for pre in ("mcp__klacut__", "mcp_klacut_", "klacut__", "klacut/", "klacut."):
        if n.startswith(pre):
            return n[len(pre):]
    return n


def parse_agy(line: str, st: dict) -> list[tuple[str, dict]]:
    """Antigravity CLI --output-format stream-json: event = init | step_update | result."""
    try:
        d = json.loads(line)
    except Exception:
        return [("info", {"text": line})] if line.strip() else []
    if not isinstance(d, dict):
        return []
    ev, out = d.get("event"), []
    if d.get("conversation_id"):
        st["session"] = d["conversation_id"]
    if ev == "step_update":
        su = d.get("step_update") or {}
        if su.get("conversation_id"):
            st["session"] = su["conversation_id"]
        typ, state, idx = su.get("step_type"), su.get("state"), su.get("step_index")
        if typ == "agent_response":
            delta = su.get("text_delta")
            if delta is None:
                delta = (su.get("agent_response") or {}).get("text_delta") or ""
            buf = st.setdefault("buf", {})
            buf[idx] = buf.get(idx, "") + str(delta or "")
            if state == "DONE" and buf.get(idx, "").strip():
                out.append(("text", {"text": buf.pop(idx).strip()}))
                st["texted"] = True
        elif typ == "tool":
            ti = su.get("tool_info") or {}
            started = st.setdefault("tools", set())
            if idx not in started:
                started.add(idx)
                out.append(("tool", {"name": _agy_tool(ti.get("name")), "args": ti.get("parameters") or {}}))
            if state == "DONE":
                out.append(("result", {"ok": not ti.get("error"), "content": _short(ti.get("error") or ti.get("output"))}))
    elif ev == "result":
        r = d.get("result") or {}
        if r.get("conversation_id"):
            st["session"] = r["conversation_id"]
        st["done"] = True
        for k in sorted((st.get("buf") or {}), key=lambda x: (x is None, x)):
            if st["buf"][k].strip():
                out.append(("text", {"text": st["buf"][k].strip()}))
                st["texted"] = True
        st["buf"] = {}
        if not st.get("texted") and (r.get("response") or "").strip():
            out.append(("text", {"text": r["response"].strip()}))
        status = r.get("status") or "SUCCESS"
        if status != "SUCCESS":
            msg = str(r.get("error") or status)
            if _LIMIT_RE.search(msg):
                if not st.get("limit"):
                    st["limit"] = True
                    out.append(("error", {"text": limit_message("Antigravity")}))
            elif status != "CANCELED":
                st["reported"] = True
                out.append(("error", {"text": "Antigravity: " + _short(msg, 800)}))
    return out


# ------------------------------------------------------------------ chạy
class Runner:
    """1 lượt chat. state (dict của GUI) giữ id phiên để lượt sau nói tiếp được: {backend: id, 'primed_'+backend}."""

    def __init__(self, backend: str, project: str | Path, on_event, state: dict | None = None,
                 exe: list[str] | None = None, dev: bool = False):
        if backend not in ACCOUNT_BACKENDS:
            raise ValueError(backend)
        self.dev = dev                                     # True = sửa mã nguồn KLACUT (project = thư mục repo)
        self.backend, self.project, self.on_event = backend, Path(project), on_event
        self.state = state if state is not None else {}
        self.exe = exe
        self.images: list[str] = []
        self._st: dict = {}
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self._lock = threading.Lock()

    def _exe(self) -> list[str]:
        if self.exe:
            return list(self.exe)
        p = find_cli(self.backend)
        if not p:
            raise RuntimeError(INSTALL_HINT[self.backend])
        return [p]

    def build(self, resume: str | None) -> tuple[list[str], dict]:
        exe = self._exe()
        if self.dev:
            if self.backend == "codex":
                return codex_command(exe, self.project, resume, self.images), clean_env()
            if self.backend == "agy":
                return agy_command(exe, resume, dev=True), clean_env()
            return claude_dev_command(exe, resume), clean_env()
        try:
            from .agent_skills import install
            install(self.project)                          # skill chuẩn SKILL.md vào .agents/skills + .claude/skills
        except OSError as e:
            self.on_event("info", {"text": f"Không chép được skill vào dự án ({e}) — vẫn chạy với hướng dẫn gửi kèm."})
        if self.backend == "agy":
            write_agy_mcp_config(self.project)
            return agy_command(exe, resume), clean_env()
        if self.backend == "codex":
            from .cli import setup_codex
            setup_codex(str(self.project))                # ghi ~/.codex/config.toml (MCP klacut trỏ dự án này)
            return codex_command(exe, self.project, resume, self.images), clean_env()
        cfg = write_claude_mcp_config(self.project)
        return claude_command(exe, cfg, resume), clean_env()

    @property
    def _skey(self) -> str:
        return self.backend + ("_dev" if self.dev else "")

    def run(self, text: str, refs: list[str] | None = None) -> int:
        if self.dev:
            return self._run_dev(text, refs)
        self.images = []
        if refs:
            self.on_event("info", {"text": f"Đang chuẩn bị {len(refs)} tham chiếu (khung hình chính, nhịp dựng)…"})
            block, self.images = prepare_refs(self.project, refs)
            text += "\n" + block
        resume = self.state.get(self.backend)
        text = AUTO_NOTE + text
        prompt = text
        if not resume:                                     # cuộc mới: kèm 2 skill lõi + danh sách skill
            prompt = guide_text(self.project) + "\n\n---\nYÊU CẦU CỦA NGƯỜI DÙNG:\n" + text
        rc, out = self._run_once(prompt, resume)
        if rc and resume and not self.cancelled and not self._st.get("limit") and re.search(r"unexpected argument|unrecognized|No conversation found|"
                                                              r"not found|invalid", out, re.I):
            self.state.pop(self.backend, None)             # phiên cũ hỏng / CLI cũ không có resume -> chạy phiên mới
            self.on_event("info", {"text": "Không nối tiếp được cuộc cũ — bắt đầu cuộc mới."})
            prompt = guide_text(self.project) + "\n\n---\nYÊU CẦU CỦA NGƯỜI DÙNG:\n" + text
            rc, out = self._run_once(prompt, None)
        if rc and not self.cancelled and not self._st.get("limit") and not self._st.get("reported"):
            plain = [x for x in out.strip().splitlines() if not x.lstrip().startswith(("{", "["))]   # bỏ dòng JSON thô
            name = NAMES[self.backend]
            if _LIMIT_RE.search("\n".join(plain)):
                self.on_event("error", {"text": limit_message(NAMES[self.backend])})
            else:
                tail = "\n".join(plain[-6:])
                hint = ""
                if re.search(r"not logged in|please run /login|log ?in required|unauthori[sz]ed|\b401\b|invalid api key",
                             "\n".join(plain), re.I):
                    hint = "\nCó thể chưa đăng nhập: bấm 'Tài khoản' > Đăng nhập rồi thử lại."
                self.on_event("error", {"text": f"{name} dừng (mã {rc})." + (f"\n{tail}" if tail else "") + hint})
        if self.cancelled:
            self.on_event("info", {"text": "Đã dừng."})
        return rc

    def _run_dev(self, text: str, refs: list[str] | None) -> int:
        """Sửa mã nguồn: ảnh đính kèm gửi thẳng (Codex --image, Claude đọc file); video không dùng."""
        imgs = [str(Path(p).resolve()) for p in (refs or []) if Path(p).suffix.lower() in
                (".png", ".jpg", ".jpeg", ".webp", ".gif")]
        self.images = imgs
        if imgs:
            text += "\n\nẢnh đính kèm (ảnh mẫu / ảnh chụp kiểm thử): " + "; ".join(imgs)
            if self.backend == "claude":
                text += "\n(Dùng công cụ Read để xem các ảnh trên.)"
        if refs and len(imgs) < len(refs):
            self.on_event("info", {"text": "Chế độ Sửa app chỉ gửi ẢNH; video tham chiếu được bỏ qua."})
        resume = self.state.get(self._skey)
        prompt = DEV_NOTE + text
        rc, out = self._run_once(prompt, resume)
        if rc and resume and not self.cancelled and not self._st.get("limit") and re.search(
                r"unexpected argument|unrecognized|No conversation found|not found|invalid", out, re.I):
            self.state.pop(self._skey, None)
            self.on_event("info", {"text": "Không nối tiếp được cuộc cũ — bắt đầu cuộc mới."})
            rc, out = self._run_once(prompt, None)
        if rc and not self.cancelled and not self._st.get("limit") and not self._st.get("reported"):
            plain = [x for x in out.strip().splitlines() if not x.lstrip().startswith(("{", "["))]
            if _LIMIT_RE.search("\n".join(plain)):
                self.on_event("error", {"text": limit_message(NAMES[self.backend])})
            else:
                self.on_event("error", {"text": f"Dừng (mã {rc})." + ("\n" + "\n".join(plain[-6:]) if plain else "")})
        if self.cancelled:
            self.on_event("info", {"text": "Đã dừng."})
        return rc

    def _run_once(self, prompt: str, resume: str | None) -> tuple[int, str]:
        cmd, env = self.build(resume)
        st: dict = {}
        parse = {"codex": parse_codex, "claude": parse_claude, "agy": parse_agy}[self.backend]
        raw: list[str] = []
        stdin_text = prompt
        if self.backend == "agy":                          # Antigravity nhận lời nhắn qua -p <text>
            arg = prompt
            if cmd[0].lower().endswith((".cmd", ".bat")):  # qua cmd.exe: xuống dòng cắt lệnh, dấu " đảo trạng thái
                arg = " ".join(prompt.split()).replace('"', "'")   # ngoặc làm | & lộ ra -> đổi " thành ' cho an toàn
            cmd = cmd + ["-p", arg]
            stdin_text = None
        with self._lock:
            if self.cancelled:
                return 1, ""
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         cwd=str(self.project), env=env, creationflags=NO_WINDOW,
                                         encoding="utf-8", errors="replace", bufsize=1)
        if stdin_text is not None:
            try:
                self.proc.stdin.write(stdin_text)
                self.proc.stdin.close()
            except OSError:
                pass
        for line in self.proc.stdout:
            line = _ANSI.sub("", line.rstrip("\r\n"))
            if not line.strip():
                continue
            raw.append(line)
            for kind, d in parse(line, st):
                if kind == "info" and len(d.get("text", "")) > 300:
                    d["text"] = d["text"][:300] + "…"
                self.on_event(kind, d)
        rc = self.proc.wait()
        self.proc.stdout.close()
        self._st = st
        if st.get("session"):
            self.state[self._skey] = st["session"]
        return rc, "\n".join(raw[-40:])

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            p = self.proc
        if p and p.poll() is None:
            if os.name == "nt":                            # .cmd -> node -> ... : giết cả cây tiến trình
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                               creationflags=NO_WINDOW)
            else:
                p.kill()


# ------------------------------------------------------------------ đăng nhập / mở cửa sổ lệnh
def open_login(backend: str) -> str:
    """Mở cửa sổ CMD để người dùng tự đăng nhập (KLACUT không thấy mật khẩu / mã đăng nhập)."""
    if not find_cli(backend):
        raise RuntimeError(INSTALL_HINT[backend])
    if backend == "codex":
        line = "echo Dang nhap Codex: chon 'Sign in with ChatGPT' tren trinh duyet. & codex login"
    elif backend == "agy":
        line = "echo Dang nhap Antigravity: dang nhap tai khoan Google tren trinh duyet, xong go /exit de thoat. & agy"
    else:
        line = "echo Dang nhap Claude Code: neu chua dang nhap se hien huong dan; da vao roi thi go /login de doi tai khoan, /exit de thoat. & claude"
    return _open_console(line, None)


def open_shell(backend: str, project: str | Path) -> str:
    """Mở CMD tại thư mục dự án, KLACUT đã nối sẵn vào Codex / Claude Code / Antigravity (kèm skill trong dự án)."""
    if not find_cli(backend):
        raise RuntimeError(INSTALL_HINT[backend])
    from .agent_skills import install
    install(project)
    if backend == "codex":
        from .cli import setup_codex
        setup_codex(str(project))
        line = "codex"
    elif backend == "agy":
        write_agy_mcp_config(project)
        line = "agy"
    else:
        cfg = write_claude_mcp_config(project)
        line = f'claude --mcp-config "{cfg}" --allowedTools mcp__klacut,Skill,Read'
    return _open_console(line, project)


def _open_console(line: str, cwd) -> str:
    env = clean_env()
    if os.name == "nt":
        subprocess.Popen(["cmd.exe", "/k", line], cwd=str(cwd) if cwd else None, env=env,
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
    else:
        subprocess.Popen(["x-terminal-emulator", "-e", "bash", "-lc", line], cwd=str(cwd) if cwd else None, env=env)
    return line


def login_status(backend: str) -> str | None:
    """Codex có lệnh kiểm tra; Claude Code / Antigravity thì không (trả None = không biết)."""
    exe = find_cli(backend)
    if not exe:
        return "chưa cài"
    if backend != "codex":
        return None
    try:
        p = subprocess.run([exe, "login", "status"], capture_output=True, text=True, timeout=20, env=clean_env(),
                           creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except Exception:
        return None
    txt = (p.stdout + p.stderr).strip()
    return ("đã đăng nhập" if p.returncode == 0 else "chưa đăng nhập") + (f" ({txt.splitlines()[-1][:80]})" if txt else "")
