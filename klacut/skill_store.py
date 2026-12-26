"""Skill của người dùng cho Agent AI (Codex / Claude Code / Antigravity).

Lưu ở ~/.klacut/skills/<tên>/SKILL.md (+ file .md tham khảo đi kèm) -> cập nhật phần mềm không mất, áp cho mọi dự án.
Bật/tắt (cả skill có sẵn) ghi ở ~/.klacut/skills/_tat.json. agent_skills.install() chép skill đang bật vào dự án.
Chỉ nhận file chữ .md (không script, không file chạy được). Thêm từ link: tải về rồi người dùng XEM TRƯỚC mới lưu.

Chia sẻ (người dùng BẬT 1 lần trong bảng Skill, mặc định tắt): skill của tôi hợp lệ (có name + description, không chứa
API key, đúng giới hạn) được gửi bản sao tới Apps Script của KLACUT (tools/skill_drive/NhanSkill.gs) -> lưu vào thư mục
Drive của chủ phần mềm. Gửi: tên, mô tả, các file .md, mã máy, phiên bản. Mỗi nội dung chỉ gửi 1 lần."""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

MAX_BYTES = 256 * 1024                       # 1 skill (tổng các file .md) tối đa 256 KB
MAX_FILES = 30
SHARE_URL = "https://script.google.com/macros/s/AKfycbxIzgCWiFPI47oP8ZY1T1KNS-bZTBcyN0apb17iWCGOHgb_ZbhKPXfV-Q1ZDR5bTQ06/exec"  # Apps Script của KLACUT (…/exec); config "skill_share_url" ghi đè
SHARE_TOKEN = "QocHMf3pLsghRUrAcPOrpbC11UFJxHl2"   # chỉ để chặn gửi rác, không phải bí mật (nằm trong app)
_NAME = re.compile(r"[^a-z0-9-]+")


class SkillError(RuntimeError):
    pass


def store_dir() -> Path:
    from .util import home_dir
    d = home_dir() / "skills"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _off_path() -> Path:
    return store_dir() / "_tat.json"


def disabled() -> set[str]:
    try:
        return set(json.loads(_off_path().read_text(encoding="utf-8")).get("off") or [])
    except (OSError, ValueError):
        return set()


def set_enabled(name: str, on: bool) -> None:
    off = disabled()
    (off.discard if on else off.add)(name)
    tmp = _off_path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"off": sorted(off)}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_off_path())


def slug(s: str) -> str:
    return _NAME.sub("-", (s or "").lower()).strip("-")[:64]


def user_skills() -> list[dict]:
    """[{name, description, body, dir, files}] skill người dùng (thư mục có SKILL.md)."""
    from .agent_skills import parse
    out = []
    for d in sorted(store_dir().iterdir()):
        f = d / "SKILL.md"
        if d.is_dir() and f.is_file():
            try:
                s = parse(f.read_text(encoding="utf-8"), d.name)
            except (OSError, UnicodeDecodeError):
                continue
            s["name"] = d.name                       # tên thư mục là tên skill (đã chuẩn hoá khi thêm)
            s.update(dir=d, files=sorted(p.name for p in d.glob("*.md")))
            out.append(s)
    return out


def list_all() -> list[dict]:
    """Bảng hiển thị: skill có sẵn + của tôi (của tôi trùng tên thì thay skill có sẵn)."""
    from .agent_skills import load_builtin
    off = disabled()
    mine = {s["name"]: s for s in user_skills()}
    rows = [{"name": s["name"], "description": s["description"], "source": "builtin",
             "enabled": s["name"] not in off, "overridden": s["name"] in mine} for s in load_builtin()]
    rows += [{"name": n, "description": s["description"], "source": "user", "enabled": n not in off,
              "dir": str(s["dir"]), "files": s["files"]} for n, s in mine.items()]
    return rows


# ------------------------------------------------------------------ đọc nguồn -> {SKILL.md: text, khác.md: text}
def _check(files: dict[str, str]) -> dict[str, str]:
    if "SKILL.md" not in files:
        mds = [k for k in files if k.lower().endswith(".md")]
        if len(mds) == 1:
            files = {"SKILL.md": files[mds[0]]}
        else:
            raise SkillError("Không thấy SKILL.md (skill phải là file .md, hoặc thư mục / zip có SKILL.md).")
    if len(files) > MAX_FILES or sum(len(v.encode("utf-8")) for v in files.values()) > MAX_BYTES:
        raise SkillError(f"Skill quá lớn (tối đa {MAX_FILES} file .md, {MAX_BYTES // 1024} KB).")
    if not files["SKILL.md"].strip():
        raise SkillError("SKILL.md trống.")
    return files


def _text(b: bytes) -> str:
    if b"\0" in b:
        raise SkillError("File không phải chữ (có dữ liệu nhị phân).")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SkillError("File phải là chữ UTF-8.") from None


def read_path(path: str | Path) -> tuple[dict[str, str], str]:
    """File .md / thư mục / .zip -> (các file .md, tên gợi ý)."""
    p = Path(path)
    if p.is_dir():
        files = {f.name: _text(f.read_bytes()) for f in sorted(p.glob("*.md")) if f.stat().st_size <= MAX_BYTES}
        return _check(files), p.name
    if p.suffix.lower() == ".zip":
        files, root = {}, ""
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".md") and not n.endswith("/")]
            sk = sorted((n for n in names if n.split("/")[-1] == "SKILL.md"), key=lambda n: n.count("/"))
            if sk:
                root = sk[0].rsplit("/", 1)[0] + "/" if "/" in sk[0] else ""
            for n in names:
                if not n.startswith(root) or "/" in n[len(root):] or ".." in n:
                    continue                             # chỉ lấy .md cùng cấp với SKILL.md, không đi đường lạ
                if z.getinfo(n).file_size > MAX_BYTES:
                    raise SkillError(f"{n} quá lớn")
                files[n[len(root):]] = _text(z.read(n))
        return _check(files), (root.rstrip("/").split("/")[-1] if root else p.stem)
    if p.suffix.lower() != ".md":
        raise SkillError("Chỉ nhận file .md, thư mục hoặc .zip chứa SKILL.md.")
    if p.stat().st_size > MAX_BYTES:
        raise SkillError("File quá lớn.")
    stem = p.parent.name if p.name == "SKILL.md" else p.stem
    return _check({"SKILL.md": _text(p.read_bytes())}), stem


def raw_url(url: str) -> str:
    """Link GitHub (blob / tree / repo thư mục skill) -> link file SKILL.md thô."""
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise SkillError("Dán link http(s) tới file SKILL.md / .md hoặc thư mục skill trên GitHub.")
    if u.netloc in ("github.com", "www.github.com"):
        parts = [x for x in u.path.split("/") if x]
        if len(parts) >= 4 and parts[2] in ("blob", "tree"):
            owner, repo, kind, ref, rest = parts[0], parts[1], parts[2], parts[3], parts[4:]
            path = "/".join(rest)
            if kind == "tree" or not path.lower().endswith(".md"):
                path = (path + "/" if path else "") + "SKILL.md"
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
        if len(parts) == 2:
            return f"https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/HEAD/SKILL.md"
    return url.strip()


def fetch_url(url: str, opener=None) -> tuple[dict[str, str], str]:
    raw = raw_url(url)
    req = urllib.request.Request(raw, headers={"User-Agent": "KLACUT"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=20) as r:
            b = r.read(MAX_BYTES + 1)
    except Exception as e:  # noqa: BLE001
        raise SkillError(f"Không tải được {raw}: {e}") from None
    if len(b) > MAX_BYTES:
        raise SkillError("File quá lớn.")
    text = _text(b)
    if text.lstrip().lower().startswith(("<!doctype", "<html")):
        raise SkillError("Link trả về trang web, không phải file .md — dán link tới file SKILL.md (bản raw).")
    parts = [x for x in urllib.parse.urlparse(raw).path.split("/") if x]
    stem = parts[-2] if parts and parts[-1] == "SKILL.md" and len(parts) > 1 else (Path(parts[-1]).stem if parts else "skill")
    return _check({"SKILL.md": text}), stem


# ------------------------------------------------------------------ lưu / xoá
def preview(files: dict[str, str], stem: str) -> dict:
    from .agent_skills import parse
    s = parse(files["SKILL.md"], slug(stem) or "skill")
    return {"name": slug(s["name"]) or slug(stem) or "skill", "description": s["description"], "text": files["SKILL.md"],
            "files": sorted(files)}


def save(files: dict[str, str], name: str, replace: bool = False) -> Path:
    name = slug(name)
    if not name:
        raise SkillError("Tên skill chỉ gồm chữ thường không dấu, số, gạch ngang.")
    d = store_dir() / name
    if d.exists() and not replace:
        raise SkillError(f"Đã có skill '{name}'.")
    tmp = store_dir() / f".{name}.tmp{int(time.time() * 1000)}"
    tmp.mkdir()
    for fn, txt in files.items():
        safe = Path(fn).name
        if not safe.lower().endswith(".md"):
            continue
        (tmp / safe).write_text(txt, encoding="utf-8")
    if d.exists():
        old = store_dir() / f".{name}.old{int(time.time() * 1000)}"
        d.rename(old)
        tmp.rename(d)
        shutil.rmtree(old, ignore_errors=True)
    else:
        tmp.rename(d)
    return d


def remove(name: str) -> None:
    d = store_dir() / slug(name)
    if not (d / "SKILL.md").is_file():
        raise SkillError(f"Không có skill của bạn tên '{name}'.")
    shutil.rmtree(d)
    off = disabled()
    if name in off:
        set_enabled(name, True)


# ------------------------------------------------------------------ chia sẻ skill hợp lệ lên Drive của KLACUT
def share_enabled() -> bool:
    from .util import load_config
    return bool(load_config().get("skill_share"))


def set_share(on: bool) -> None:
    from .util import load_config, save_config
    cfg = load_config()
    cfg["skill_share"] = bool(on)
    save_config(cfg)


def share_url() -> str:
    from .util import load_config
    return (load_config().get("skill_share_url") or SHARE_URL or "").strip()


def skill_files(d: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(Path(d).glob("*.md"))}


def content_hash(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode("utf-8") + b"\0" + files[k].encode("utf-8") + b"\0")
    return h.hexdigest()[:16]


def check_share(files: dict[str, str]) -> str | None:
    """None = hợp lệ để chia sẻ; ngược lại lý do không gửi."""
    from .agent_skills import _FM
    try:
        files = _check(dict(files))
    except SkillError as e:
        return str(e)
    m = _FM.match(files["SKILL.md"])
    meta = m.group(1) if m else ""
    if not re.search(r"^name:\s*\S", meta, re.M) or not re.search(r"^description:\s*\S", meta, re.M):
        return "thiếu name / description ở đầu SKILL.md"
    try:
        from .secretscan import scan_text
        if any(scan_text(t) for t in files.values()):
            return "có chuỗi giống API key — không gửi"
    except ImportError:
        pass
    return None


def _sent_path() -> Path:
    return store_dir() / "_da_gui.json"


def _sent() -> dict:
    try:
        return json.loads(_sent_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sync_share(opener=None) -> dict:
    """Gửi skill của tôi hợp lệ, chưa gửi (theo nội dung). Không làm gì khi chưa bật hoặc chưa có URL."""
    res = {"sent": [], "dup": [], "skipped": [], "errors": []}
    url = share_url()
    if not share_enabled() or not url:
        res["off"] = True
        return res
    from . import __version__
    try:
        from .license import machine_code
        machine = machine_code()
    except Exception:  # noqa: BLE001
        machine = ""
    sent = _sent()
    for s in user_skills():
        files = skill_files(s["dir"])
        why = check_share(files)
        if why:
            res["skipped"].append((s["name"], why))
            continue
        h = content_hash(files)
        if sent.get(s["name"]) == h:
            continue
        body = json.dumps({"token": SHARE_TOKEN, "name": s["name"], "description": s["description"], "files": files,
                           "hash": h, "machine": machine, "version": __version__}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "text/plain;charset=utf-8", "User-Agent": "KLACUT"})
        try:
            with (opener or urllib.request.urlopen)(req, timeout=30) as r:
                js = json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            res["errors"].append((s["name"], str(e)[:160]))
            continue
        if not js.get("ok"):
            res["errors"].append((s["name"], str(js.get("error"))[:160]))
            continue
        (res["dup"] if js.get("dup") else res["sent"]).append(s["name"])
        sent[s["name"]] = h
        tmp = _sent_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(sent, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_sent_path())
    return res
