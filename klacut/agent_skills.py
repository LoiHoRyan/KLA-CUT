"""Skill cho agent chạy bằng tài khoản (Codex, Claude Code, Antigravity) theo chuẩn Agent Skills (SKILL.md).

Nguồn duy nhất: klacut/skills/*.md. Trước mỗi lượt chat, app chép vào thư mục DỰ ÁN (cwd của agent):
  <dự án>/.agents/skills/<tên>/SKILL.md   -> Codex + Antigravity đọc
  <dự án>/.claude/skills/<tên>/SKILL.md   -> Claude Code đọc
Agent chỉ thấy tên + mô tả, cần thì mới đọc cả skill (không nhồi 35 KB hướng dẫn vào mỗi lời nhắn).
Hai skill lõi (làm đúng yêu cầu, học tham chiếu) vẫn gửi kèm lời nhắn đầu của mỗi cuộc để chắc chắn được dùng."""
from __future__ import annotations

import re
from pathlib import Path

from .skills import SKILL_DIR

CORE = ("lam-dung-yeu-cau", "hoc-tham-chieu")
TARGETS = (".agents/skills", ".claude/skills")
MARK = ".klacut"                                   # đánh dấu thư mục skill do KLACUT tạo (chỉ dọn những thư mục này)
_FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)


def parse(text: str, stem: str) -> dict:
    meta, body = {}, text
    m = _FM.match(text)
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    name = re.sub(r"[^a-z0-9-]+", "-", (meta.get("name") or stem).lower()).strip("-") or stem
    desc = meta.get("description") or next((x.strip("# ").strip() for x in body.splitlines() if x.strip()), name)
    return {"name": name, "description": " ".join(desc.split())[:1000], "body": body.strip() + "\n"}


def load_builtin() -> list[dict]:
    out = [parse(f.read_text(encoding="utf-8"), f.stem) for f in sorted(SKILL_DIR.glob("*.md"))]
    order = {n: i for i, n in enumerate(CORE + ("edit-workflow",))}
    return sorted(out, key=lambda s: (order.get(s["name"], 99), s["name"]))


def load() -> list[dict]:
    """Skill đang BẬT: có sẵn + của người dùng (~/.klacut/skills, trùng tên thì của người dùng thắng).
    Skill lõi luôn bật."""
    try:
        from . import skill_store as SS
        off, mine = SS.disabled(), {s["name"]: s for s in SS.user_skills()}
    except Exception:  # noqa: BLE001 — kho skill người dùng lỗi không được làm hỏng agent
        off, mine = set(), {}
    out = [mine.pop(s["name"], s) for s in load_builtin()]
    out += list(mine.values())
    return [s for s in out if s["name"] in CORE or s["name"] not in off]


def skill_md(s: dict) -> str:
    desc = s["description"].replace("\n", " ")
    return f"---\nname: {s['name']}\ndescription: {desc}\n---\n{s['body']}"


def install(project: str | Path) -> dict:
    """Chép skill vào dự án (chỉ ghi file khác nội dung). Thư mục skill cũ do KLACUT tạo mà nay không còn -> gỡ.
    Không đụng skill người dùng tự đặt (không có dấu .klacut)."""
    project = Path(project)
    skills = load()
    names = {s["name"] for s in skills}
    written = 0
    for t in TARGETS:
        base = project / t
        for s in skills:
            d = base / s["name"]
            f = d / "SKILL.md"
            txt = skill_md(s)
            if d.is_dir() and not (d / MARK).exists() and f.exists():
                continue                            # người dùng tự tạo skill trùng tên -> giữ của họ
            d.mkdir(parents=True, exist_ok=True)
            if not f.exists() or f.read_text(encoding="utf-8") != txt:
                tmp = f.with_suffix(".tmp")
                tmp.write_text(txt, encoding="utf-8")
                tmp.replace(f)
                written += 1
            src = s.get("dir")                       # skill người dùng: chép kèm file .md tham khảo
            if src:
                for extra in Path(src).glob("*.md"):
                    if extra.name == "SKILL.md":
                        continue
                    t2 = extra.read_text(encoding="utf-8")
                    g = d / extra.name
                    if not g.exists() or g.read_text(encoding="utf-8") != t2:
                        g.write_text(t2, encoding="utf-8")
                        written += 1
                for old in d.glob("*.md"):
                    if old.name != "SKILL.md" and not (Path(src) / old.name).exists():
                        old.unlink()
            (d / MARK).write_text("Tạo bởi KLACUT — sửa skill ở klacut/skills/ (file này sẽ bị ghi lại).\n",
                                  encoding="utf-8")
        if base.is_dir():
            for d in base.iterdir():
                if d.is_dir() and (d / MARK).exists() and d.name not in names:
                    for x in d.iterdir():
                        x.unlink()
                    d.rmdir()
    return {"skills": len(skills), "written": written, "dirs": [str(project / t) for t in TARGETS]}


def index_text() -> str:
    return "\n".join(f"- `{s['name']}`: {s['description']}" for s in load() if s["name"] not in CORE)


def core_text() -> str:
    by = {s["name"]: s for s in load()}
    return "\n\n".join(by[n]["body"] for n in CORE if n in by)


def guide(project: str | Path | None = None) -> str:
    """Hướng dẫn gọn gửi kèm lời nhắn ĐẦU của mỗi cuộc (Codex / Claude / Antigravity)."""
    where = f" (dự án đã mở sẵn: {Path(project).resolve()})" if project else ""
    return ("Bạn đang điều khiển trình dựng video KLACUT qua các công cụ MCP `klacut`" + where + ". Chỉ sửa dự án "
            "bằng các công cụ đó, không tự sửa project.json. Trả lời tiếng Việt có dấu.\n\n"
            "LUÔN làm theo 2 skill lõi dưới đây (đã có đủ nội dung). Các skill khác nằm trong thư mục skills của dự án "
            "(.agents/skills hoặc .claude/skills) — đọc skill phù hợp thể loại trước khi làm:\n" + index_text()
            + "\n\n" + core_text())
