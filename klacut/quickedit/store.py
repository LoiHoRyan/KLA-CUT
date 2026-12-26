"""Lưu / mở trạng thái Quick Edit: <dự án>/quickedit/qe.json.

- KHÔNG đụng project.json (dự án cũ mở bình thường, không cần migration).
- Ghi an toàn: ghi file tạm -> fsync -> giữ bản trước thành qe.json.bak -> os.replace (nguyên tử).
- Mở: qe.json hỏng thì đọc qe.json.bak và báo lại; cả hai hỏng thì báo lỗi, KHÔNG ghi đè file hỏng
  (file hỏng được giữ nguyên để cứu dữ liệu).
- Có khóa file (dùng chung cơ chế với project.json) để GUI / CLI / agent không ghi đè nhau;
  `expect_revision` chống ghi đè khi bên khác vừa lưu.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from ..util import file_lock
from . import modes
from .edl import EDL

SCHEMA = 1
STEPS = ("sources", "mode", "config", "draft", "review")
STEP_LABEL = {"sources": "1. Chọn nguồn", "mode": "2. Chọn kiểu dựng", "config": "3. Cấu hình",
              "draft": "4. AI dựng nháp", "review": "5. Xem và duyệt"}


class QEStoreError(RuntimeError):
    pass


def qe_dir(project_dir: str | Path) -> Path:
    return Path(project_dir) / "quickedit"


def qe_path(project_dir: str | Path) -> Path:
    return qe_dir(project_dir) / "qe.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def new_state() -> dict:
    return {"schema": SCHEMA, "created": _now(), "updated": None, "revision": 0, "step": "sources",
            "mode": None, "template": None, "config": modes.default_config(), "sources": [], "source_counter": 0,
            "edl": EDL().to_dict(), "log": [], "undo": [], "redo": [], "analysis": {}, "draft": None,
            "sequences": [], "content": {}, "take_groups": [], "script": _default_script(),
            "style": None, "style_undo": [], "style_redo": [], "tasks": {}}


def _default_script() -> dict:
    from .script import default_script
    return default_script()


def migrate(d: dict) -> dict:
    """Bổ sung khóa thiếu; không xóa khóa lạ (để bản mới hơn không mất dữ liệu)."""
    if not isinstance(d, dict):
        raise QEStoreError("qe.json không phải đối tượng JSON")
    sch = int(d.get("schema", 1))
    if sch > SCHEMA:
        raise QEStoreError(f"qe.json được tạo bởi phiên bản Quick Edit mới hơn (schema {sch}); hãy cập nhật KLACUT")
    base = new_state()
    for k, v in base.items():
        d.setdefault(k, v)
    d["schema"] = SCHEMA
    if d.get("step") not in STEPS:
        d["step"] = "sources"
    d["config"] = {**modes.default_config(), **(d.get("config") or {})}
    d["script"] = {**_default_script(), **(d.get("script") or {})}
    return d


def validate(d: dict) -> list:
    errs = []
    if d.get("mode") is not None and d["mode"] not in modes.MODES:
        errs.append(f"chế độ dựng lạ: {d['mode']}")
    if d.get("template") is not None and d["template"] not in modes.TEMPLATES:
        errs.append(f"mẫu lạ: {d['template']}")
    try:
        modes.check_config(d.get("config") or {})
    except ValueError as e:
        errs.append(str(e))
    ids = [s.get("id") for s in d.get("sources", [])]
    if len(set(ids)) != len(ids):
        errs.append("trùng id nguồn")
    errs += EDL.from_dict(d.get("edl")).validate(None)
    return errs


def _read(p: Path) -> dict:
    return migrate(json.loads(p.read_text(encoding="utf-8")))


def load(project_dir: str | Path) -> dict:
    p = qe_path(project_dir)
    if not p.exists():
        bak = p.with_name("qe.json.bak")
        if bak.exists():                 # mất điện đúng lúc đổi tên: còn bản trước
            st = _read(bak)
            st["_recovered"] = "qe.json không có, đã mở bản sao lưu qe.json.bak"
            return st
        return new_state()
    try:
        return _read(p)
    except (ValueError, QEStoreError) as e:
        bak = p.with_name("qe.json.bak")
        if bak.exists():
            try:
                st = _read(bak)
            except (ValueError, QEStoreError) as e2:
                raise QEStoreError(f"qe.json và qe.json.bak đều hỏng ({e}; {e2}). Hai file được giữ nguyên.") from e2
            st["_recovered"] = f"qe.json hỏng ({e}); đã mở bản sao lưu qe.json.bak"
            return st
        raise QEStoreError(f"qe.json hỏng và chưa có bản sao lưu: {e}. File được giữ nguyên.") from e


def save(project_dir: str | Path, state: dict, expect_revision: int | None = None) -> dict:
    """Ghi an toàn. Trả về state đã lưu (revision tăng 1). Sửa state tại chỗ."""
    d = qe_dir(project_dir)
    if not Path(project_dir, "project.json").is_file():
        raise QEStoreError(f"Không phải thư mục dự án KLACUT: {project_dir}")
    state = migrate(state)
    errs = validate(state)
    if errs:
        raise QEStoreError("Dữ liệu Quick Edit không hợp lệ, KHÔNG lưu: " + "; ".join(errs))
    d.mkdir(parents=True, exist_ok=True)
    p = qe_path(project_dir)
    with file_lock(p):
        if p.exists() and expect_revision is not None:
            try:
                cur = int(json.loads(p.read_text(encoding="utf-8")).get("revision", 0))
            except ValueError:
                cur = None
            if cur is not None and cur != expect_revision:
                raise QEStoreError(f"Quick Edit vừa được lưu ở nơi khác (revision {cur}, bạn đang có "
                                   f"{expect_revision}). Mở lại rồi thử lại.")
        state["revision"] = int(state.get("revision", 0)) + 1
        state["updated"] = _now()
        state.pop("_recovered", None)
        data = json.dumps(state, ensure_ascii=False, indent=2)
        tmp = p.with_name(f"qe.json.{os.getpid()}.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if p.exists():
            try:
                _read(p)                                     # chỉ giữ làm .bak khi bản hiện tại đọc được
                shutil.copy2(p, p.with_name("qe.json.bak"))
            except (ValueError, QEStoreError):
                shutil.copy2(p, p.with_name(f"qe.json.hong_{int(time.time())}"))
        os.replace(tmp, p)
    return state


UNDO_MAX = 40


def push_undo(state: dict, label: str) -> None:
    """Ghi lại EDL hiện tại trước khi đổi (Hoàn tác của Quick Edit; độc lập với Undo của timeline)."""
    state.setdefault("undo", []).append({"label": label, "edl": json.loads(json.dumps(state["edl"])),
                                         "time": _now()})
    del state["undo"][:-UNDO_MAX]
    state["redo"] = []


def undo(state: dict) -> str:
    if not state.get("undo"):
        raise QEStoreError("Không còn gì để hoàn tác")
    item = state["undo"].pop()
    state.setdefault("redo", []).append({"label": item["label"], "edl": state["edl"], "time": _now()})
    state["edl"] = item["edl"]
    return item["label"]


def redo(state: dict) -> str:
    if not state.get("redo"):
        raise QEStoreError("Không còn gì để làm lại")
    item = state["redo"].pop()
    state.setdefault("undo", []).append({"label": item["label"], "edl": state["edl"], "time": _now()})
    state["edl"] = item["edl"]
    return item["label"]


def log(state: dict, text: str, level: str = "info") -> None:
    """Nhật ký tác vụ (giữ 300 dòng cuối)."""
    state.setdefault("log", []).append({"time": _now(), "level": level, "text": str(text)[:500]})
    del state["log"][:-300]
