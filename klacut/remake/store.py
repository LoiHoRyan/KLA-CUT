"""REMAKE PROJECT: dữ liệu riêng của 1 lần remake, nằm trong <dự án KLACUT>/remake/<id>/ — KHÔNG đụng project.json.

<id>/remake.json        trạng thái hiện tại (nguồn, ảnh nhân vật, ảnh sản phẩm, thoại, chế độ, phiên bản…)
<id>/history/NNNN.json  ảnh chụp sau mỗi thay đổi -> Undo/Redo riêng cho remake
<id>/assets/…           BẢN SAO tài nguyên (file gốc của bạn không bị sửa)
<id>/versions/<vid>/    kết quả từng lần dựng (preview)
<id>/jobs.json          hàng đợi việc (jobs.py)
<id>/consent.json       bản ghi đồng ý (consent.py)
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from ..util import file_lock

SCHEMA = 1
CHAR_SLOTS = {"front": "Chính diện", "side45": "Nghiêng 45°", "side90": "Nghiêng 90°", "full": "Toàn thân",
              "extra": "Ảnh thêm"}
PRODUCT_VIEWS = {"front": "Mặt trước", "back": "Mặt sau", "left": "Góc trái", "right": "Góc phải",
                 "detail": "Chi tiết logo / nhãn"}
MODES = {"character": ["keep", "face", "full"], "product": ["keep", "replace"],
         "dialogue": ["keep", "voiceover", "dub"]}
MODE_LABELS = {"keep": "Giữ nguyên", "face": "Thay khuôn mặt", "full": "Thay toàn bộ nhân vật",
               "replace": "Thay sản phẩm", "voiceover": "Lồng tiếng mới", "dub": "Lồng tiếng + khớp khẩu hình"}
VERSION_STATES = ["preview_ready", "approved", "rejected", "applied"]


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def sha256(path: str | Path, limit_mb: int = 4096) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write(path: Path, data: dict, attempts: int = 40) -> None:
    """Ghi nguyên tử (file tạm rồi thay thế). Windows từ chối thay thế (WinError 5) khi tiến trình khác — giao diện
    đang đọc jobs.json để cập nhật tiến độ, phần mềm diệt virus, công cụ sao lưu — mở file đúng tích tắc đó -> thử lại
    tới ~4 giây rồi mới báo lỗi thật (trước đây job lồng tiếng có lúc hỏng 'Lỗi nội bộ: PermissionError')."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for i in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.1)


def read_json_retry(path: Path, attempts: int = 40):
    """Đọc JSON; Windows có thể từ chối mở (PermissionError) đúng lúc file đang được thay thế -> thử lại ngắn."""
    for i in range(attempts):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.05)


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)                       # cùng ổ NTFS: không tốn thêm dung lượng
    except Exception:
        shutil.copy2(src, dst)


def remake_root(project_dir: str | Path) -> Path:
    return Path(project_dir) / "remake"


def new_data(rid: str, name: str) -> dict:
    return {"schema": SCHEMA, "id": rid, "name": name, "created": now(), "updated": now(),
            "modes": {"character": "keep", "product": "keep", "dialogue": "keep"},
            "source": None, "characters": [], "products": [],
            "dialogue": {"script": "", "voice": "vi-VN-HoaiMyNeural", "speed": 1.0, "lipsync": False,
                         "keep_background": True},
            "subject": "", "ai_label": True, "scenes": [], "versions": [], "applied": []}


class RemakeProject:
    def __init__(self, path: Path):
        self.dir = Path(path)
        self.file = self.dir / "remake.json"
        self.hist = self.dir / "history"

    # ------------------------------------------------------------ tạo / mở
    @classmethod
    def create(cls, project_dir: str | Path, name: str = "Remake") -> "RemakeProject":
        rid = time.strftime("rm_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
        rp = cls(remake_root(project_dir) / rid)
        rp.dir.mkdir(parents=True, exist_ok=False)
        for d in ("assets/source", "assets/characters", "assets/products", "assets/consent", "versions", "history"):
            (rp.dir / d).mkdir(parents=True, exist_ok=True)
        data = new_data(rid, name)
        _atomic_write(rp.file, data)
        rp._snapshot(data, 0, "Tạo remake")
        return rp

    @classmethod
    def open(cls, project_dir: str | Path, rid: str) -> "RemakeProject":
        rp = cls(remake_root(project_dir) / rid)
        if not rp.file.exists():
            raise FileNotFoundError(f"Không có remake '{rid}'")
        return rp

    @staticmethod
    def list(project_dir: str | Path) -> list[dict]:
        out = []
        root = remake_root(project_dir)
        if not root.exists():
            return out
        for d in sorted(root.iterdir()):
            f = d / "remake.json"
            if f.exists():
                try:
                    j = json.loads(f.read_text(encoding="utf-8"))
                    out.append({"id": j["id"], "name": j.get("name"), "created": j.get("created"),
                                "versions": len(j.get("versions", []))})
                except Exception:
                    continue
        return out

    # ------------------------------------------------------------ đọc / ghi có lịch sử
    def load(self) -> dict:
        return json.loads(self.file.read_text(encoding="utf-8"))

    def _log(self) -> dict:
        f = self.hist / "log.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        return {"pos": 0, "top": 0, "labels": {}}

    def _snapshot(self, data: dict, n: int, label: str) -> None:
        self.hist.mkdir(exist_ok=True)
        _atomic_write(self.hist / f"{n:04d}.json", data)
        log = self._log() if n else {"pos": 0, "top": 0, "labels": {}}
        log["pos"], log["top"] = n, n
        log["labels"][str(n)] = label
        _atomic_write(self.hist / "log.json", log)

    def edit(self, fn, label: str):
        """fn(data) sửa tại chỗ; ghi file + ảnh chụp lịch sử (bỏ nhánh redo cũ)."""
        with file_lock(self.file):
            data = self.load()
            work = copy.deepcopy(data)
            res = fn(work)
            if work == data:
                return res
            work["updated"] = now()
            _atomic_write(self.file, work)
            log = self._log()
            n = log["pos"] + 1
            self._snapshot(work, n, label)
            return res

    def undo(self) -> str:
        with file_lock(self.file):
            log = self._log()
            if log["pos"] <= 0:
                raise RuntimeError("Không còn gì để hoàn tác")
            label = log["labels"].get(str(log["pos"]), "")
            log["pos"] -= 1
            self._restore(log)
            return label

    def redo(self) -> str:
        with file_lock(self.file):
            log = self._log()
            if log["pos"] >= log["top"]:
                raise RuntimeError("Không còn gì để làm lại")
            log["pos"] += 1
            self._restore(log)
            return log["labels"].get(str(log["pos"]), "")

    def _restore(self, log: dict) -> None:
        snap = json.loads((self.hist / f"{log['pos']:04d}.json").read_text(encoding="utf-8"))
        cur = self.load()
        snap["versions"] = _merge_versions(snap.get("versions", []), cur.get("versions", []))
        _atomic_write(self.file, snap)
        _atomic_write(self.hist / "log.json", log)

    def history(self) -> dict:
        log = self._log()
        return {"pos": log["pos"], "top": log["top"],
                "can_undo": log["pos"] > 0, "can_redo": log["pos"] < log["top"],
                "items": [{"n": int(k), "label": v} for k, v in sorted(log["labels"].items(), key=lambda x: int(x[0]))]}

    # ------------------------------------------------------------ tài nguyên (luôn sao chép, không sửa file gốc)
    def import_file(self, src: str | Path, sub: str) -> tuple[Path, str]:
        src = Path(src).expanduser().resolve()
        if not src.exists():
            raise FileNotFoundError(f"Không thấy file: {src}")
        digest = sha256(src)
        dst = self.dir / "assets" / sub / f"{digest[:12]}{src.suffix.lower()}"
        if not dst.exists():
            _link_or_copy(src, dst)
        return dst, digest


def _merge_versions(snap_versions: list, cur_versions: list) -> list:
    """Undo/redo chỉ đảo các thay đổi do người dùng sửa; phiên bản đã dựng (file thật) luôn giữ lại."""
    have = {v["id"] for v in snap_versions}
    out = [dict(v) for v in snap_versions]
    cur = {v["id"]: v for v in cur_versions}
    for v in out:
        if v["id"] in cur:
            v["path"] = cur[v["id"]].get("path", v.get("path"))
    for v in cur_versions:
        if v["id"] not in have:
            out.append(v)
    return out
