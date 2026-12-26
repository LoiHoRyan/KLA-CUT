"""Một phát hiện QC và báo cáo QC.

Mỗi phát hiện có: QC ID, severity, vị trí trên Timeline, clip / track, bằng chứng (số đo), ngưỡng, độ tin cậy,
cách khắc phục đề xuất, trạng thái xử lý — và LOẠI:
  verified  = lỗi đã xác minh (đo / đối chiếu dữ liệu chắc chắn)
  threshold = cảnh báo dựa trên ngưỡng (số đo vượt ngưỡng, có thể là chủ ý)
  ai        = nhận định của bộ phát hiện AI (khuôn mặt…) — cần người dùng xem lại
Báo cáo KHÔNG BAO GIỜ "ĐẠT" khi có phép kiểm bị lỗi hoặc không chạy được (trạng thái QC_LOI / CHUA_DU).
"""
from __future__ import annotations

import hashlib
import json
import time

SEVERITIES = ("BLOCKER", "ERROR", "WARNING", "INFO")
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
SEV_LABEL = {"BLOCKER": "Chặn xuất", "ERROR": "Lỗi", "WARNING": "Cảnh báo", "INFO": "Thông tin"}
KINDS = {"verified": "Lỗi đã xác minh", "threshold": "Cảnh báo theo ngưỡng", "ai": "Nhận định AI – cần người xem"}
GROUPS = {
    "QC01": "Hình ảnh bất thường", "QC02": "Chất lượng hình", "QC03": "Âm thanh", "QC04": "Đồng bộ",
    "QC05": "Phụ đề và văn bản", "QC06": "Timeline và chuyển cảnh", "QC07": "Nhận diện thương hiệu",
    "QC08": "Media và export",
}
STATUS = ("open", "handled", "fixed", "ignored")
STATUS_LABEL = {"open": "Chưa xử lý", "handled": "Đã xử lý (người dùng)", "fixed": "Đã sửa tự động",
                "ignored": "Bỏ qua"}
# Kết luận chung của báo cáo
OVERALL_LABEL = {"DAT": "ĐẠT (mọi phép kiểm đã chạy, không có lỗi)", "CANH_BAO": "Có cảnh báo cần xem",
                 "LOI": "Có lỗi", "CHAN": "Có lỗi CHẶN XUẤT", "QC_LOI": "QC bị lỗi — KHÔNG kết luận đạt",
                 "CHUA_DU": "Chưa đủ phép kiểm — KHÔNG kết luận đạt"}


def _fid(qc: str, code: str, clip, track, t0) -> str:
    raw = f"{qc}|{code}|{clip or ''}|{track or ''}|{'' if t0 is None else round(float(t0), 1)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def finding(qc: str, code: str, severity: str, kind: str, title: str, *, t0=None, t1=None, track=None, clip=None,
            evidence: str = "", measured=None, threshold=None, confidence: float = 1.0, fix: str = "",
            autofix: dict | None = None, detail: str = "") -> dict:
    if qc not in GROUPS:
        raise ValueError(f"QC ID lạ: {qc}")
    if severity not in SEV_RANK:
        raise ValueError(f"Mức độ lạ: {severity}")
    if kind not in KINDS:
        raise ValueError(f"Loại phát hiện lạ: {kind}")
    return {"id": _fid(qc, code, clip, track, t0), "qc": qc, "group": GROUPS[qc], "code": code,
            "severity": severity, "kind": kind, "title": title, "detail": detail,
            "t0": None if t0 is None else round(float(t0), 3), "t1": None if t1 is None else round(float(t1), 3),
            "track": track, "clip": clip, "evidence": evidence, "measured": measured, "threshold": threshold,
            "confidence": round(float(confidence), 2), "fix": fix, "autofix": autofix, "status": "open"}


class Report:
    """Gom phát hiện + nhật ký từng phép kiểm (đã chạy / lỗi / bỏ qua có lý do)."""

    def __init__(self, scope: dict | None = None, target: str = "timeline"):
        self.findings: list[dict] = []
        self.checks: list[dict] = []
        self.scope = scope or {}
        self.target = target
        self.t0 = time.time()

    def add(self, f: dict) -> None:
        sc = self.scope
        if sc.get("t0") is not None and f.get("t0") is not None:
            a, b = float(sc["t0"]), float(sc.get("t1") or 1e9)
            e = f["t1"] if f.get("t1") is not None else f["t0"]
            if e < a - 1e-3 or f["t0"] > b + 1e-3:
                return
        if sc.get("clips") and f.get("clip") and f["clip"] not in sc["clips"] and f.get("t0") is None:
            return
        if any(x["id"] == f["id"] for x in self.findings):
            return
        self.findings.append(f)

    def ran(self, name: str, qc: str, status: str = "ok", note: str = "", seconds: float | None = None) -> None:
        """status: ok | error | skipped. error = phép kiểm hỏng (KHÔNG coi là đạt)."""
        self.checks.append({"name": name, "qc": qc, "status": status, "note": str(note)[:600],
                            "seconds": None if seconds is None else round(seconds, 2)})

    def overall(self, required: set | None = None) -> str:
        if any(c["status"] == "error" for c in self.checks):
            return "QC_LOI"
        if required:
            done = {c["name"] for c in self.checks if c["status"] == "ok"}
            if not required <= done:
                return "CHUA_DU"
        live = [f for f in self.findings if f["status"] in ("open",)]
        if any(f["severity"] == "BLOCKER" for f in live):
            return "CHAN"
        if any(f["severity"] == "ERROR" for f in live):
            return "LOI"
        if any(f["severity"] == "WARNING" for f in live):
            return "CANH_BAO"
        if not self.checks:
            return "CHUA_DU"
        return "DAT"

    def to_dict(self, required: set | None = None, **extra) -> dict:
        self.findings.sort(key=lambda f: (SEV_RANK[f["severity"]], f["t0"] if f["t0"] is not None else -1, f["qc"]))
        cnt = {s: sum(1 for f in self.findings if f["severity"] == s) for s in SEVERITIES}
        ov = self.overall(required)
        return {"schema": 1, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "target": self.target,
                "scope": self.scope, "overall": ov, "overall_label": OVERALL_LABEL[ov], "counts": cnt,
                "checks": self.checks, "findings": self.findings, "seconds": round(time.time() - self.t0, 2),
                **extra}


def blocking(rep: dict) -> list:
    """Các phát hiện BLOCKER còn mở — xuất bị chặn khi còn."""
    return [f for f in rep.get("findings", []) if f["severity"] == "BLOCKER" and f["status"] == "open"]


def apply_status(rep: dict, state: dict) -> dict:
    """Gắn trạng thái người dùng đã đánh dấu (theo id ổn định) vào báo cáo mới chạy lại."""
    marks = (state or {}).get("marks", {})
    for f in rep.get("findings", []):
        m = marks.get(f["id"])
        # "fixed" chỉ là nhật ký: phát hiện xuất hiện LẠI ở lần đo mới (vd. sau Undo) thì vẫn là lỗi đang mở
        if m and m.get("status") in ("handled", "ignored", "open"):
            f["status"] = m["status"]
            f["status_note"] = m.get("note", "")
    return rep


def to_text(rep: dict) -> str:
    """Bản dễ đọc (Markdown) của báo cáo."""
    L = [f"# Báo cáo Auto QC — {rep.get('created', '')}", "",
         f"**Kết luận:** {rep['overall_label']}  ", f"Đối tượng: {rep.get('target')} · thời gian chạy {rep.get('seconds')} s",
         "", "| Mức | Số |", "|---|---|"]
    for s in SEVERITIES:
        L.append(f"| {SEV_LABEL[s]} ({s}) | {rep['counts'].get(s, 0)} |")
    L += ["", "## Phép kiểm đã chạy", ""]
    for c in rep.get("checks", []):
        st = {"ok": "đã chạy", "error": "LỖI", "skipped": "bỏ qua"}.get(c["status"], c["status"])
        L.append(f"- {c['qc']} · {c['name']}: **{st}**" + (f" — {c['note']}" if c.get("note") else ""))
    L += ["", "## Phát hiện", ""]
    if not rep.get("findings"):
        L.append("Không có phát hiện.")
    for f in rep.get("findings", []):
        pos = "" if f["t0"] is None else f" @ {_t(f['t0'])}" + ("" if f["t1"] is None else f"–{_t(f['t1'])}")
        L.append(f"### [{f['severity']}] {f['qc']} {f['title']}{pos}")
        L.append(f"- Loại: {KINDS[f['kind']]} · độ tin cậy {f['confidence']:.0%} · trạng thái: "
                 f"{STATUS_LABEL.get(f['status'], f['status'])}")
        if f.get("track") or f.get("clip"):
            L.append(f"- Track/clip: {f.get('track') or '-'} / {f.get('clip') or '-'}")
        if f.get("evidence"):
            L.append(f"- Bằng chứng: {f['evidence']}")
        if f.get("threshold") is not None:
            L.append(f"- Ngưỡng: {f['threshold']}")
        if f.get("fix"):
            L.append(f"- Cách khắc phục: {f['fix']}" + (" (có sửa tự động an toàn)" if (f.get("autofix") or {}).get("safe")
                                                        else (" (có đề xuất sửa — cần duyệt)" if f.get("autofix") else "")))
        L.append("")
    return "\n".join(L)


def _t(x: float) -> str:
    x = float(x)
    return f"{int(x // 60)}:{x % 60:05.2f}"


def dumps(rep: dict) -> str:
    return json.dumps(rep, ensure_ascii=False, indent=2)
