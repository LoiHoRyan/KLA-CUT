"""Chạy Auto QC và lưu báo cáo trong <dự án>/qc/ (JSON + bản dễ đọc .md + .html).

Ba chế độ dùng chung một bộ kiểm:
  static  : chỉ dữ liệu dự án + lớp chữ (nhanh) — dùng làm PREFLIGHT trước khi xuất
  draft   : static + đo thật trên bản nháp đã dựng (xem trước Quick Edit / Timeline)
  final   : static + đo thật trên file MP4 đã xuất (kèm kiểm tra file xuất ở export_pro.verify)
"""
from __future__ import annotations

import html as _html
import json
import os
import tempfile
import time
from pathlib import Path

from .. import project as P
from ..secretscan import scan_text
from . import measure, static
from .findings import (KINDS, SEV_LABEL, STATUS_LABEL, Report, apply_status, blocking, dumps, finding, to_text)

STATIC_REQUIRED = {"Media nguồn (tồn tại / codec / audio / điểm vào-ra)",
                   "Timeline (khoảng trống / chồng / chuyển cảnh / duration / mute)",
                   "Âm thanh trên timeline (trùng tiếng / giọng bị cắt)",
                   "Phụ đề / chữ (thời gian hiện, chồng, rỗng, lặp từ)",
                   "Lớp chữ: tràn khung / cắt chữ / vùng an toàn"}
MEASURE_REQUIRED = {"Giải mã toàn bộ file", "Khung đen / đứng hình (blackdetect, freezedetect + so với nguồn)",
                    "Độ sáng / độ nét / tỷ lệ / kéo méo (khung giữa mỗi cảnh)",
                    "Âm thanh (mức, đỉnh, mất tiếng, nhiễu, che lời)"}


def qc_dir(sess_dir) -> Path:
    d = Path(sess_dir) / "qc"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_state(sess_dir) -> dict:
    p = Path(sess_dir) / "qc" / "state.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {"marks": {}, "_broken": True}
    return {"marks": {}}


def mark(sess_dir, fid: str, status: str, note: str = "") -> dict:
    from .findings import STATUS
    if status not in STATUS:
        raise ValueError(f"Trạng thái lạ: {status}. Có: {', '.join(STATUS)}")
    st = load_state(sess_dir)
    st.setdefault("marks", {})[fid] = {"status": status, "note": note, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _atomic(qc_dir(sess_dir) / "state.json", json.dumps(st, ensure_ascii=False, indent=2))
    lp = Path(sess_dir) / "qc" / "latest.json"
    if lp.exists():
        try:
            rep = json.loads(lp.read_text(encoding="utf-8"))
            apply_status(rep, st)
            _atomic(lp, dumps(rep))
        except ValueError:
            pass
    return st["marks"][fid]


def check_secrets(rep, sess_dir) -> None:
    hits = []
    for name in ("project.json", "quickedit/qe.json"):
        f = Path(sess_dir) / name
        if f.exists():
            h = scan_text(f.read_text(encoding="utf-8", errors="replace"))
            if h:
                hits.append((name, sorted(set(h))))
    for name, provs in hits:
        rep.add(finding("QC08", "secret_in_project", "ERROR", "verified", "Phát hiện API key nằm trong file dự án",
                        evidence=f"{name}: có key dạng {', '.join(provs)} (giá trị không hiển thị)",
                        fix="Xóa key khỏi nội dung dự án; dùng AI && Chi phí để lưu key mã hóa"))
    rep.ran("Không có API key trong dự án", "QC08")


def run(proj: dict, sess_dir=None, *, video=None, final: bool = False, draft: bool = False, scope: dict | None = None,
        text_layer: bool = True, qe_analysis: dict | None = None, render_draft: bool = False, cancel=None,
        progress=None, target: str = "timeline", relink_dirs=None) -> dict:
    """Chạy QC. render_draft=True và không có video -> dựng bản nháp (nửa độ phân giải) để đo thật."""
    rep = Report(scope=scope or {}, target=target)
    say = progress or (lambda t: None)
    say("QC: kiểm dữ liệu dự án…")
    static.run_all(rep, proj, sess_dir, scope, text_layer=text_layer, relink_dirs=relink_dirs)
    if sess_dir:
        try:
            check_secrets(rep, sess_dir)
        except OSError as e:
            rep.ran("Không có API key trong dự án", "QC08", "error", str(e))
    required = set(STATIC_REQUIRED) if text_layer else set(STATIC_REQUIRED) - {"Lớp chữ: tràn khung / cắt chữ / vùng an toàn"}
    tmpd = None
    extra = {}
    if video is None and render_draft and not static_blocks(rep):
        from ..render import render
        tmpd = tempfile.TemporaryDirectory(prefix="klacut_qcdraft_")
        video = Path(tmpd.name) / "qc_nhap.mp4"
        say("QC: dựng bản nháp để đo…")
        t0 = time.time()
        try:
            render(P.deep(proj), video, draft=True, cancel=cancel)
            extra["draft_seconds"] = round(time.time() - t0, 1)
            draft = True
        except Exception as e:
            rep.ran("Dựng bản nháp để đo", "QC08", "error", f"{type(e).__name__}: {e}")
            video = None
    try:
        if video is not None:
            say("QC: đo hình / tiếng trên bản dựng…")
            gaps = [(f["t0"], f["t1"]) for f in rep.findings if f["code"] in ("gap", "tail_gap") and f["t0"] is not None]
            has_gap = lambda a, b: any(min(b, g1) - max(a, g0) > 0.05 for g0, g1 in gaps)
            measure.run_all(rep, proj, video, final=final, draft=draft, scope=scope, qe_analysis=qe_analysis,
                            has_gap=has_gap)
            required |= MEASURE_REQUIRED
            extra["video"] = str(video) if not tmpd else "(bản nháp tạm để đo)"
        elif render_draft:
            rep.ran("Đo trên bản dựng", "QC01", "skipped", "không dựng được bản nháp (có lỗi chặn ở trên)")
    finally:
        if tmpd is not None:
            tmpd.cleanup()
    out = rep.to_dict(required=required, mode="final" if final else ("draft" if video else "static"),
                      duration=round(P.timeline_duration(proj), 3), revision=proj.get("revision"), **extra)
    if sess_dir:
        apply_status(out, load_state(sess_dir))
        out["overall"] = Report_overall(out, required)
    return out


def static_blocks(rep) -> bool:
    return any(f["severity"] == "BLOCKER" for f in rep.findings)


def Report_overall(rep: dict, required: set) -> str:
    """Kết luận lại sau khi gắn trạng thái người dùng (BLOCKER đã 'handled' vẫn chặn nếu chưa sửa thật)."""
    from .findings import OVERALL_LABEL
    if any(c["status"] == "error" for c in rep["checks"]):
        ov = "QC_LOI"
    elif not required <= {c["name"] for c in rep["checks"] if c["status"] == "ok"}:
        ov = "CHUA_DU"
    else:
        live = [f for f in rep["findings"] if f["status"] == "open" or (f["severity"] == "BLOCKER" and f["status"] != "fixed")]
        ov = ("CHAN" if any(f["severity"] == "BLOCKER" for f in live) else
              "LOI" if any(f["severity"] == "ERROR" for f in live) else
              "CANH_BAO" if any(f["severity"] == "WARNING" for f in live) else "DAT")
    rep["overall_label"] = OVERALL_LABEL[ov]
    return ov


def save(sess_dir, rep: dict, stem: str | None = None) -> dict:
    from ..secretscan import scrub
    rep, _n = scrub(rep)                     # báo cáo không bao giờ chứa API key (kể cả trích lời phụ đề)
    d = qc_dir(sess_dir)
    stem = stem or time.strftime("qc_%Y%m%d_%H%M%S")
    paths = {"json": d / f"{stem}.json", "md": d / f"{stem}.md", "html": d / f"{stem}.html"}
    _atomic(paths["json"], dumps(rep))
    _atomic(paths["md"], to_text(rep))
    _atomic(paths["html"], html(rep))
    _atomic(d / "latest.json", dumps(rep))
    return {k: str(v) for k, v in paths.items()}


def latest(sess_dir) -> dict | None:
    p = Path(sess_dir) / "qc" / "latest.json"
    if not p.exists():
        return None
    rep = json.loads(p.read_text(encoding="utf-8"))
    return apply_status(rep, load_state(sess_dir))


def preflight(proj: dict, sess_dir=None, relink_dirs=None) -> dict:
    """QC trước khi xuất (nhanh, không dựng). BLOCKER -> chặn xuất. Dự án cũ không có metadata QC vẫn chạy được."""
    rep = run(proj, sess_dir, text_layer=True, target="preflight", relink_dirs=relink_dirs)
    rep["blocking"] = [f["id"] for f in blocking(rep)]
    rep["can_export"] = not rep["blocking"]
    return rep


COLORS = {"BLOCKER": "#F25555", "ERROR": "#FF8A4C", "WARNING": "#F2C94C", "INFO": "#7FA7D9"}


def html(rep: dict) -> str:
    e = _html.escape
    rows = []
    for f in rep.get("findings", []):
        pos = "" if f["t0"] is None else f"{f['t0']:.2f}s" + ("" if f["t1"] is None else f"–{f['t1']:.2f}s")
        rows.append(f"<tr><td style='color:{COLORS[f['severity']]}'><b>{e(f['severity'])}</b></td><td>{e(f['qc'])}</td>"
                    f"<td>{e(f['title'])}<div class=s>{e(f.get('evidence') or '')}</div></td><td>{e(pos)}</td>"
                    f"<td>{e(str(f.get('clip') or ''))}</td><td>{e(KINDS[f['kind']])}</td><td>{f['confidence']:.0%}</td>"
                    f"<td>{e(f.get('fix') or '')}</td><td>{e(STATUS_LABEL.get(f['status'], f['status']))}</td></tr>")
    checks = "".join(f"<li>{e(c['qc'])} · {e(c['name'])}: <b>{e(c['status'])}</b> {e(c.get('note') or '')}</li>"
                     for c in rep.get("checks", []))
    cnt = " · ".join(f"{SEV_LABEL[k]} {v}" for k, v in rep["counts"].items())
    return ("<!doctype html><meta charset=utf-8><title>Auto QC</title><style>body{background:#16181D;color:#E6E9EF;"
            "font:14px Segoe UI,Arial}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #2A2F38;"
            "padding:6px;text-align:left;vertical-align:top}.s{color:#98A3B3;font-size:12px}</style>"
            f"<h2>Auto QC — {e(rep.get('overall_label', ''))}</h2><p>{e(rep.get('created', ''))} · {e(cnt)}</p>"
            f"<table><tr><th>Mức</th><th>QC</th><th>Phát hiện</th><th>Vị trí</th><th>Clip</th><th>Loại</th><th>Tin cậy</th>"
            f"<th>Khắc phục</th><th>Trạng thái</th></tr>{''.join(rows)}</table><h3>Phép kiểm</h3><ul>{checks}</ul>")
