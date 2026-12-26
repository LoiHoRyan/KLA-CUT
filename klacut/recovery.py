"""Mốc 6 – KHÔI PHỤC KHI GIÁN ĐOẠN (đóng KLACUT bất ngờ, render lỗi, 8770 / Ollama ngừng, thiếu VRAM, mất file
nguồn, job bị hủy, Windows đăng xuất).

scan(dự án) -> những gì CHƯA XONG và những gì ĐÃ XONG, kiểm tính toàn vẹn file trung gian, và các lựa chọn
Tiếp tục / Mở bản lưu / Hủy. Nguyên tắc:
  - KHÔNG tự gọi lại API có thể tính phí: yêu cầu trả phí đang dở chỉ được GHI NHẬN "không rõ trạng thái"
    (hộp thoại duyệt lần sau tự cảnh báo), muốn chạy lại phải duyệt mới.
  - KHÔNG gửi lại job không rõ trạng thái (job của AI Render Server 8770): chỉ báo.
  - Tiếp tục xuất video (làm trên máy, miễn phí) = xếp lại job đúng cấu hình cũ, ghi ra file tạm mới.
  - KHÔNG xóa dữ liệu tạm còn cần (chỉ liệt kê; dọn cache là thao tác riêng có xem trước).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import export_pro as X


def _paid_open() -> list[dict]:
    """Yêu cầu trả phí đã DUYỆT nhưng không có dòng kết thúc (completed/error/unknown) — ứng dụng đóng giữa chừng."""
    try:
        from .ai_hub import cost
        lines = cost.ledger_path().read_text(encoding="utf-8").splitlines()[-2000:]
    except OSError:
        return []
    open_: dict = {}
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        k = (r.get("provider"), r.get("purpose"))
        if r.get("event") == "approved":
            open_[k] = r
        elif r.get("event") in ("completed", "error", "unknown", "denied", "blocked") and k in open_:
            open_.pop(k, None)
    return [{"provider": r.get("provider"), "purpose": r.get("purpose"), "model": r.get("model"), "time": r.get("t")}
            for r in open_.values()]


def record_paid_unknown(items: list[dict]) -> int:
    """Ghi 'unknown' vào sổ chi phí cho các yêu cầu đang dở (để lần duyệt sau CẢNH BÁO có thể đã bị tính phí).
    Chỉ thêm dòng, không xóa / sửa dòng cũ, không gửi request nào."""
    if not items:
        return 0
    from .ai_hub import cost
    with cost._LOCK, cost.ledger_path().open("a", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "unknown", "provider": it["provider"],
                                "purpose": it["purpose"], "model": it.get("model"),
                                "reason": f"KLACUT đóng khi yêu cầu đang chạy (duyệt lúc {it['time']}) — không rõ đã "
                                          "hoàn tất / tính phí chưa; KHÔNG tự gửi lại"}, ensure_ascii=False) + "\n")
    return len(items)


def _qe_tasks(sess_dir) -> tuple[list, dict | None]:
    p = Path(sess_dir) / "quickedit" / "qe.json"
    if not p.exists():
        return [], None
    try:
        from .quickedit import store
        st = store.load(sess_dir)
    except Exception as e:                          # qe.json hỏng cả bản sao: báo, không sửa
        return [], {"error": str(e)}
    tasks = [dict(name=k, **v) for k, v in (st.get("tasks") or {}).items() if v.get("status") == "running"]
    info = {"step": st.get("step"), "recovered": st.get("_recovered"), "revision": st.get("revision")}
    sc = st.get("script") or {}
    segs = sc.get("segments") or []
    if segs:
        ok = [g for g in segs if g.get("file") and Path(g["file"]).exists()]
        info["voice"] = {"segments": len(segs), "files_ok": len(ok),
                         "missing": [g.get("id") for g in segs if g.get("file") and not Path(g["file"]).exists()][:20]}
    return tasks, info


def _leftovers(sess_dir) -> dict:
    d = Path(sess_dir)
    tmp = [str(f) for pat in ("*.tmp", "quickedit/*.tmp", "versions/.V*.dang_luu", "exports/*.dang_xuat.mp4")
           for f in d.glob(pat)]
    locks = []
    for f in list(d.glob("*.lock")) + list(d.glob("quickedit/*.lock")) + list(d.glob("versions/*.lock")):
        try:
            age = time.time() - f.stat().st_mtime
        except OSError:
            continue
        locks.append({"path": str(f), "age_s": round(age)})
    return {"temp": tmp, "locks": locks}


def _project_ok(sess_dir) -> dict:
    from . import project as P
    p = Path(sess_dir) / "project.json"
    try:
        d = P.load_json(p)
    except (OSError, ValueError) as e:
        hist = sorted((Path(sess_dir) / "history").glob("[0-9]*.json"))
        return {"ok": False, "error": str(e), "last_snapshot": str(hist[-1]) if hist else None}
    newer = int(d.get("version", 1)) > P.VERSION
    return {"ok": not newer, "revision": d.get("revision"),
            "error": "dự án tạo bởi KLACUT mới hơn" if newer else None}


def scan(sess_dir) -> dict:
    """Báo cáo khôi phục cho một dự án (chỉ đọc + liệt kê; không sửa gì)."""
    jobs_all = X.jobs(sess_dir)
    inter = X.interrupted(sess_dir)
    done = [j for j in jobs_all if j.get("status") == "done"]
    for j in done:
        j["out_ok"] = Path(j.get("out", "")).exists()
    qe_tasks, qe_info = _qe_tasks(sess_dir)
    paid = _paid_open()
    left = _leftovers(sess_dir)
    from . import versions as V
    try:
        vers = V.index(sess_dir)["versions"]
    except V.VersionError as e:
        vers = [{"error": str(e)}]
    need = bool(inter or qe_tasks or paid or not _project_ok(sess_dir)["ok"])
    return {"project": _project_ok(sess_dir), "needs_attention": need,
            "exports_interrupted": inter, "exports_done": [{"id": j["id"], "out": j["out"], "out_ok": j["out_ok"]}
                                                          for j in done[-20:]],
            "qe_tasks_interrupted": qe_tasks, "qe": qe_info, "paid_unknown": paid, "leftovers": left,
            "versions": len([v for v in vers if "id" in v]), "last_version": (vers[-1] if vers and "id" in vers[-1] else None),
            "options": ["continue", "open_saved", "cancel"]}


def resolve(sess, choice: str, *, queue: X.ExportQueue | None = None) -> dict:
    """continue: xếp lại job xuất bị gián đoạn (máy làm, miễn phí), đánh dấu tác vụ Quick Edit dở là 'interrupted'
                 (bấm lại nút để chạy — TTS đã tạo được dùng lại từ bộ đệm), ghi 'unknown' cho yêu cầu trả phí dở.
       open_saved: không chạy lại gì; đánh dấu job/tác vụ dở là 'interrupted' (dùng bản đã lưu).
       cancel: đánh dấu job dở là 'cancelled'."""
    if choice not in ("continue", "open_saved", "cancel"):
        raise ValueError("choice = continue | open_saved | cancel")
    rep = scan(sess.dir)
    out = {"choice": choice, "requeued": [], "marked": [], "paid_marked_unknown": 0}
    for j in rep["exports_interrupted"]:
        part = Path(j.get("part") or "")
        st = "cancelled" if choice == "cancel" else "interrupted"
        X.mark_interrupted(sess.dir, j["id"], st, "gián đoạn (ứng dụng đóng / mất điện) — "
                           + ("đã xếp lại" if choice == "continue" else "không chạy lại"))
        out["marked"].append(j["id"])
        if part.exists():
            bad = part.with_name(part.stem.replace(".dang_xuat", "") + f".gian_doan_{j['id']}.mp4")
            os.replace(part, bad)                    # giữ lại để kiểm tra, không xóa; job mới ghi file tạm khác
            out.setdefault("kept_partial", []).append(str(bad))
        if choice == "continue":
            q = queue or X.ExportQueue(sess)
            cfg = dict(j["cfg"])
            if Path(j["out"]).exists() and not cfg.get("overwrite"):
                out.setdefault("errors", []).append(f"{j['out']} đã tồn tại — không ghi đè, hãy xuất với tên khác")
                continue
            nj = q.add(cfg, j["out"])
            out["requeued"].append(nj["id"])
            if queue is None:
                q.start()
                out["_queue"] = q
    if rep["qe_tasks_interrupted"]:
        from .quickedit import store
        st = store.load(sess.dir)
        for t in rep["qe_tasks_interrupted"]:
            st.setdefault("tasks", {})[t["name"]] = {**{k: v for k, v in t.items() if k != "name"},
                                                    "status": "interrupted", "ended": store._now()}
        store.log(st, f"Khôi phục: {len(rep['qe_tasks_interrupted'])} tác vụ bị gián đoạn — bấm lại để chạy tiếp "
                      "(phần đã xong được giữ / dùng lại bộ đệm)", "warn")
        store.save(sess.dir, st)
    out["paid_marked_unknown"] = record_paid_unknown(rep["paid_unknown"])
    return out
