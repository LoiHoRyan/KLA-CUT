"""JOB MANAGER cho AI Remake.

Trạng thái: pending → validating → (awaiting_consent) → ready → analyzing|processing → preview_ready → approved → applied
            bất kỳ lúc nào: → failed | cancelled ; failed/cancelled → pending (thử lại)
- Lưu ở <remake>/jobs.json (ghi nguyên tử + khóa file) -> mở lại app vẫn thấy; job đang chạy mà tiến trình đã chết
  (đóng app / crash) được đánh dấu failed:interrupted và thử lại được.
- Mỗi job chạy trong TIẾN TRÌNH WORKER riêng -> GUI không đơ, crash không kéo app,
  VRAM trả lại khi tiến trình kết thúc.
- Chỉ 1 job GPU nặng mỗi lúc: khóa ~/.klacut/locks/gpu.lock (kèm pid; khóa của tiến trình đã chết tự bỏ).
- Trước khi chạy: kiểm tra đủ tài nguyên đầu vào, đồng ý (consent), duyệt cloud từng job, ổ đĩa, GPU/VRAM.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from ..util import file_lock, home_dir
from . import consent as C
from . import providers as PV
from . import sysinfo
from .assets import completeness
from .providers.base import ERROR_CODES, JobContext, ProviderError
from .store import RemakeProject, _atomic_write, now, read_json_retry

STATES = ["pending", "validating", "awaiting_consent", "analyzing", "ready", "processing", "preview_ready",
          "approved", "applied", "failed", "cancelled"]
STATE_LABELS = {"pending": "Chờ", "validating": "Đang kiểm tra", "awaiting_consent": "Chờ xác nhận quyền / duyệt",
                "analyzing": "Đang phân tích", "ready": "Sẵn sàng", "processing": "Đang xử lý",
                "preview_ready": "Có bản xem trước", "approved": "Đã duyệt", "applied": "Đã đưa vào timeline",
                "failed": "Lỗi", "cancelled": "Đã hủy"}
TRANSITIONS = {
    "pending": {"validating", "cancelled"},
    "validating": {"awaiting_consent", "ready", "failed", "cancelled"},
    "awaiting_consent": {"validating", "cancelled"},
    "ready": {"analyzing", "processing", "validating", "cancelled"},
    "analyzing": {"preview_ready", "ready", "failed", "cancelled"},
    "processing": {"preview_ready", "ready", "failed", "cancelled"},
    "preview_ready": {"approved", "cancelled", "pending"},
    "approved": {"applied", "preview_ready"},
    "applied": set(),
    "failed": {"pending"},
    "cancelled": {"pending"},
}
RUNNING = ("analyzing", "processing")
_WORKERS: list = []
DEFAULT_TIMEOUT = {"analyze_basic": 900, "analyze_full": 3600, "dub_tts": 3600, "dub_mix": 1800, "preview_copy": 3600, "mock_remake": 600}
MIN_DISK_GB = 2.0


class JobError(RuntimeError):
    pass


def gpu_lock_path() -> Path:
    d = home_dir() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    return d / "gpu.lock"


class GpuLock:
    """Khóa GPU toàn hệ thống (1 job nặng mỗi lúc)."""

    def __init__(self, owner: str):
        self.owner, self.path, self.held = owner, gpu_lock_path(), False

    def holder(self) -> dict | None:
        try:
            info = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not sysinfo.pid_alive(info.get("pid")):
            return None                              # khóa mồ côi (tiến trình chết)
        return info

    def acquire(self) -> bool:
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, json.dumps({"pid": os.getpid(), "owner": self.owner, "since": now()}).encode())
                os.close(fd)
                self.held = True
                return True
            except FileExistsError:
                if self.holder() is None:
                    try:
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
                    continue
                return False
        return False

    def release(self) -> None:
        if self.held:
            try:
                info = json.loads(self.path.read_text(encoding="utf-8"))
                if info.get("pid") == os.getpid():
                    self.path.unlink()
            except Exception:
                pass
            self.held = False


class JobManager:
    def __init__(self, rp: RemakeProject):
        self.rp = rp
        self.file = rp.dir / "jobs.json"

    # ------------------------------------------------------------ lưu trữ
    def _read(self) -> list[dict]:
        return read_json_retry(self.file) if self.file.exists() else []

    def list(self) -> list[dict]:
        return self._read()

    def get(self, jid: str) -> dict:
        for j in self._read():
            if j["id"] == jid:
                return j
        raise KeyError(f"Không có job {jid}")

    def _mutate(self, jid: str, fn):
        with file_lock(self.file):
            jobs = self._read()
            for j in jobs:
                if j["id"] == jid:
                    res = fn(j)
                    j["updated"] = now()
                    _atomic_write(self.file, jobs)
                    return res if res is not None else dict(j)
            raise KeyError(f"Không có job {jid}")

    def _set_state(self, j: dict, state: str, msg: str = "") -> None:
        cur = j["state"]
        if state != cur and state not in TRANSITIONS[cur]:
            raise JobError(f"Không thể chuyển job {j['id']} từ '{cur}' sang '{state}'")
        j["state"] = state
        if msg:
            j["message"] = msg
        j.setdefault("log", []).append([now(), state, msg])
        j["log"] = j["log"][-60:]

    def transition(self, jid: str, state: str, msg: str = "", **fields) -> dict:
        def fn(j):
            self._set_state(j, state, msg)
            j.update(fields)
        return self._mutate(jid, fn)

    # ------------------------------------------------------------ tạo + kiểm tra
    def submit(self, kind: str, provider: str, params: dict | None = None, cloud_approved: bool = False,
               gpu: bool | None = None, timeout_s: float | None = None, max_attempts: int = 2) -> dict:
        p = PV.get(provider)
        params = dict(params or {})
        job = {"id": "job_" + time.strftime("%H%M%S_") + uuid.uuid4().hex[:4], "kind": kind, "provider": provider,
               "provider_is_mock": p.info.is_mock, "provider_is_cloud": p.info.kind == "cloud",
               "params": params, "state": "pending", "progress": 0.0, "message": "", "error": None,
               "attempts": 0, "max_attempts": int(max_attempts),
               "timeout_s": float(timeout_s or DEFAULT_TIMEOUT.get(kind, 3600)),
               "gpu": bool(p.wants_gpu(params) if gpu is None else gpu) or params.get("use_gpu") is True,
               "vram_gb": float(params.get("vram_gb") or p.info.vram_gb or 0),
               "cloud_approved": bool(cloud_approved), "cancel_requested": False, "pid": None,
               "created": now(), "updated": now(), "outputs": [], "version": None, "log": []}
        with file_lock(self.file):
            jobs = self._read()
            jobs.append(job)
            _atomic_write(self.file, jobs)
        return self.validate(job["id"])

    def preflight(self, job: dict) -> tuple[str, str, str | None]:
        """-> (trạng thái tiếp theo, thông báo, mã lỗi)"""
        data = self.rp.load()
        p = PV.get(job["provider"])
        cap = PV.JOB_CAPS.get(job["kind"])
        if cap not in p.info.capabilities:
            return "failed", f"Provider {p.info.name} không làm được việc '{job['kind']}'", "invalid_input"
        det = p.detect()
        if not det.get("available", False):
            return "failed", det.get("reason") or "Provider không dùng được", "not_enabled"
        if not data.get("source") or not data["source"].get("check", {}).get("ok"):
            return "failed", "Chưa có video nguồn hợp lệ", "invalid_input"
        if job["kind"] not in ("analyze_basic", "analyze_full", "dub_tts", "dub_mix", "preview_copy", "mock_remake"):
            comp = completeness(data)
            if not comp["ready"]:
                return "failed", "Thiếu: " + "; ".join(comp["missing"]), "invalid_input"
        missing = []
        for kind, subj in C.needed_for(data, job["kind"], job["provider_is_cloud"]):
            try:
                C.require(self.rp, kind, subj)
            except C.ConsentError as e:
                missing.append(str(e))
        if missing:
            return "awaiting_consent", " | ".join(missing), None
        if job["provider_is_cloud"] and not job.get("cloud_approved"):
            return "awaiting_consent", "Chờ bạn duyệt gửi dữ liệu của job này lên dịch vụ bên ngoài", None
        free = sysinfo.disk_free_gb(self.rp.dir)
        if free < MIN_DISK_GB:
            return "failed", f"Ổ đĩa chỉ còn {free:.1f} GB (cần ≥ {MIN_DISK_GB} GB)", "disk_full"
        if job["gpu"]:
            g = sysinfo.gpu_info()
            if g is None:
                return "failed", "Không tìm thấy GPU NVIDIA (nvidia-smi) cho job cần GPU", "no_gpu"
            need = job["vram_gb"] * 1024
            if need and g["free_mb"] < need:
                return "failed", (f"VRAM trống {g['free_mb']} MB < cần ~{need:.0f} MB. Đóng ứng dụng dùng GPU khác "
                                  f"rồi thử lại."), "oom"
        return "ready", "Sẵn sàng chạy", None

    def validate(self, jid: str) -> dict:
        def to_validating(j):
            self._set_state(j, "validating", "Đang kiểm tra")
        self._mutate(jid, to_validating)
        job = self.get(jid)
        try:
            state, msg, code = self.preflight(job)
        except Exception as e:
            state, msg, code = "failed", f"Lỗi khi kiểm tra: {e}", "internal"

        def fin(j):
            self._set_state(j, state, msg)
            j["error"] = {"code": code, "msg": msg, "label": ERROR_CODES.get(code, "")} if state == "failed" else None
        return self._mutate(jid, fin)

    # ------------------------------------------------------------ điều khiển
    def start(self, jid: str, background: bool = True) -> dict:
        job = self.get(jid)
        if job["state"] in ("pending", "awaiting_consent"):
            job = self.validate(jid)
        if job["state"] != "ready":
            raise JobError(f"Job chưa sẵn sàng ({STATE_LABELS[job['state']]}): {job.get('message', '')}")
        if job["gpu"]:
            h = GpuLock(jid).holder()
            if h is not None:
                return self._mutate(jid, lambda j: j.update(queued=True,
                                                            message=f"Xếp hàng: GPU đang bận ({h.get('owner', '?')})"))
        if background:
            worker_args = ["--remake-worker"] if getattr(sys, "frozen", False) else ["-m", "klacut.remake.worker"]
            cmd = [sys.executable, *worker_args, str(self.rp.dir), jid]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            pkg_root = str(Path(__file__).resolve().parents[2])
            env = dict(os.environ)
            env["PYTHONPATH"] = pkg_root + os.pathsep + env.get("PYTHONPATH", "")
            with open(self.rp.dir / f"{jid}.log", "ab") as logf:     # worker giữ bản sao handle riêng
                proc = subprocess.Popen(cmd, cwd=pkg_root, env=env, creationflags=flags,
                                        stdout=subprocess.DEVNULL, stderr=logf)
            _WORKERS.append(proc)                                    # giữ tham chiếu (tránh ResourceWarning khi GC)
            del _WORKERS[:-16]
            return self._mutate(jid, lambda j: j.update(pid=proc.pid, message="Đã khởi chạy worker"))
        run_job(self.rp.dir, jid)
        return self.get(jid)

    def pump(self) -> list[str]:
        """Khởi chạy các job đã xếp hàng khi GPU rảnh (GUI gọi định kỳ)."""
        started = []
        for j in self._read():
            if j.get("queued") and j["state"] == "ready":
                if j["gpu"] and GpuLock(j["id"]).holder() is not None:
                    continue
                self._mutate(j["id"], lambda x: x.update(queued=False))
                try:
                    self.start(j["id"], background=True)
                    started.append(j["id"])
                except Exception as e:
                    self._mutate(j["id"], lambda x: x.update(message=f"Không khởi chạy được: {e}"))
                if j["gpu"]:
                    break
        return started

    def cancel(self, jid: str) -> dict:
        def fn(j):
            if j["state"] in RUNNING:
                j["cancel_requested"] = True
                j["message"] = "Đang hủy…"
            elif j["state"] in ("pending", "validating", "awaiting_consent", "ready", "preview_ready"):
                self._set_state(j, "cancelled", "Người dùng hủy")
                j["queued"] = False
            else:
                raise JobError(f"Không hủy được job ở trạng thái '{STATE_LABELS[j['state']]}'")
        return self._mutate(jid, fn)

    def kill_if_stuck(self, jid: str, grace_s: float = 10.0) -> bool:
        """Hủy cứng worker không phản hồi yêu cầu hủy sau grace_s giây."""
        j = self.get(jid)
        if j["state"] not in RUNNING or not j.get("cancel_requested") or not sysinfo.pid_alive(j.get("pid")):
            return False
        if time.time() - time.mktime(time.strptime(j["updated"], "%Y-%m-%dT%H:%M:%S")) < grace_s:
            return False
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(j["pid"]), "/T", "/F"], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.kill(int(j["pid"]), 9)
        except Exception:
            return False
        self.transition(jid, "cancelled", "Đã dừng cưỡng bức worker")
        return True

    def retry(self, jid: str) -> dict:
        def fn(j):
            self._set_state(j, "pending", "Thử lại")
            j.update(error=None, progress=0.0, cancel_requested=False, pid=None)
        self._mutate(jid, fn)
        return self.validate(jid)

    def approve_cloud(self, jid: str) -> dict:
        self._mutate(jid, lambda j: j.update(cloud_approved=True))
        return self.validate(jid)

    def recover(self) -> list[str]:
        """Gọi khi mở app: job đang chạy mà worker đã chết -> failed:interrupted (thử lại được)."""
        fixed = []
        with file_lock(self.file):
            jobs = self._read()
            for j in jobs:
                if j["state"] in RUNNING + ("validating",) and not sysinfo.pid_alive(j.get("pid")):
                    j["state"] = "failed"
                    j["error"] = {"code": "interrupted", "msg": "Ứng dụng/worker đóng giữa chừng — bấm Thử lại",
                                  "label": ERROR_CODES["interrupted"], "retryable": True}
                    j.setdefault("log", []).append([now(), "failed", "interrupted (khôi phục sau khi mở lại)"])
                    j["updated"] = now()
                    fixed.append(j["id"])
            if fixed:
                _atomic_write(self.file, jobs)
        return fixed


# ================================================================ chạy job (trong tiến trình worker)
def run_job(rp_dir: str | Path, jid: str) -> dict:
    rp = RemakeProject(Path(rp_dir))
    jm = JobManager(rp)
    job = jm.get(jid)
    p = PV.get(job["provider"])
    run_state = "analyzing" if job["kind"] in ("analyze_basic", "analyze_full") else "processing"
    lock = GpuLock(jid) if job["gpu"] else None
    if lock and not lock.acquire():
        h = lock.holder() or {}
        return jm._mutate(jid, lambda j: j.update(message=f"GPU đang bận ({h.get('owner', '?')}) — đang chờ"))
    try:
        jm.transition(jid, run_state, "Bắt đầu", pid=os.getpid(), started=now(), progress=0.0)
        vid = "v_" + time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
        out_dir = rp.dir / "versions" / vid
        out_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + float(job["timeout_s"])
        last = [0.0]
        flag = {"reason": None}

        def report(prog, msg=""):
            if time.time() - last[0] < 0.3 and prog < 1.0:
                return
            last[0] = time.time()
            jm._mutate(jid, lambda j: j.update(progress=round(prog, 3), message=msg or j.get("message", "")))

        def cancelled() -> bool:
            if time.time() > deadline:
                flag["reason"] = "timeout"
                return True
            try:
                if jm.get(jid).get("cancel_requested"):
                    flag["reason"] = "cancelled"
                    return True
            except Exception:
                pass
            return False

        while True:
            jm._mutate(jid, lambda j: j.update(attempts=j["attempts"] + 1))
            ctx = JobContext(rp.load(), out_dir, report, cancelled, job["params"])
            try:
                res = p.execute(job, ctx)
                break
            except ProviderError as e:
                code = e.code
                if code == "cancelled" and flag["reason"] == "timeout":
                    code, e = "timeout", ProviderError("timeout", f"Quá {job['timeout_s']:.0f}s", retryable=False)
                if code == "cancelled":
                    return jm.transition(jid, "cancelled", "Đã hủy theo yêu cầu", pid=None)
                j = jm.get(jid)
                if e.retryable and j["attempts"] < j["max_attempts"]:
                    jm._mutate(jid, lambda jj: jj.update(message=f"Lỗi {code}, thử lại lần {jj['attempts'] + 1}…"))
                    time.sleep(0.5)
                    continue
                return jm.transition(jid, "failed", str(e), pid=None,
                                     error={"code": code, "msg": str(e), "label": ERROR_CODES.get(code, ""),
                                            "retryable": e.retryable})
            except Exception as e:                    # lỗi lập trình: KHÔNG giấu, ghi rõ
                return jm.transition(jid, "failed", f"Lỗi nội bộ: {type(e).__name__}: {e}", pid=None,
                                     error={"code": "internal", "msg": f"{type(e).__name__}: {e}",
                                            "label": ERROR_CODES["internal"], "retryable": False})
        outs = res.get("outputs", [])
        video = next((o["path"] for o in outs if o.get("kind") == "video"), None)
        ver = {"id": vid, "created": now(), "job": jid, "kind": job["kind"], "provider": p.info.id,
               "provider_name": p.info.name, "is_mock": p.info.is_mock, "is_ai": p.info.is_ai,
               "path": video, "outputs": outs, "status": "preview_ready", "notes": res.get("notes", "")}

        def add_version(d):
            d.setdefault("versions", []).append(ver)
            if res.get("scenes") is not None:
                d["scenes"] = res["scenes"]
            if res.get("analysis") is not None:
                d["analysis"] = res["analysis"]
            if res.get("dub_takes"):
                from .dubbing.script import merge_takes
                merge_takes(d, res["dub_takes"])
        rp.edit(add_version, f"Kết quả job {jid} ({p.info.name})")
        return jm.transition(jid, "preview_ready", ("MOCK — không phải kết quả AI. " if p.info.is_mock else "")
                             + (res.get("notes") or "Xong"), progress=1.0, outputs=outs, version=vid, pid=None)
    finally:
        if lock:
            lock.release()
