"""Session: mo du an tren dia, chay lenh nguyen tu, Undo/Redo (History).

Moi ben (CLI, MCP, GUI, agent) deu di qua Session.execute() nen moi thay doi
deu la mot muc History co the Undo, ghi ro 'actor' (ai lam).
"""
from __future__ import annotations

import time
from pathlib import Path

from . import project as P
from .util import file_lock


class Session:
    def __init__(self, directory: str | Path):
        self.dir = Path(directory).expanduser().resolve()
        self.path = self.dir / "project.json"
        self.hist_dir = self.dir / "history"
        self.log_path = self.hist_dir / "log.json"
        self.assets = self.dir / "assets"
        from . import luts as _luts                   # LUT nhập ngoài đã chép vào <dự án>/luts -> dùng được ở máy khác
        _luts.add_search_dir(self.dir / "luts")

    # ------------------------------------------------------------ tao / mo
    @classmethod
    def create(cls, directory: str | Path, name: str | None = None, width: int = 1080,
               height: int = 1920, fps: int = 30) -> "Session":
        s = cls(directory)
        if s.path.exists():
            raise FileExistsError(f"Đã có dự án tại {s.dir}")
        s.dir.mkdir(parents=True, exist_ok=True)
        s.assets.mkdir(exist_ok=True)
        s.hist_dir.mkdir(exist_ok=True)
        proj = P.new_project(name or s.dir.name, width, height, fps)
        with file_lock(s.path):
            P.save_json(s.path, proj)
            s._write_snapshot(proj, 0)
            P.save_json(s.log_path, {"pointer": 0, "counter": 0, "entries": [
                {"rev": 0, "label": "Tạo dự án", "actor": "system", "time": time.time(), "file": "0000.json"}]})
        return s

    @classmethod
    def open(cls, directory: str | Path) -> "Session":
        s = cls(directory)
        if not s.path.exists():
            raise FileNotFoundError(f"Không thấy dự án (project.json) trong {s.dir}")
        s.assets.mkdir(exist_ok=True)
        s.migrate_if_needed()
        return s

    def migrate_if_needed(self) -> dict | None:
        """24/11/2026: dự án CŨ -> bố cục track mới (nhóm VIDEO / AUDIO, đánh số lại A1..An theo vai trò) + tách kênh
        hình / kênh tiếng. SAO LƯU project.json gốc vào backups/ TRƯỚC khi đổi; ghi 1 mục Lịch sử (Hoàn tác được).
        Chạy lại không làm gì (đã đánh dấu track_layout)."""
        import shutil
        with file_lock(self.path):
            proj = self.load()
            if not P.needs_layout_migration(proj):
                return None
            bdir = self.dir / "backups"
            bdir.mkdir(exist_ok=True)
            bak = bdir / f"project_truoc_bo_cuc_track_moi_{time.strftime('%Y%m%d_%H%M%S')}.json"
            shutil.copy2(self.path, bak)
            work = P.deep(proj)
            rep = P.migrate_all(work)
            rep["backup"] = str(bak)
            self._commit(work, "Chuyển bố cục track mới + tách hình / tiếng", "system")
            return rep

    def load(self) -> dict:
        return P.load_json(self.path)

    def mtime(self) -> float:
        return self.path.stat().st_mtime if self.path.exists() else 0.0

    # ------------------------------------------------------------ history
    def _snap_file(self, n: int) -> Path:
        return self.hist_dir / f"{n:04d}.json"

    def _write_snapshot(self, proj: dict, n: int) -> None:
        self.hist_dir.mkdir(exist_ok=True)
        P.save_json(self._snap_file(n), proj)

    def _log(self) -> dict:
        if not self.log_path.exists():
            proj = self.load()
            self._write_snapshot(proj, 0)
            return {"pointer": 0, "counter": 0, "entries": [
                {"rev": 0, "label": "Khoi tao", "actor": "system", "time": time.time(), "file": "0000.json"}]}
        return P.load_json(self.log_path)

    def history(self) -> dict:
        log = self._log()
        return {"pointer": log["pointer"], "entries": [
            {"index": i, "label": e["label"], "actor": e["actor"], "time": e["time"],
             "current": i == log["pointer"]} for i, e in enumerate(log["entries"])],
            "can_undo": log["pointer"] > 0, "can_redo": log["pointer"] < len(log["entries"]) - 1}

    def _commit(self, proj: dict, label: str, actor: str) -> int:
        log = self._log()
        log["entries"] = log["entries"][: log["pointer"] + 1]  # bo nhanh redo
        log["counter"] += 1
        proj["revision"] = log["counter"]
        n = log["counter"]
        self._write_snapshot(proj, n)
        log["entries"].append({"rev": n, "label": label, "actor": actor, "time": time.time(),
                               "file": f"{n:04d}.json"})
        log["pointer"] = len(log["entries"]) - 1
        P.save_json(self.path, proj)
        P.save_json(self.log_path, log)
        return n

    def _step(self, delta: int, actor: str) -> dict:
        with file_lock(self.path):
            log = self._log()
            target = log["pointer"] + delta
            if target < 0 or target >= len(log["entries"]):
                raise RuntimeError("Không còn gì để Undo." if delta < 0 else "Không còn gì để Redo.")
            proj = P.load_json(self.hist_dir / log["entries"][target]["file"])
            log["counter"] += 1
            proj["revision"] = log["counter"]
            log["pointer"] = target
            P.save_json(self.path, proj)
            P.save_json(self.log_path, log)
            return {"revision": proj["revision"], "label": log["entries"][target]["label"]}

    def undo(self, actor: str = "user") -> dict:
        return self._step(-1, actor)

    def redo(self, actor: str = "user") -> dict:
        return self._step(+1, actor)

    # ------------------------------------------------------------ chay lenh
    def execute(self, name: str, args: dict | None = None, *, actor: str = "cli",
                dry_run: bool = False, expect_revision: int | None = None):
        from .commands import REGISTRY, Ctx, normalize_name
        name = normalize_name(name)
        if name not in REGISTRY:
            raise KeyError(f"Lệnh không tồn tại: {name}. Dùng 'klacut commands' để xem danh sách.")
        cmd = REGISTRY[name]
        from .license import check_command      # bản cài hết dùng thử: khóa xuất + AI (sửa dự án vẫn được)
        check_command(name, cmd.kind)
        args = dict(args or {})
        if cmd.kind == "action" or cmd.kind == "query":
            ctx = Ctx(self, self.load(), actor)
            return cmd.func(ctx, **cmd.clean(args))
        return self._edit(lambda ctx: cmd.func(ctx, **cmd.clean(args)), name, actor,
                          dry_run=dry_run, expect_revision=expect_revision)

    def _edit(self, mutate, name, actor, *, dry_run=False, expect_revision=None):
        from .commands import Ctx

        with file_lock(self.path):
            proj = self.load()
            if expect_revision is not None and proj["revision"] != expect_revision:
                raise RuntimeError(f"Du an da thay doi (revision {proj['revision']}, ban mong doi "
                                   f"{expect_revision}). Doc lai roi thu lai.")
            if P.needs_layout_migration(proj):      # dự án cũ chưa mở qua GUI (CLI / MCP / sau Hoàn tác về bản cũ)
                P.migrate_all(proj)
                P.sync_linked_audio(proj)
            work = P.deep(proj)
            ctx = Ctx(self, work, actor)
            result = mutate(ctx)
            # Phase 7: câu lồng tiếng AI gắn neo vào cảnh quay -> đặt lại vị trí sau mọi thay đổi
            # (không có clip lồng tiếng thì không làm gì).
            from .remake.dubbing.timeline import sync as _dub_sync
            _dub_sync(work, proj)
            P.ensure_av_split(work)          # 24/11: clip video có tiếng -> clip tiếng LIÊN KẾT trên track AUDIO
            P.sync_linked_audio(work)        # âm thanh gốc đã tách đi theo clip video (không tách thì không làm gì)
            # Khóa được áp dụng cho mọi bên sửa: GUI, CLI và agent.
            for old_track in proj['tracks']:
                if not old_track.get('locked'):
                    continue
                new_track = next((t for t in work['tracks'] if t['id'] == old_track['id']), None)
                if new_track is None or new_track['clips'] != old_track['clips']:
                    raise RuntimeError(f"Track {old_track['id']} đang khóa. Mở khóa trước khi sửa.")
            oc, nc = proj.get("captions", {}), work.get("captions", {})
            if oc.get("locked") and nc.get("locked") and oc.get("items") != nc.get("items"):
                raise RuntimeError("Track Phụ đề đang khóa. Mở khóa trước khi sửa.")
            errs = P.check_overlaps(work)
            if errs:
                raise RuntimeError("Lenh bi huy vi chong clip: " + "; ".join(errs))
            label = ctx.label or name
            if dry_run:
                return {"dry_run": True, "label": label, "result": result,
                        "would_change": work != proj}
            rev = self._commit(work, label, actor)
            if isinstance(result, dict):
                result = {**result, "revision": rev}
            else:
                result = {"result": result, "revision": rev}
            return result
