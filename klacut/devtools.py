"""Chế độ SỬA APP trong tab Agent AI (chỉ khi chạy từ mã nguồn): quản lý nhánh git an toàn + tự chạy kiểm thử /
chụp màn hình sau khi Codex / Claude Code sửa mã. Không dùng trong bản cài .exe.

Nhánh: lần sửa đầu tạo nhánh `app-sua-<ngày giờ>` từ nhánh đang dùng (ghi nhớ nhánh gốc). Lưu = commit + gộp
(fast-forward) về nhánh gốc. Bỏ = trả mọi file đã sửa về như cũ, xóa file MỚI do agent tạo (file chưa theo dõi
có từ trước được giữ nguyên), về nhánh gốc, xóa nhánh sửa."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

SCOPE = ("klacut", "tests", "tools")                  # thư mục được phép commit / hoàn tác
NW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class DevError(RuntimeError):
    pass


def _git(root: Path, *args, check=True) -> str:
    p = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NW)
    if check and p.returncode != 0:
        raise DevError(f"git {' '.join(args)}: {(p.stderr or p.stdout).strip()[-400:]}")
    return p.stdout


def _state_file(root: Path) -> Path:
    return root / ".git" / "klacut_dev.json"


def _load(root: Path) -> dict:
    try:
        return json.loads(_state_file(root).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(root: Path, d: dict) -> None:
    _state_file(root).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _untracked(root: Path) -> list[str]:
    out = _git(root, "ls-files", "--others", "--exclude-standard", "--", *SCOPE)
    return sorted(x for x in out.splitlines() if x.strip())


def status(root: Path) -> dict:
    br = _git(root, "branch", "--show-current").strip()
    st = _load(root)
    mod = [x[3:] for x in _git(root, "status", "--porcelain", "--untracked-files=no", "--", *SCOPE).splitlines()
           if x.strip()]
    new = [x for x in _untracked(root) if x not in set(st.get("untracked_before") or [])]
    return {"branch": br, "base": st.get("base"), "working": br.startswith("app-sua-"), "modified": mod, "new": new,
            "changed": mod + new}


def ensure_branch(root: Path) -> dict:
    """Trước lần sửa đầu: tạo nhánh làm việc riêng (giữ nguyên file đang sửa dở nếu có)."""
    s = status(root)
    if s["working"]:
        return s
    name = "app-sua-" + time.strftime("%Y%m%d-%H%M%S")
    _git(root, "switch", "-c", name)
    _save(root, {"base": s["branch"], "branch": name, "untracked_before": _untracked(root),
                 "created": time.strftime("%Y-%m-%d %H:%M:%S")})
    return status(root)


def commit(root: Path, message: str) -> dict:
    s = status(root)
    if not s["working"]:
        raise DevError("Không ở nhánh sửa app — không có gì để lưu.")
    if s["changed"]:
        _git(root, "add", "--", *s["changed"])
        _git(root, "commit", "-q", "-m", message)
    base = s["base"] or "main"
    head = _git(root, "rev-parse", "--short", "HEAD").strip()
    _git(root, "switch", "-q", base)
    _git(root, "merge", "-q", "--ff-only", s["branch"])
    _git(root, "branch", "-q", "-d", s["branch"])
    _state_file(root).unlink(missing_ok=True)
    return {"commit": head, "branch": base, "files": s["changed"]}


def discard(root: Path) -> dict:
    s = status(root)
    if not s["working"]:
        raise DevError("Không ở nhánh sửa app.")
    if s["modified"]:
        _git(root, "restore", "--staged", "--worktree", "--", *s["modified"])
    removed = []
    for f in s["new"]:
        p = root / f
        if p.is_file():
            p.unlink()
            removed.append(f)
    base = s["base"] or "main"
    _git(root, "switch", "-q", base)
    _git(root, "branch", "-q", "-D", s["branch"])
    _state_file(root).unlink(missing_ok=True)
    return {"restored": s["modified"], "removed": removed, "branch": base}


# ------------------------------------------------------------------ kiểm thử sau khi agent sửa
def _python() -> str:
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        return str(py.with_name("python.exe"))
    return str(py)


def plan_checks(changed: list[str]) -> list[dict]:
    """Chọn bước kiểm tra theo file đã đổi (nhanh -> chậm)."""
    py_files = [f for f in changed if f.endswith(".py")]
    steps = []
    if py_files:
        steps.append({"name": "Kiểm tra cú pháp", "kind": "compile", "files": py_files})
    mods = ["tests.test_gui_smoke"]
    shots = []
    j = " ".join(changed)
    if "quickedit" in j:
        mods += ["tests.test_quick_edit", "tests.test_quick_edit_2b", "tests.test_quick_edit_m2", "tests.test_quick_edit_m3"]
        shots.append(("Chụp 5 bước Dựng nhanh", "tools/dung_nhanh_chup_giao_dien.py", "docs/dung_nhanh_ui"))
    if any(k in j for k in ("agent_chat", "agent_refs", "agent_cli", "gui/app.py")):
        mods += ["tests.test_agent_cli"]
        shots.append(("Chụp tab Agent AI", "tools/agent_taikhoan_kiem_thu.py", "docs/agent_taikhoan"))
    if "opendesign" in j:
        mods += ["tests.test_opendesign"]
    if "motion" in j:
        mods += ["tests.test_motion_scene", "tests.test_editorial"]
    steps.append({"name": "Test tự động", "kind": "unittest", "modules": sorted(set(mods))})
    for name, script, out in shots:
        steps.append({"name": name, "kind": "shot", "script": script, "out": out})
    return steps


def run_checks(root: Path, changed: list[str], on_line=None, cancelled=lambda: False) -> dict:
    """Chạy lần lượt (ngoài sandbox, bằng Python của KLACUT). Trả {ok, steps:[{name, ok, tail}], images:[...]}"""
    res = {"ok": True, "steps": [], "images": []}
    py = _python()
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env.pop("QT_SCALE_FACTOR", None)
    for st in plan_checks(changed):
        if cancelled():
            break
        if on_line:
            on_line(f"▶ {st['name']}…")
        t0 = time.time()
        if st["kind"] == "compile":
            cmd = [py, "-X", "utf8", "-m", "py_compile", *st["files"]]
            e = dict(env)
        elif st["kind"] == "unittest":
            cmd = [py, "-X", "utf8", "-m", "unittest", *st["modules"]]
            e = dict(env, QT_QPA_PLATFORM="offscreen")
        else:
            cmd = [py, "-X", "utf8", st["script"]]
            e = dict(env)
            e.pop("QT_QPA_PLATFORM", None)
        try:
            p = subprocess.run(cmd, cwd=str(root), env=e, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=1200, creationflags=NW)
            rc, out = p.returncode, (p.stdout + p.stderr)
        except subprocess.TimeoutExpired:
            rc, out = 1, "Quá 20 phút — dừng."
        lines = [x for x in out.strip().splitlines() if x.strip()]
        tail = "\n".join(lines[-12:])
        if st["kind"] == "unittest":
            summ = [x for x in lines if x.startswith(("Ran ", "OK", "FAILED"))]
            fails = [x for x in lines if x.startswith(("FAIL:", "ERROR:"))]
            tail = "\n".join(summ + fails[:10]) or tail
        if st["kind"] == "shot":
            od = root / st["out"]
            imgs = sorted(od.glob("*.png"), key=lambda q: q.stat().st_mtime) if od.is_dir() else []
            imgs = [str(q) for q in imgs if q.stat().st_mtime >= t0 - 1]
            res["images"] += imgs
            js = sorted(od.glob("ket_qua*.json"), key=lambda q: q.stat().st_mtime)
            if js and js[-1].stat().st_mtime >= t0 - 1:
                try:
                    d = json.loads(js[-1].read_text(encoding="utf-8"))
                    bad = {k: v for k, v in (d.get("steps") or {}).items() if v.get("chong") or v.get("tran")}
                    bad2 = {k: v for k, v in (d.get("checks") or {}).items() if not v}
                    if bad or bad2:
                        tail = "Chồng / tràn / chưa đạt: " + json.dumps(bad or bad2, ensure_ascii=False)[:1500]
                    else:
                        tail = "Không chồng nút, không tràn ngang."
                except Exception:
                    pass
        ok = rc == 0
        res["ok"] = res["ok"] and ok
        res["steps"].append({"name": st["name"], "ok": ok, "tail": tail, "seconds": round(time.time() - t0)})
        if on_line:
            on_line(("✓ " if ok else "✗ ") + f"{st['name']} ({round(time.time() - t0)} s)")
    return res


def report_text(res: dict) -> str:
    """Tin nhắn gửi lại cho agent để sửa tiếp."""
    lines = ["KẾT QUẢ KIỂM THỬ DO APP KLACUT TỰ CHẠY (ngoài sandbox):"]
    for s in res["steps"]:
        lines.append(f"- {s['name']}: {'ĐẠT' if s['ok'] else 'CHƯA ĐẠT'}")
        if not s["ok"] or "Chồng" in s["tail"]:
            lines.append("  " + s["tail"].replace("\n", "\n  "))
    if res["images"]:
        lines.append("Ảnh chụp giao diện đính kèm — so với ảnh mẫu, sửa chỗ chưa giống / lỗi.")
    lines.append("Sửa các lỗi trên (nếu có), giữ nguyên quy tắc cũ, xong tóm tắt lại.")
    return "\n".join(lines)
