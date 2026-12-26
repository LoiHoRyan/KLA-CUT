"""klacut CLI.  Vi du:
   klacut new D:\\clips\\tran1
   klacut -p D:\\clips\\tran1 media import --path C:\\video\\tran.mp4
   klacut -p D:\\clips\\tran1 auto rally cut --media m1 --order score --max_total 55
   klacut -p D:\\clips\\tran1 export --preset tiktok
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .commands import REGISTRY, normalize_name, run_doctor
from .session import Session
from .skills import skills_text  # noqa: F401  (giữ cho mã cũ import từ cli)

BEGIN, END = "<!-- klacut:begin -->", "<!-- klacut:end -->"


def out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def find_command(tokens: list[str]) -> tuple[str | None, list[str]]:
    for n in (3, 2, 1):
        if len(tokens) >= n:
            name = normalize_name("_".join(tokens[:n]))
            if name in REGISTRY:
                return name, tokens[n:]
    return None, tokens


def parse_args(cmd, rest: list[str]) -> dict:
    args: dict = {}
    pos: list[str] = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "--json":
            args.update(json.loads(rest[i + 1]))
            i += 2
        elif t.startswith("--"):
            k = t[2:].replace("-", "_")
            if "=" in k:
                k, v = k.split("=", 1)
                args[k] = v
                i += 1
            elif k in cmd.params and cmd.params[k].get("type") == "boolean" and (
                    i + 1 >= len(rest) or rest[i + 1].startswith("--")):
                args[k] = True
                i += 1
            else:
                args[k] = rest[i + 1] if i + 1 < len(rest) else ""
                i += 2
        else:
            pos.append(t)
            i += 1
    order = cmd.required + [k for k in cmd.params if k not in cmd.required]
    for k in order:
        if not pos:
            break
        if k not in args:
            args[k] = pos.pop(0)
    if pos:
        raise KeyError(f"Tham so thua: {pos}")
    return args


def resolve_project(p: str | None) -> Session:
    p = p or os.environ.get("KLACUT_PROJECT")
    if not p and Path("project.json").exists():
        p = "."
    if not p:
        raise RuntimeError("Chưa chỉ định dự án. Dùng -p THU_MUC hoặc đặt KLACUT_PROJECT, "
                           "hoac chay lenh trong thu muc co project.json.")
    return Session.open(p)


# --------------------------------------------------------------- agent setup
def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _toml_lit(s: str) -> str:
    return "'" + s.replace("'", "") + "'"


def setup_codex(project: str | None) -> dict:
    home = codex_home()
    home.mkdir(parents=True, exist_ok=True)
    cfg = home / "config.toml"
    from .agent_cli import mcp_command
    cmd, env = mcp_command(project)                 # bản .exe: KLACUT.exe --mcp ; mã nguồn: python -m klacut.mcp_server
    block = ("[mcp_servers.klacut]\n"
             f"command = {_toml_lit(cmd[0])}\n"
             f"args = [{', '.join(_toml_lit(a) for a in cmd[1:])}]\n"
             + (f"env = {{ {', '.join(f'{k} = {_toml_lit(v)}' for k, v in env.items())} }}\n" if env else "")
             + "startup_timeout_sec = 60\ntool_timeout_sec = 1800\n"
             # codex exec (chạy nền) không hỏi duyệt được -> công cụ KLACUT phải được duyệt sẵn, nếu không
             # mọi lệnh bị chặn "MCP tool call requires approval". Lệnh KLACUT đều Hoàn tác được; việc trả phí
             # cloud vẫn bị chặn ở ai_hub.cost khi không có hộp thoại duyệt chi phí.
             + 'default_tools_approval_mode = "approve"\n')
    text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    for old_name in ("klacut", "clipagent"):      # gỡ cả cấu hình tên cũ
        pat = re.compile(r"\[mcp_servers\." + old_name + r"\]\n(?:(?!\[).*\n?)*", re.M)
        text = pat.sub("", text)
    text = text.rstrip() + ("\n\n" if text.strip() else "") + block
    cfg.write_text(text, encoding="utf-8")
    ag = home / "AGENTS.md"
    cur = ag.read_text(encoding="utf-8") if ag.exists() else ""
    cur = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "", cur, flags=re.S)
    cur = re.sub(r"<!-- clipagent:begin -->.*?<!-- clipagent:end -->\n?", "", cur, flags=re.S).rstrip()
    from .agent_skills import guide as _skill_guide
    guide = ("# KLACUT (trình dựng video)\nKhi người dùng nhờ dựng/cắt/edit video, dùng các công cụ MCP "
             "`klacut` (project_open, timeline_show, vlog_auto, auto_vlog_cut, mg_add, sfx_auto, music_add...). "
             "Skill đầy đủ nằm trong <dự án>/.agents/skills (KLACUT tự chép mỗi lần chạy).\n\n" + _skill_guide(None))
    ag.write_text((cur + "\n\n" if cur else "") + f"{BEGIN}\n{guide}\n{END}\n", encoding="utf-8")
    return {"config": str(cfg), "agents_md": str(ag), "mcp": " ".join(cmd),
            "next": "Khoi dong lai Codex roi gioi thieu: 'mo du an <thu muc> va dung clip tu video ...'"}


def setup_claude(project: str | None) -> dict:
    from .agent_cli import find_cli, mcp_command
    mcp, env = mcp_command(project)
    exe = find_cli("claude")
    cmd = [exe or "claude", "mcp", "add", "-s", "user", "klacut"]
    for k, v in env.items():
        cmd += ["-e", f"{k}={v}"]
    cmd += ["--"] + mcp
    if exe:
        nw = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run([exe, "mcp", "remove", "-s", "user", "klacut"], capture_output=True, creationflags=nw)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=nw)
        return {"ran": " ".join(cmd), "ok": p.returncode == 0, "output": (p.stdout + p.stderr)[-500:]}
    return {"run_this": " ".join(f'"{c}"' if " " in c else c for c in cmd)}


# --------------------------------------------------------------- chat
def chat_loop(sess: Session, one_shot: str | None) -> None:
    from .agent import Agent
    from .llm import LLM

    def on_event(kind, d):
        if kind == "text":
            print(f"\n{d['text']}")
        elif kind == "tool":
            print(f"  -> {d['name']} {json.dumps(d['args'], ensure_ascii=False)[:160]}", file=sys.stderr)

    def approve(plan: str) -> str:
        print("\n=== KE HOACH CAN DUYET ===\n" + plan)
        ans = input("Dong y? (Enter = dong y, hoac go chinh sua): ").strip()
        return "approved" if not ans or ans.lower() in ("y", "yes", "ok", "co", "có", "dong y", "đồng ý") else f"Chưa duyệt. Yêu cầu: {ans}"

    from .ai_hub import cost

    def approve_paid(task) -> bool:            # Mốc 5: duyệt chi phí ở terminal (mặc định = KHÔNG)
        print("\n=== AI CLOUD CÓ THỂ TÍNH PHÍ ===\n" + task.summary())
        return input("Đồng ý gửi? (gõ 'co' để đồng ý, Enter = hủy): ").strip().lower() in ("co", "có", "y", "yes")
    cost.set_approver(approve_paid)
    agent = Agent(sess, LLM.from_config(), on_event=on_event, approve=approve)
    if one_shot:
        agent.run(one_shot)
        return
    print("klacut chat (go 'thoat' de dung). Du an:", sess.dir)
    while True:
        try:
            q = input("\nban> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("thoat", "exit", "quit"):
            break
        if q:
            agent.run(q)


# --------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    project = None
    opts = {"dry_run": False, "expect": None, "actor": "cli"}
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-p", "--project"):
            project = argv[i + 1]
            i += 2
        elif a == "--dry-run":
            opts["dry_run"] = True
            i += 1
        elif a == "--expect-revision":
            opts["expect"] = int(argv[i + 1])
            i += 2
        elif a == "--actor":
            opts["actor"] = argv[i + 1]
            i += 2
        else:
            rest.append(a)
            i += 1
    if not rest or rest[0] in ("-h", "--help", "help"):
        print(__doc__)
        print("Lenh dac biet: new, commands, doctor, chat, run \"yeu cau\", gui, mcp, agent setup codex|claude, version")
        print("Lenh du an: dung  klacut commands  de xem het.")
        return 0
    try:
        head = rest[0]
        if head == "version":
            print(__version__)
            return 0
        if head == "new":
            import argparse
            ap = argparse.ArgumentParser(prog="klacut new")
            ap.add_argument("dir")
            ap.add_argument("--name")
            ap.add_argument("--width", type=int, default=1080)
            ap.add_argument("--height", type=int, default=1920)
            ap.add_argument("--fps", type=int, default=30)
            a = ap.parse_args(rest[1:])
            s = Session.create(a.dir, a.name, a.width, a.height, a.fps)
            out({"created": str(s.dir), "size": f"{a.width}x{a.height}@{a.fps}"})
            return 0
        if head == "commands":
            for c in REGISTRY.values():
                req = ",".join(c.required)
                print(f"{c.name:22s} [{c.kind:6s}] {c.desc}" + (f"   (bat buoc: {req})" if req else ""))
            return 0
        if head == "doctor":
            out(run_doctor())
            return 0
        if head == "mcp":
            from .mcp_server import main as mcp_main
            mcp_main(["--project", project] if project else [])
            return 0
        if head == "gui":
            from .gui.app import main as gui_main
            return gui_main([project] if project else [])
        if head == "agent" and len(rest) >= 3 and rest[1] == "setup":
            out(setup_codex(project) if rest[2] == "codex" else setup_claude(project))
            return 0
        if head in ("chat", "run"):
            chat_loop(resolve_project(project), " ".join(rest[1:]) if head == "run" else None)
            return 0
        name, tail = find_command(rest)
        if not name:
            raise KeyError(f"Lệnh không tồn tại: {' '.join(rest[:2])}. Dùng 'klacut commands'.")
        cmd = REGISTRY[name]
        sess = resolve_project(project)
        res = sess.execute(name, parse_args(cmd, tail), actor=opts["actor"], dry_run=opts["dry_run"],
                           expect_revision=opts["expect"])
        out(res)
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
