"""XÁC NHẬN QUYỀN SỬ DỤNG (consent).

Loại (tách riêng, không thay nhau):
  face          quyền dùng KHUÔN MẶT / ngoại hình của người trong ảnh nhân vật
  voice         quyền dùng / mô phỏng GIỌNG NÓI của một người (clone giọng)
  source_video  quyền chỉnh sửa / tái tạo VIDEO NGUỒN (video của bạn hoặc được phép)
  cloud_upload  đồng ý gửi tài nguyên lên dịch vụ AI bên ngoài (từng job vẫn phải bấm duyệt riêng)

Nguyên tắc:
- Tải ảnh lên KHÔNG phải là bằng chứng đồng ý. Phải có bản ghi do người dùng xác nhận (attest=True + tên người xác nhận).
- Có phạm vi, thời điểm, hạn (tùy chọn), bằng chứng (file, tùy chọn), thu hồi được. Thu hồi -> chặn job mới.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from .store import RemakeProject, _atomic_write, now

KINDS = {"face": "Khuôn mặt / ngoại hình", "voice": "Giọng nói", "source_video": "Chỉnh sửa video nguồn",
         "cloud_upload": "Gửi dữ liệu lên dịch vụ AI bên ngoài"}

ATTEST_TEXT = {
    "face": "Tôi xác nhận người trong ảnh đã đồng ý cho dùng khuôn mặt/ngoại hình của họ để tạo video bằng AI trong phạm vi ghi dưới đây.",
    "voice": "Tôi xác nhận chủ giọng nói đã đồng ý RIÊNG cho việc tạo/mô phỏng giọng của họ bằng AI trong phạm vi ghi dưới đây.",
    "source_video": "Tôi xác nhận tôi sở hữu hoặc được phép chỉnh sửa, tái tạo video nguồn này.",
    "cloud_upload": "Tôi đồng ý gửi các tài nguyên của remake này lên dịch vụ AI bên ngoài khi tôi duyệt từng việc.",
}


class ConsentError(RuntimeError):
    def __init__(self, kind: str, msg: str):
        super().__init__(msg)
        self.kind = kind


def _file(rp: RemakeProject) -> Path:
    return rp.dir / "consent.json"


def load(rp: RemakeProject) -> list[dict]:
    f = _file(rp)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def _save(rp: RemakeProject, recs: list[dict]) -> None:
    _atomic_write(_file(rp), recs)


def add(rp: RemakeProject, kind: str, subject: str, scope: str, granted_by: str, attest: bool,
        evidence: list[str] | None = None, expires: str | None = None, commercial: bool = True,
        note: str = "") -> dict:
    if kind not in KINDS:
        raise ValueError(f"Loại đồng ý không hợp lệ: {kind}. Có: {list(KINDS)}")
    if not attest:
        raise ConsentError(kind, "Phải tích xác nhận (attest) — tải ảnh lên không phải là bằng chứng đồng ý.")
    if not (granted_by or "").strip():
        raise ConsentError(kind, "Cần tên người xác nhận.")
    if kind in ("face", "voice") and not (subject or "").strip():
        raise ConsentError(kind, "Cần tên người được dùng khuôn mặt/giọng nói.")
    if not (scope or "").strip():
        raise ConsentError(kind, "Cần ghi phạm vi sử dụng (vd. video quảng cáo sản phẩm X trên TikTok/Facebook, 12 tháng).")
    ev = []
    for e in evidence or []:
        dst, digest = rp.import_file(e, "consent")
        ev.append({"path": str(dst), "sha256": digest, "name": Path(e).name})
    rec = {"id": "cs_" + uuid.uuid4().hex[:8], "kind": kind, "subject": (subject or "").strip(), "scope": scope.strip(),
           "commercial": bool(commercial), "granted_by": granted_by.strip(), "granted_at": now(),
           "attestation": ATTEST_TEXT[kind], "evidence": ev, "expires": expires or None,
           "revoked_at": None, "revoked_reason": "", "note": note}
    recs = load(rp)
    recs.append(rec)
    _save(rp, recs)
    return rec


def revoke(rp: RemakeProject, cid: str, reason: str = "") -> dict:
    recs = load(rp)
    for r in recs:
        if r["id"] == cid:
            if r["revoked_at"]:
                return r
            r["revoked_at"], r["revoked_reason"] = now(), reason
            _save(rp, recs)
            return r
    raise KeyError(f"Không có bản ghi đồng ý {cid}")


def status(rec: dict) -> str:
    if rec.get("revoked_at"):
        return "revoked"
    if rec.get("expires") and rec["expires"] < time.strftime("%Y-%m-%d"):
        return "expired"
    return "valid"


def find_valid(rp: RemakeProject, kind: str, subject: str | None = None) -> dict | None:
    for r in reversed(load(rp)):
        if r["kind"] != kind or status(r) != "valid":
            continue
        if subject and r["subject"] and r["subject"].strip().lower() != subject.strip().lower():
            continue
        return r
    return None


def require(rp: RemakeProject, kind: str, subject: str | None = None) -> dict:
    r = find_valid(rp, kind, subject)
    if r is None:
        who = f" cho '{subject}'" if subject else ""
        raise ConsentError(kind, f"Thiếu bản ghi đồng ý hợp lệ: {KINDS[kind]}{who} (chưa có, đã thu hồi hoặc hết hạn).")
    return r


def needed_for(data: dict, job_kind: str, provider_is_cloud: bool) -> list[tuple[str, str | None]]:
    """Danh sách (loại đồng ý, người) mà job cần."""
    need: list[tuple[str, str | None]] = []
    modes = data.get("modes", {})
    subj = data.get("subject") or None
    if job_kind in ("character_replace", "full_remake") and modes.get("character") in ("face", "full"):
        need += [("face", subj), ("source_video", None)]
    if job_kind in ("product_replace", "full_remake") and modes.get("product") == "replace":
        need.append(("source_video", None))
    if job_kind in ("voice_clone",):
        need.append(("voice", data.get("dialogue", {}).get("voice_owner") or None))
    if job_kind in ("dub", "full_remake") and modes.get("dialogue") == "dub":
        need.append(("source_video", None))
    if job_kind == "dub_tts":                    # clone giọng người thật -> cần đồng ý GIỌNG NÓI của đúng người đó
        dub = data.get("dub") or {}
        used = {ln.get("voice") or dub.get("voice") for ln in dub.get("lines", []) if ln.get("mode", "dub") == "dub"}
        for r in dub.get("voice_refs", []):
            if f"clone:{r['id']}" in used:
                need.append(("voice", r.get("subject") or None))
        from .dubbing import my_voice as MV          # giọng của tôi (LoRA / clone hồ sơ) = giọng người thật
        for v in sorted(x for x in used if MV.is_mine(x)):
            need.append(("voice", MV.subject_for(v)))
    if job_kind == "dub_mix":                    # thay lời trong video nguồn -> cần quyền chỉnh sửa video nguồn
        need.append(("source_video", None))
    if provider_is_cloud:
        need.append(("cloud_upload", None))
    seen, out = set(), []
    for k in need:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def purge_sensitive(rp: RemakeProject) -> dict:
    """Xóa ảnh nhân vật + file bằng chứng đồng ý của remake này (bản sao trong remake, KHÔNG đụng file gốc của bạn)."""
    removed = 0
    for sub in ("characters", "consent"):
        d = rp.dir / "assets" / sub
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
                    removed += 1
    rp.edit(lambda d: d.update(characters=[]), "Xóa dữ liệu nhạy cảm (ảnh nhân vật)")
    recs = load(rp)
    for r in recs:
        for e in r.get("evidence", []):
            e["path"] = "(đã xóa)"
    _save(rp, recs)
    return {"files_removed": removed}
