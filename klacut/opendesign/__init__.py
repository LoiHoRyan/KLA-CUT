"""Cầu nối KLACUT ↔ Open Design (nexu-io/open-design, app thiết kế AI chạy riêng trên máy).
KLACUT KHÔNG nhúng mã Open Design: chỉ gọi CLI chính thức của nó (`od … --json`) tới daemon đang chạy trong app
Open Design. Phần sáng tạo do agent mà người dùng chọn trong Open Design (Claude Code / Codex) làm.

Tìm CLI theo thứ tự: biến môi trường KLACUT_OD_CMD (JSON list, dùng cho test) → ~/.klacut/opendesign.json
→ tự dò bản cài Windows (%LOCALAPPDATA%/Programs/Open Design). KHÔNG dùng `od` trên PATH (thường là GNU coreutils)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from ..util import CREATE_NO_WINDOW, home_dir

CONFIG = "opendesign.json"
TERMINAL = {"succeeded", "failed", "canceled"}


class ODError(RuntimeError):
    pass


def config_path() -> Path:
    return home_dir() / CONFIG


def load_config() -> dict:
    p = config_path()
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ODError(f"File cấu hình Open Design hỏng: {p} ({e})") from e
    return {}


def save_config(cfg: dict) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")


def install_dirs() -> list[Path]:
    la = os.environ.get("LOCALAPPDATA")
    out = []
    if la:
        out.append(Path(la) / "Programs" / "Open Design")
    pf = os.environ.get("ProgramFiles")
    if pf:
        out.append(Path(pf) / "Open Design")
    return [p for p in out if p.is_dir()]


def _channel(cfg: dict) -> str:
    v = str(cfg.get("appVersion") or "")
    m = re.search(r"-(beta|alpha|rc|nightly|canary)", v)
    if m:
        return m.group(1)
    ns = str(cfg.get("namespace") or "")
    m = re.match(r"release-([a-z]+)-", ns)
    return m.group(1) if m else "stable"


def sidecar_endpoint(cfg: dict, username: str | None = None) -> str:
    """Named pipe của daemon Open Design (cùng công thức với packages/sidecar: sha256(user + stamp)[:32]).
    Stamp của daemon bản cài: app=daemon, mode=runtime, source=packaged, namespace + channel theo cấu hình app."""
    user = username or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
    stamp = {"channel": _channel(cfg), "namespace": cfg["namespace"], "source": "packaged", "mode": "runtime",
             "app": "daemon"}
    key = "\n".join(f"{f}={stamp[f]}" for f in ("channel", "namespace", "source", "mode", "app"))
    digest = hashlib.sha256(f"{user}\n{key}".encode("utf-8")).hexdigest()[:32]
    return "\\\\.\\pipe\\open-design-sidecar-" + digest


def autodetect() -> dict | None:
    """Bản cài desktop: Electron exe + CLI daemon-cli.mjs (chạy với ELECTRON_RUN_AS_NODE=1), nối tới daemon của app
    qua named pipe (giống lệnh "OpenDesign MCP" trong Settings của app)."""
    for d in install_dirs():
        exe = d / "Open Design.exe"
        conf = d / "resources" / "open-design-config.json"
        if not exe.is_file() or not conf.is_file():
            continue
        try:
            cfg = json.loads(conf.read_text(encoding="utf-8"))
        except ValueError:
            continue
        cli = d / "resources" / cfg.get("daemonCliEntryRelative", "app/prebundled/daemon/daemon-cli.mjs")
        if not cli.is_file():
            continue
        env = {"ELECTRON_RUN_AS_NODE": "1"}
        appdata = os.environ.get("APPDATA")
        if cfg.get("namespace"):
            env["OD_SIDECAR_CLIENT_ENDPOINT"] = sidecar_endpoint(cfg)
            if appdata:
                env["OD_DATA_DIR"] = str(Path(appdata) / "Open Design" / "namespaces" / cfg["namespace"] / "data")
        return {"command": [str(exe), str(cli)], "env": env, "source": "autodetect", "install_dir": str(d),
                "version": cfg.get("appVersion")}
    return None


def resolve() -> dict | None:
    env = os.environ.get("KLACUT_OD_CMD")
    if env:
        return {"command": json.loads(env), "env": {}, "source": "env"}
    cfg = load_config()
    if cfg.get("command"):
        return {**cfg, "source": cfg.get("source") or "config"}
    return autodetect()


class Client:
    def __init__(self, spec: dict | None = None, daemon_url: str | None = None):
        self.spec = spec if spec is not None else resolve()
        self.daemon_url = daemon_url or (self.spec or {}).get("daemon_url") or os.environ.get("OD_DAEMON_URL")

    @property
    def installed(self) -> bool:
        return bool(self.spec and self.spec.get("command"))

    def _run(self, args: list[str], timeout: float = 120, json_out: bool = True):
        if not self.installed:
            raise ODError("Chưa cài Open Design (hoặc KLACUT chưa tìm thấy CLI của nó)")
        cmd = list(self.spec["command"]) + list(args)
        if self.daemon_url and "--daemon-url" not in args:
            cmd += ["--daemon-url", self.daemon_url]
        if json_out and "--json" not in cmd:
            cmd.append("--json")
        env = {**os.environ, **(self.spec.get("env") or {})}
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout, env=env, creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise ODError(f"Open Design không phản hồi sau {timeout:.0f}s: od {' '.join(args[:2])}") from e
        except OSError as e:
            raise ODError(f"Không chạy được CLI Open Design: {e}") from e
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "").strip()
            if r.returncode == 64 or "daemon" in msg.lower() and "not" in msg.lower():
                raise ODError("Open Design chưa mở (daemon không chạy). Mở app Open Design rồi thử lại.")
            raise ODError(f"od {' '.join(args[:2])} lỗi ({r.returncode}): {msg[-600:]}")
        if not json_out:
            return r.stdout
        return parse_json(r.stdout)

    # ---- lệnh dùng tới
    def status(self) -> dict:
        return self._run(["status"], timeout=30)

    def project_import(self, base_dir: Path, name: str) -> str:
        d = self._run(["project", "import", str(base_dir), "--name", name])
        pid = pick(d, "id", "projectId", "project.id")
        if not pid:
            raise ODError(f"Không đọc được mã dự án Open Design từ kết quả: {str(d)[:300]}")
        return pid

    def run_start(self, project: str, message: str, skill: str | None = None, agent: str | None = None,
                  design_system: str | None = None) -> str:
        args = ["run", "start", "--project", project, "--message", message]
        if skill:
            args += ["--skill", skill]
        if agent:
            args += ["--agent", agent]
        d = self._run(args, timeout=120)
        rid = pick(d, "runId", "id", "run.id")
        if not rid:
            raise ODError(f"Không đọc được mã lượt chạy từ kết quả: {str(d)[:300]}")
        return rid

    def run_info(self, run_id: str) -> dict:
        return self._run(["run", "info", run_id], timeout=60)

    def run_cancel(self, run_id: str) -> None:
        self._run(["run", "cancel", run_id], timeout=60)

    def result_package(self, run_id: str) -> dict:
        return self._run(["run", "result-package", run_id], timeout=60)

    def wait(self, run_id: str, timeout: float = 1800, poll: float = 4.0, on_progress=None,
             cancelled=lambda: False) -> dict:
        """Chờ cả CHUỖI lượt chạy: Open Design (chiến lược od-next) có thể nối thêm lượt sau lượt đầu (khám phá →
        sản xuất). Xong khi strategyTask.terminal (hoặc lượt đơn kết thúc nếu không có strategyTask)."""
        t0 = time.time()
        cur = run_id
        while True:
            info = self.run_info(cur)
            st = str(pick(info, "status", "run.status") or "").lower()
            task = None
            if st in TERMINAL:
                pkg = self.result_package(run_id)
                task = pkg.get("strategyTask") if isinstance(pkg, dict) else None
                if not task or task.get("terminal"):
                    out = dict(info) if isinstance(info, dict) else {"raw": info}
                    # strategyTask.outcome có thể là "completed" dù lượt cuối thất bại (vd. agent chưa đăng nhập):
                    # lấy trạng thái THẬT của lượt cuối để báo đúng nguyên nhân
                    out["status"] = st if st in ("failed", "canceled") else ((task or {}).get("outcome") or st)
                    out["task"] = task
                    out["error"] = pick(info, "error", "run.error")
                    out["failure"] = {k: pick(info, k, "run." + k)
                                      for k in ("errorCode", "failureCategory", "failureDetail", "failureAction")}
                    return out
                cur = task.get("activeRunId") or (task.get("display") or {}).get("currentRunId") or cur
            if on_progress:
                on_progress(st, time.time() - t0)
            if cancelled():
                self.run_cancel(cur)
                raise ODError("Đã hủy")
            if time.time() - t0 > timeout:
                raise ODError(f"Open Design chưa xong sau {timeout / 60:.0f} phút (lượt {cur} vẫn chạy trong app)")
            time.sleep(poll)

    def export_image(self, project: str, file: str, out: Path) -> Path:
        self._run(["export", file, "--project", project, "--format", "image", "--image-format", "png",
                   "--out", str(out)], timeout=300, json_out=False)
        if not out.is_file():
            raise ODError(f"Xuất ảnh từ {file} không tạo được file")
        return out

    def design_system_import(self, path: Path) -> str:
        d = self._run(["design-systems", "import-local", str(path)], timeout=120)
        return pick(d, "id", "designSystem.id", "slug") or ""


def failure_message(info: dict) -> str | None:
    """Câu báo lỗi dễ hiểu khi lượt chạy Open Design thất bại (None nếu không có lỗi)."""
    if not isinstance(info, dict) or str(info.get("status") or "").lower() not in ("failed", "canceled"):
        return None
    f = info.get("failure") or {}
    err = str(info.get("error") or "").strip()
    if str(info.get("status")).lower() == "canceled":
        return "Lượt chạy Open Design đã bị hủy."
    if f.get("failureCategory") == "auth" or f.get("failureAction") == "login":
        return ("Agent trong Open Design chưa đăng nhập được (lỗi xác thực / làm mới phiên đăng nhập), nên không tạo "
                "được gì. Cách sửa: mở app Open Design, gửi thử 1 tin nhắn ngắn để kiểm tra agent; nếu vẫn lỗi thì "
                "mở Terminal chạy `claude`, gõ `/login` đăng nhập lại (hoặc đổi agent trong Settings của Open "
                "Design), rồi bấm Tạo lại trong KLACUT. Chi tiết: " + err[:300])
    return "Open Design báo lỗi khi chạy: " + (err[:400] or str(f.get("errorCode") or "không rõ nguyên nhân"))


def parse_json(text: str):
    t = (text or "").strip()
    if not t:
        return {}
    try:
        return json.loads(t)
    except ValueError:
        pass
    for line in reversed(t.splitlines()):                 # CLI có thể in log trước dòng JSON cuối
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except ValueError:
                continue
    raise ODError(f"Kết quả Open Design không phải JSON: {t[-300:]}")


def pick(d, *paths):
    """Lấy giá trị theo nhiều đường dẫn có thể (CLI có thể bọc trong 'data')."""
    roots = [d]
    if isinstance(d, dict) and isinstance(d.get("data"), dict):
        roots.append(d["data"])
    for r in roots:
        for p in paths:
            cur = r
            for k in p.split("."):
                cur = cur.get(k) if isinstance(cur, dict) else None
            if cur not in (None, ""):
                return cur
    return None
