"""Danh sách dự án mở gần đây (Tệp › Mở gần đây). File riêng ~/.klacut/recent_projects.json — không đụng config."""
from __future__ import annotations

import json
import time
from pathlib import Path

MAX_ITEMS = 15


def _file() -> Path:
    from ..util import home_dir
    return home_dir() / "recent_projects.json"


def load() -> list[dict]:
    f = _file()
    if not f.exists():
        return []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return [x for x in d.get("projects", []) if isinstance(x, dict) and x.get("path")]
    except (OSError, ValueError, AttributeError) as e:
        print(f"[KLACUT] Bỏ qua recent_projects.json hỏng: {e}")
        return []


def _save(items: list[dict]) -> None:
    f = _file()
    try:
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"projects": items[:MAX_ITEMS]}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(f)
    except OSError as e:
        print(f"[KLACUT] Không lưu được danh sách dự án gần đây: {e}")


def _key(p) -> str:
    return str(Path(p).resolve()).lower()


def add(path, name: str | None = None) -> None:
    k = _key(path)
    items = [x for x in load() if _key(x["path"]) != k]
    items.insert(0, {"path": str(Path(path).resolve()), "name": name or Path(path).name, "t": int(time.time())})
    _save(items)


def remove(path) -> None:
    k = _key(path)
    _save([x for x in load() if _key(x["path"]) != k])


def clear() -> None:
    _save([])


def entries() -> list[dict]:
    """Mới nhất trước; 'ok' = thư mục còn và có project.json."""
    out = []
    for x in load():
        p = Path(x["path"])
        out.append({**x, "ok": (p / "project.json").is_file()})
    return out
