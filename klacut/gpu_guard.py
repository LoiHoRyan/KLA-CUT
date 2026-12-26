"""Điều phối GPU tối thiểu cho các tác vụ AI nặng của KLACUT (Mốc 3).

Mục tiêu: không chạy chồng các model vượt VRAM (card 16 GB: TTS ~6.6 GB + Qwen3-VL ~7 GB + Whisper ~1.2 GB = tràn).
Không giết tiến trình, không ép gỡ model của chương trình khác. Chỉ:
  1. Khóa liên tiến trình (GUI / CLI / agent cùng máy): mỗi lúc chỉ một tác vụ AI nặng của KLACUT đặt chỗ GPU;
     tác vụ sau chờ trong hàng (có trạng thái chờ + Hủy). Lồng nhau trong cùng luồng không tự khóa chính mình.
  2. Trước khi chạy: đọc VRAM trống bằng nvidia-smi; thiếu thì chờ (báo "Chờ GPU…"), có thể gọi `free_fn`
     do chính KLACUT cấp — ví dụ gỡ model Qwen3-VL mà KLACUT đã nạp qua API Ollama keep_alive=0 (cơ chế an toàn
     chính thức của Ollama, không đụng model của chương trình khác).
  3. Quá thời gian chờ -> báo lỗi rõ ràng (GPUBusy), không treo giao diện vì mọi tác vụ đã chạy ở luồng nền.
Máy không có nvidia-smi: không chặn (chỉ dùng khóa hàng đợi).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

# VRAM cần thêm (MB) khi model CHƯA nạp — số đo thật trên máy chính (docs/render-local/report-hoan-thien.md)
NEED_MB = {"vl": 7200, "whisper": 1500, "tts": 7000}
MARGIN_MB = 600
LABEL = {"vl": "Qwen3-VL đọc hiểu", "whisper": "Whisper chép lời", "tts": "Tạo giọng TTS"}


class GPUBusy(RuntimeError):
    pass


class GPUCancelled(RuntimeError):
    pass


def runtime_dir() -> Path:
    la = os.environ.get("LOCALAPPDATA")
    if la:
        d = Path(la) / "KlacutRenderLocal"
    else:
        from .util import home_dir
        d = home_dir() / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d


def query() -> dict | None:
    """VRAM GPU 0 (MB): {"total", "used", "free"} hoặc None nếu không đọc được."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--query-gpu=memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"[gpu_guard] không chạy được nvidia-smi: {e}", file=sys.stderr)
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        t, u, f = (int(float(x)) for x in r.stdout.strip().splitlines()[0].split(","))
    except ValueError:
        return None
    return {"total": t, "used": u, "free": f}


def holders(limit: int = 3) -> list:
    """Tiến trình đang dùng nhiều VRAM nhất: [(tên, MB)] — để báo rõ vì sao phải chờ."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 3 and parts[2].isdigit():
            out.append((Path(parts[1]).name or parts[1], int(parts[2])))
    return sorted(out, key=lambda x: -x[1])[:limit]


HINT = {"python.exe": "AI Render Server (model giọng) tự nhả sau 10 phút không dùng",
        "ollama.exe": "Qwen3-VL (Ollama) tự nhả sau 10 phút", "ollama_llama_server.exe": "Qwen3-VL (Ollama)"}


def _who() -> str:
    h = holders()
    if not h:                     # Windows (WDDM) thường không báo VRAM từng tiến trình -> hỏi thẳng các dịch vụ AI
        parts = []
        try:
            from .quickedit.script import tts_server_loaded
            on = [k for k, v in (tts_server_loaded() or {}).items() if v and k.startswith("tts_")]
            if on:
                parts.append(f"AI Render Server đang giữ model giọng {on[0][4:].upper()} (tự nhả sau 10 phút không dùng)")
            from .quickedit.deep import ollama_loaded
            if ollama_loaded():
                parts.append("Qwen3-VL (Ollama) đang nạp")
        except Exception as e:                       # chỉ là thông tin thêm cho câu báo chờ
            print(f"[gpu_guard] không hỏi được dịch vụ AI: {e}", file=sys.stderr)
        return (" — " + "; ".join(parts)) if parts else ""
    return " — đang giữ VRAM: " + ", ".join(f"{n} {mb} MB" + (f" ({HINT[n.lower()]})" if n.lower() in HINT else "")
                                            for n, mb in h)


# ------------------------------------------------------------------ khóa liên tiến trình
_local = threading.local()


class _FileLock:
    def __init__(self, path: Path):
        self.path = path
        self.fh = None

    def try_acquire(self) -> bool:
        fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self.fh = fh
        return True

    def owner_info(self) -> dict:
        p = self.path.with_suffix(".json")
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def write_info(self, info: dict) -> None:
        try:
            self.path.with_suffix(".json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            print(f"[gpu_guard] không ghi được thông tin khóa: {e}", file=sys.stderr)

    def release(self) -> None:
        if self.fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
            self.fh = None


def _status(progress, text: str) -> None:
    if progress:
        try:
            progress(text)
        except Exception as e:            # lỗi hiển thị trạng thái không được làm hỏng tác vụ
            print(f"[gpu_guard] lỗi báo trạng thái: {e}", file=sys.stderr)


class Freer:
    """Giải phóng VRAM do CHÍNH KLACUT giữ, theo thứ tự an toàn (gọi lặp được; trả True khi vừa nhả được gì):
      - vl      : xin AI Render Server nhả model giọng (server chỉ nhả khi không câu nào đang tạo / chờ)
      - whisper : gỡ Qwen3-VL (Ollama keep_alive=0) rồi tới model giọng
      - tts     : gỡ Qwen3-VL
    Không bao giờ đụng chương trình / model ngoài KLACUT."""

    def __init__(self, task: str, progress=None):
        self.task, self.progress = task, progress
        self.log = []

    def _ollama(self) -> bool:
        from .quickedit import deep as DP
        if not DP.ollama_loaded():
            return False
        t0 = time.monotonic()
        DP.ollama_unload()
        self.log.append({"step": "ollama_unload", "s": round(time.monotonic() - t0, 2)})
        return True

    def _tts(self) -> bool:
        from .quickedit.script import tts_server_loaded
        if not any((tts_server_loaded() or {}).values()):
            return False
        from . import voice_v2 as V2
        _status(self.progress, "Xin AI Render Server nhả model giọng (chỉ khi không còn câu nào đang tạo)…")
        r = V2.release_tts(f"KLACUT cần GPU cho {LABEL.get(self.task, self.task)}", wait_s=15)
        self.log.append({"step": "release_tts", **{k: r.get(k) for k in ("ok", "released", "busy", "waited_s",
                                                                          "unload_s", "vram_before_mb",
                                                                          "vram_after_mb", "unsupported")}})
        if not r.get("ok"):
            _status(self.progress, f"Model giọng chưa nhả được: {r.get('busy') or r.get('failed')} — chờ tiếp")
        return bool(r.get("ok") and r.get("released"))

    def __call__(self) -> bool:
        steps = {"vl": (self._tts,), "whisper": (self._ollama, self._tts), "tts": (self._ollama,)}.get(self.task, ())
        for st in steps:
            try:
                if st():
                    return True
            except Exception as e:                     # dịch vụ AI không trả lời: vẫn chờ VRAM bình thường
                print(f"[gpu_guard] bước giải phóng {st.__name__} lỗi: {e}", file=sys.stderr)
        return False


@contextmanager
def slot(task: str, need_mb: int | None = None, progress=None, cancel=None, timeout: float = 900.0,
         poll: float = 2.0, free_fn="auto", vram_fn=None):
    """Đặt chỗ GPU cho một tác vụ. need_mb=None -> theo NEED_MB[task]; 0 = model đã nạp sẵn (chỉ xếp hàng).
    cancel: hàm trả True khi người dùng bấm Hủy. vram_fn: thay query() (kiểm thử).
    free_fn: "auto" = Freer(task) (nhả model của KLACUT theo thứ tự an toàn); None = không giải phóng gì;
    hàm tự viết: trả True khi vừa giải phóng được, False = chưa được (sẽ thử lại sau 4 s)."""
    depth = getattr(_local, "depth", 0)
    if depth:                                       # lồng trong cùng luồng: đã giữ chỗ
        _local.depth = depth + 1
        try:
            yield {"nested": True}
        finally:
            _local.depth -= 1
        return
    need = NEED_MB.get(task, 2000) if need_mb is None else int(need_mb)
    lab = LABEL.get(task, task)
    vram_fn = vram_fn or query
    lock = _FileLock(runtime_dir() / "gpu_guard.lock")
    t0 = time.monotonic()
    waited_lock = False
    while not lock.try_acquire():
        if cancel and cancel():
            raise GPUCancelled(f"Đã hủy khi chờ GPU ({lab})")
        if time.monotonic() - t0 > timeout:
            raise GPUBusy(f"GPU đang bận quá {timeout / 60:.0f} phút ({lock.owner_info().get('task', '?')}) — thử lại sau")
        o = lock.owner_info()
        _status(progress, f"Chờ GPU: đang có tác vụ {LABEL.get(o.get('task'), o.get('task', 'AI'))} "
                          f"(PID {o.get('pid', '?')}) — {lab} sẽ chạy ngay khi xong")
        waited_lock = True
        time.sleep(poll)
    try:
        lock.write_info({"task": task, "pid": os.getpid(), "since": time.strftime("%Y-%m-%dT%H:%M:%S")})
        if free_fn == "auto":
            free_fn = Freer(task, progress)
        last_free = None
        waited_msgs, who = [], ""
        info = vram_fn()
        while info is not None and need > 0 and info["free"] < need + MARGIN_MB:
            if free_fn is not None and (last_free is None or time.monotonic() - last_free > 4.0):
                last_free = time.monotonic()
                _status(progress, f"VRAM trống {info['free']} MB < cần {need + MARGIN_MB} MB — giải phóng model "
                                  "KLACUT đã nạp…")
                if free_fn():
                    time.sleep(0.5)
                    info = vram_fn()
                    continue
            if cancel and cancel():
                raise GPUCancelled(f"Đã hủy khi chờ VRAM ({lab})")
            if time.monotonic() - t0 > timeout:
                raise GPUBusy(f"Không đủ VRAM cho {lab}: trống {info['free']} MB, cần ~{need + MARGIN_MB} MB "
                              f"(đã chờ {timeout / 60:.0f} phút){_who()}. Đóng bớt chương trình dùng GPU rồi thử lại.")
            if not waited_msgs or time.monotonic() - waited_msgs[-1] > 15:      # tên tiến trình: 15 s/lần
                waited_msgs.append(time.monotonic())
                who = _who()
            _status(progress, f"Chờ GPU: VRAM trống {info['free']}/{info['total']} MB, {lab} cần ~{need + MARGIN_MB} MB"
                              f"{who} · đã chờ {time.monotonic() - t0:.0f}s / tối đa {timeout / 60:.0f} phút · bấm Hủy để dừng")
            time.sleep(poll)
            info = vram_fn()
        _local.depth = 1
        try:
            yield {"vram": info, "need": need, "waited": round(time.monotonic() - t0, 1), "waited_lock": waited_lock,
                   "freed": getattr(free_fn, "log", None)}
        finally:
            _local.depth = 0
    finally:
        lock.release()


def status() -> dict:
    """Trạng thái hiển thị: VRAM + tác vụ đang giữ chỗ (nếu có)."""
    lock = _FileLock(runtime_dir() / "gpu_guard.lock")
    busy = not lock.try_acquire()
    if not busy:
        lock.release()
    return {"vram": query(), "busy": busy, "owner": lock.owner_info() if busy else None}
