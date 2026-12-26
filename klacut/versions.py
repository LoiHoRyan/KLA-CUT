"""Mốc 6 – LỊCH SỬ PHIÊN BẢN BẢN DỰNG (Bản dựng V1, V2, V3…) — KHÁC tên track V1/V2 trên Timeline.

<dự án>/versions/index.json + <dự án>/versions/V0001/{project.json, qe.json?, qc_latest.json?, thumb.jpg}
Mỗi phiên bản: thời gian, ghi chú, ảnh xem trước, cấu hình + EDL (qe.json), project.json, danh sách asset
(đường dẫn / còn hay mất / kích thước), trạng thái QC, revision.
KHÔNG BAO GIỜ xóa phiên bản. Khôi phục = (1) tự lưu phiên bản "trước khi khôi phục", (2) áp nội dung phiên bản chọn
thành MỘT lệnh sửa (một bước Undo/Redo của dự án), (3) tùy chọn khôi phục cả Quick Edit (qe.json).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from . import project as P
from .secretscan import scrub

SCHEMA = 1
KINDS = {"manual": "Lưu tay", "auto": "Tự động", "before_restore": "Trước khi khôi phục",
         "before_autofix": "Trước khi Auto QC sửa", "build": "Bản dựng Quick Edit", "before_rebuild": "Trước khi dựng lại phần"}


class VersionError(RuntimeError):
    pass


def vdir(sess_dir) -> Path:
    return Path(sess_dir) / "versions"


def _index_path(sess_dir) -> Path:
    return vdir(sess_dir) / "index.json"


def index(sess_dir) -> dict:
    p = _index_path(sess_dir)
    if not p.exists():
        return {"schema": SCHEMA, "versions": []}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise VersionError(f"versions/index.json hỏng ({e}) — file được giữ nguyên") from e
    if int(d.get("schema", 1)) > SCHEMA:
        raise VersionError("Lịch sử phiên bản tạo bởi bản KLACUT mới hơn — hãy cập nhật")
    return d


def _write_index(sess_dir, d: dict) -> None:
    p = _index_path(sess_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"index.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False, indent=2))
        f.flush()
        os.fsync(f.fileno())
    if p.exists():
        shutil.copy2(p, p.with_name("index.json.bak"))
    os.replace(tmp, p)


def assets(proj: dict) -> list[dict]:
    out = []
    for mid, m in proj.get("media", {}).items():
        pth = m.get("path") or ""
        f = Path(pth)
        ok = bool(pth) and f.exists()
        st = f.stat() if ok else None
        out.append({"media": mid, "name": m.get("name") or f.name, "kind": m.get("kind"), "path": pth, "exists": ok,
                    "size": st.st_size if st else None, "mtime": int(st.st_mtime) if st else None})
    return out


def _summary(proj: dict) -> dict:
    return {"duration": round(P.timeline_duration(proj), 3), "clips": sum(len(t["clips"]) for t in proj["tracks"]),
            "tracks": len(proj["tracks"]), "captions": len(proj["captions"]["items"]),
            "size": f"{proj['settings']['width']}x{proj['settings']['height']}", "revision": proj.get("revision")}


def save(sess, note: str = "", kind: str = "manual", thumb: bool = True, with_qe: bool = True) -> dict:
    """Lưu phiên bản mới (không ghi đè phiên bản nào). Khóa file: hai cửa sổ lưu cùng lúc không đè số phiên bản."""
    from .util import file_lock
    if kind not in KINDS:
        raise VersionError(f"Loại phiên bản lạ: {kind}")
    vdir(sess.dir).mkdir(parents=True, exist_ok=True)
    with file_lock(_index_path(sess.dir), timeout=120):
        return _save_locked(sess, note, kind, thumb, with_qe)


def _save_locked(sess, note, kind, thumb, with_qe) -> dict:
    proj = sess.load()
    d = index(sess.dir)
    n = max([v["n"] for v in d["versions"]] or [0]) + 1
    vid = f"V{n}"
    folder = vdir(sess.dir) / f"V{n:04d}"
    tmpf = vdir(sess.dir) / f".V{n:04d}.dang_luu"
    if tmpf.exists():
        shutil.rmtree(tmpf)                      # thư mục tạm dang dở của chính lần lưu trước (chưa thành phiên bản)
    tmpf.mkdir(parents=True)
    clean, red = scrub(proj)
    (tmpf / "project.json").write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    files = {"project": f"{folder.name}/project.json"}
    qe_info = None
    qp = Path(sess.dir) / "quickedit" / "qe.json"
    if with_qe and qp.exists():
        try:
            qe = json.loads(qp.read_text(encoding="utf-8"))
            qe_c, r2 = scrub(qe)
            red += r2
            (tmpf / "qe.json").write_text(json.dumps(qe_c, ensure_ascii=False, indent=2), encoding="utf-8")
            files["qe"] = f"{folder.name}/qe.json"
            ed = (qe.get("edl") or {}).get("entries") or []
            qe_info = {"step": qe.get("step"), "mode": qe.get("mode"), "scenes": len(ed),
                       "approved": sum(1 for e in ed if e.get("approved")), "revision": qe.get("revision"),
                       "aspect": (qe.get("config") or {}).get("aspect")}
        except ValueError as e:
            qe_info = {"error": f"qe.json hỏng, không lưu kèm: {e}"}
    qc = None
    lq = Path(sess.dir) / "qc" / "latest.json"
    if lq.exists():
        try:
            rep = json.loads(lq.read_text(encoding="utf-8"))
            shutil.copy2(lq, tmpf / "qc_latest.json")
            files["qc"] = f"{folder.name}/qc_latest.json"
            qc = {"overall": rep.get("overall"), "counts": rep.get("counts"), "revision": rep.get("revision"),
                  "created": rep.get("created"), "current": rep.get("revision") == proj.get("revision")}
        except ValueError:
            qc = {"error": "qc/latest.json hỏng"}
    th = None
    if thumb:
        try:
            from .preview import render_still
            D = P.timeline_duration(proj)
            png = tmpf / "thumb.png"
            render_still(proj, min(max(D * 0.3, 0.0), max(D - 0.1, 0.0)), png, scale=0.25)
            th = f"{folder.name}/thumb.png"
        except Exception as e:                  # thiếu file nguồn… -> phiên bản vẫn lưu, ghi rõ không có ảnh
            th = None
            qe_info = {**(qe_info or {}), "thumb_error": f"{type(e).__name__}: {str(e)[:200]}"}
    os.replace(tmpf, folder)
    from .quickedit.sequence import edl_hash
    eh = None
    if qe_info and "scenes" in qe_info:
        try:
            eh = edl_hash(json.loads((folder / "qe.json").read_text(encoding="utf-8")))
        except (ValueError, KeyError, TypeError):
            eh = None
    v = {"id": vid, "n": n, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note, "kind": kind,
         "kind_label": KINDS[kind], "files": files, "thumb": th, "assets": assets(proj), "qc": qc, "qe": qe_info,
         "edl_hash": eh, "summary": _summary(proj), "secrets_redacted": red}
    d["versions"].append(v)
    _write_index(sess.dir, d)
    return v


def get(sess_dir, vid: str) -> dict:
    for v in index(sess_dir)["versions"]:
        if v["id"] == vid:
            return v
    raise VersionError(f"Không có phiên bản {vid}")


def load_project(sess_dir, vid: str) -> dict:
    v = get(sess_dir, vid)
    p = json.loads((vdir(sess_dir) / v["files"]["project"]).read_text(encoding="utf-8"))
    if int(p.get("version", 1)) > P.VERSION:
        raise VersionError("Phiên bản này tạo bởi KLACUT mới hơn — không khôi phục được")
    return p


def compare(sess_dir, a: str, b: str | None = None, current: dict | None = None) -> dict:
    """So sánh phiên bản a với b (hoặc với dự án hiện tại)."""
    from .qc.autofix import diff
    pa = load_project(sess_dir, a)
    pb = load_project(sess_dir, b) if b else current
    if pb is None:
        raise VersionError("Thiếu phiên bản để so")
    va = get(sess_dir, a)
    vb = get(sess_dir, b) if b else None
    out = {"a": a, "b": b or "hiện tại", "summary_a": _summary(pa), "summary_b": _summary(pb), "changes": diff(pa, pb)}
    if b and va.get("files", {}).get("qe") and vb.get("files", {}).get("qe"):
        qa = json.loads((vdir(sess_dir) / va["files"]["qe"]).read_text(encoding="utf-8"))
        qb = json.loads((vdir(sess_dir) / vb["files"]["qe"]).read_text(encoding="utf-8"))
        ea = {e["id"]: e for e in (qa.get("edl") or {}).get("entries", [])}
        eb = {e["id"]: e for e in (qb.get("edl") or {}).get("entries", [])}
        out["storyboard"] = {"added": sorted(set(eb) - set(ea)), "removed": sorted(set(ea) - set(eb)),
                             "changed": sorted(k for k in set(ea) & set(eb) if ea[k] != eb[k])}
    return out


def restore(sess, vid: str, *, restore_qe: bool = False, actor: str = "user") -> dict:
    """Khôi phục: lưu phiên bản 'trước khi khôi phục' rồi áp phiên bản chọn thành MỘT bước Undo. Không xóa lịch sử."""
    target = load_project(sess.dir, vid)
    before = save(sess, f"Tự lưu trước khi khôi phục {vid}", kind="before_restore", thumb=False)
    res = sess.execute("version_apply", {"version": vid}, actor=actor)
    out = {"restored": vid, "saved_before": before["id"], "revision": res.get("revision"),
           "clips": sum(len(t["clips"]) for t in target["tracks"])}
    if restore_qe:
        v = get(sess.dir, vid)
        if not v["files"].get("qe"):
            out["qe"] = "phiên bản không có dữ liệu Quick Edit"
        else:
            from .quickedit import store
            st = store.migrate(json.loads((vdir(sess.dir) / v["files"]["qe"]).read_text(encoding="utf-8")))
            cur = store.load(sess.dir) if (Path(sess.dir) / "quickedit" / "qe.json").exists() else None
            st["revision"] = int((cur or {}).get("revision", 0))
            store.log(st, f"Khôi phục Quick Edit từ phiên bản {vid} (bản trước đã lưu thành {before['id']})")
            store.save(sess.dir, st)
            out["qe"] = "đã khôi phục"
    return out
