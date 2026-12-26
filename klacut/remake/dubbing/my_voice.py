"""GIỌNG CỦA TÔI trong lồng tiếng AI Remake (Phase 3A): LoRA đã nghiệm thu + clone tức thì từ hồ sơ giọng, từ điển phát âm.

Mã giọng trong remake.json["dub"]:
  lora:<id hồ sơ>      giọng LoRA đã nghiệm thu trong Voice Studio (runs.json["active"]) — PyTorch/GPU (envs/voicetrain)
  myclone:<id hồ sơ>   clone tức thì từ câu mẫu của hồ sơ giọng (như Voice Studio) — ONNX/CPU (envs/vieneu)

Công tắc (~/.klacut/voice_integration.json), TẤT CẢ MẶC ĐỊNH TẮT — chỉ bật khi chủ giọng duyệt (Phase 3A giai đoạn 4):
  lora_video           cho phép chọn / tạo giọng LoRA trong lồng tiếng
  myclone_video        cho phép chọn / tạo giọng clone tức thì của hồ sơ trong lồng tiếng
  lexicon_all_voices   áp từ điển phát âm (bản đang dùng) cho cả giọng có sẵn / clone từ file mẫu
Giọng của tôi (lora / myclone) LUÔN đọc theo từ điển phát âm đang dùng (đúng như lúc nghiệm thu).
Tắt công tắc hoặc "Quay lại giọng cũ" trong Voice Studio -> giọng của tôi bị ẩn và job bị chặn (quay lại giọng cũ).

Biến môi trường KLACUT_MY_VOICE_FLAGS (vd "lora_video,myclone_video") CHỈ dùng cho kiểm thử — không ghi vào file,
giao diện hiện cảnh báo khi đang dùng.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from ...util import home_dir

FLAGS = ("lora_video", "myclone_video", "lexicon_all_voices")
FLAG_LABELS = {"lora_video": "Cho phép giọng LoRA của tôi trong lồng tiếng / video",
               "myclone_video": "Cho phép giọng clone tức thì của tôi trong lồng tiếng / video",
               "lexicon_all_voices": "Áp từ điển phát âm cho cả giọng có sẵn / clone từ file mẫu"}
APPROVE_PHRASE = "TOI DUYET"
LORA_SPEED_DEFAULT = 0.9          # THỬ NGHIỆM: giọng LoRA đo nhanh hơn giọng thật ~16% (chưa phải giá trị tối ưu)
_SHA_CACHE: dict[tuple, str] = {}


class MyVoiceError(RuntimeError):
    pass


# ------------------------------------------------------------------ công tắc
def settings_path() -> Path:
    return home_dir() / "voice_integration.json"


def _read() -> dict:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def test_override() -> set[str]:
    return {x.strip() for x in (os.environ.get("KLACUT_MY_VOICE_FLAGS") or "").split(",") if x.strip() in FLAGS}


def settings() -> dict:
    d = _read()
    out = {k: bool(d.get(k, False)) for k in FLAGS}
    raw = (os.environ.get("KLACUT_MY_VOICE_FLAGS") or "").strip()
    if raw:                                          # KIỂM THỬ: công tắc = đúng danh sách này ("none" = tắt hết)
        out = {k: k in test_override() for k in FLAGS}
    out["test_override"] = sorted(test_override()) or (["none"] if raw else [])
    out["lora_speed"] = float(d.get("lora_speed", LORA_SPEED_DEFAULT))
    out["lora_max_chars"] = int(d.get("lora_max_chars", 256))
    out["history"] = d.get("history", [])
    out["approved"] = d.get("approved")
    return out


def set_flags(changes: dict, reason: str, confirm: str = "") -> dict:
    """Bật cần gõ đúng câu xác nhận; tắt (quay lại giọng cũ) thì không cần. Ghi lịch sử, file ghi nguyên tử."""
    bad = [k for k in changes if k not in FLAGS]
    if bad:
        raise ValueError(f"Công tắc không hợp lệ: {bad}")
    turning_on = [k for k, v in changes.items() if v]
    if turning_on and confirm.strip().upper() != APPROVE_PHRASE:
        raise MyVoiceError(f"Bật {turning_on} cần chủ giọng gõ xác nhận '{APPROVE_PHRASE}'")
    d = _read()
    before = {k: bool(d.get(k, False)) for k in FLAGS}
    for k, v in changes.items():
        d[k] = bool(v)
    if turning_on:
        info = lora_status()
        d["approved"] = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "flags": turning_on,
                         "adapter": info.get("adapter"), "adapter_sha256": info.get("adapter_sha256"),
                         "lexicon_version": info.get("lexicon_version"), "lexicon_sha256": info.get("lexicon_sha256")}
    d.setdefault("history", []).append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "from": before,
                                        "to": {k: bool(d.get(k, False)) for k in FLAGS}, "reason": reason})
    d["schema"] = 1
    f = settings_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)
    return settings()


def set_lora_speed(v: float, reason: str = "") -> dict:
    """Tốc độ mặc định của giọng LoRA (chỉ áp cho câu không đặt tốc độ riêng); 0,8–1,25."""
    v = round(float(v), 3)
    if not 0.8 <= v <= 1.25:
        raise ValueError("Tốc độ LoRA phải trong 0,8–1,25")
    d = _read()
    old = d.get("lora_speed", LORA_SPEED_DEFAULT)
    d["lora_speed"] = v
    d.setdefault("history", []).append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "lora_speed": [old, v],
                                        "reason": reason or "đổi tốc độ LoRA"})
    d["schema"] = 1
    f = settings_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)
    return settings()


def set_lora_max_chars(n: int, reason: str = "") -> dict:
    """Độ dài tối đa (ký tự, sau từ điển) của MỘT đoạn tạo giọng LoRA: câu dài hơn được tách tại dấu phẩy rồi theo từ.
    256 = như mặc định VieNeu (không tách thêm)."""
    n = int(n)
    if not 40 <= n <= 256:
        raise ValueError("lora_max_chars phải trong 40–256")
    d = _read()
    old = d.get("lora_max_chars", 256)
    d["lora_max_chars"] = n
    d.setdefault("history", []).append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "lora_max_chars": [old, n],
                                        "reason": reason or "đổi độ dài đoạn tạo giọng LoRA"})
    d["schema"] = 1
    f = settings_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)
    return settings()


def rollback(reason: str = "quay lại giọng cũ") -> dict:
    return set_flags({k: False for k in FLAGS}, reason)


# ------------------------------------------------------------------ hồ sơ giọng / LoRA / từ điển
def _profiles() -> list[dict]:
    try:
        from ...voicestudio import store as VS
        return VS.list_profiles()
    except Exception:
        return []


def _runs(pid: str) -> dict:
    from ...voicestudio import store as VS
    f = VS.VoiceProfile.open(pid).dir / "training" / "runs.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"runs": {}, "active": None}


def file_sha256(p: Path) -> str:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _SHA_CACHE:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        _SHA_CACHE[key] = h.hexdigest()
    return _SHA_CACHE[key]


def lexicon_info() -> dict:
    from ...voicestudio import lexicon as LX
    st = LX.Store(home_dir() / "voice_lexicon")
    try:
        v = st.active_version()
    except Exception:
        return {"version": None, "path": None, "sha256": None}
    return {"version": v, "path": str(st.path(v)), "sha256": LX.sha(st.load(v))}


def lora_status(pid: str | None = None) -> dict:
    """Giọng LoRA đã nghiệm thu của hồ sơ (mặc định hồ sơ đầu tiên có LoRA nghiệm thu)."""
    profs = [p for p in _profiles() if pid in (None, p["id"])]
    out = {"available": False, "reason": "Chưa có hồ sơ giọng", "profile": None}
    for p in profs:
        try:
            act = _runs(p["id"]).get("active")
        except Exception:
            act = None
        out = {"available": False, "profile": p["id"], "owner": p["owner"], "consent_valid": p["consent_valid"],
               "reason": "Chưa nghiệm thu LoRA nào trong Voice Studio"}
        if not act:
            continue
        ad = Path(act["adapter"])
        lex = lexicon_info()
        out.update(adapter=str(ad), run=act.get("run"), since=act.get("since"), checkpoint=ad.name,
                   lexicon_version=lex["version"], lexicon_path=lex["path"], lexicon_sha256=lex["sha256"])
        if not (ad / "adapter_model.safetensors").exists() or not (ad / "adapter_config.json").exists():
            out["reason"] = f"Không thấy file adapter đã nghiệm thu: {ad}"
            return out
        out["adapter_sha256"] = file_sha256(ad / "adapter_model.safetensors")
        if not p["consent_valid"]:
            out["reason"] = "Đồng ý của chủ giọng đã bị thu hồi"
            return out
        if not lex["path"]:
            out["reason"] = "Chưa có từ điển phát âm"
            return out
        appr = _read().get("approved") or {}
        if appr.get("adapter_sha256") and appr["adapter_sha256"] != out["adapter_sha256"]:
            out["reason"] = "Adapter khác bản đã được duyệt cho video — cần duyệt lại"
            out["approved_mismatch"] = True
            return out
        out.update(available=True, reason="")
        return out
    return out


def myclone_status(pid: str | None = None) -> dict:
    profs = [p for p in _profiles() if pid in (None, p["id"])]
    for p in profs:
        from ...voicestudio import store as VS
        d = VS.VoiceProfile.open(p["id"]).dir / "training" / "dataset_v1" / "train.jsonl.zv"
        lex = lexicon_info()
        st = {"available": False, "profile": p["id"], "owner": p["owner"], "consent_valid": p["consent_valid"],
              "training_dir": str(d.parent.parent), "lexicon_version": lex["version"], "lexicon_path": lex["path"],
              "lexicon_sha256": lex["sha256"]}
        if not d.exists():
            st["reason"] = "Hồ sơ chưa có dữ liệu đóng băng (dataset_v1) để lấy câu mẫu giọng"
        elif not p["consent_valid"]:
            st["reason"] = "Đồng ý của chủ giọng đã bị thu hồi"
        elif not lex["path"]:
            st["reason"] = "Chưa có từ điển phát âm"
        else:
            st.update(available=True, reason="")
        return st
    return {"available": False, "reason": "Chưa có hồ sơ giọng", "profile": None}


# ------------------------------------------------------------------ giọng trong lồng tiếng
def kind(voice: str | None) -> str:
    """'lora' | 'myclone' | 'clone' (file mẫu) | 'preset' | 'default'"""
    if not voice:
        return "default"
    for k in ("lora", "myclone", "clone"):
        if voice.startswith(k + ":"):
            return k
    return "preset"


def is_mine(voice: str | None) -> bool:
    return kind(voice) in ("lora", "myclone")


def options() -> list[dict]:
    """Mục 'Giọng của tôi' cho danh sách chọn giọng — CHỈ khi công tắc tương ứng bật và giọng dùng được."""
    s, out = settings(), []
    if s["lora_video"]:
        st = lora_status()
        if st["available"]:
            ck = str(st["checkpoint"])
            num = str(int(ck.split("-")[-1])) if ck.split("-")[-1].isdigit() else ck
            out.append({"id": f"lora:{st['profile']}", "label": f"Giọng của tôi – LoRA {num} (đã nghiệm thu, {ck})",
                        "kind": "lora"})
    if s["myclone_video"]:
        st = myclone_status()
        if st["available"]:
            out.append({"id": f"myclone:{st['profile']}", "label": "Giọng của tôi — clone tức thì (giọng cũ)",
                        "kind": "myclone"})
    return out


def check_voice(voice: str) -> dict:
    """Giọng của tôi có ĐƯỢC PHÉP dùng cho lồng tiếng lúc này không -> thông tin để tạo giọng; không thì MyVoiceError."""
    k = kind(voice)
    pid = voice.split(":", 1)[1]
    s = settings()
    if k == "lora":
        if not s["lora_video"]:
            raise MyVoiceError("Giọng LoRA của tôi CHƯA được duyệt cho lồng tiếng/video (công tắc đang tắt)")
        st = lora_status(pid)
    elif k == "myclone":
        if not s["myclone_video"]:
            raise MyVoiceError("Giọng clone tức thì của tôi CHƯA được duyệt cho lồng tiếng/video (công tắc đang tắt)")
        st = myclone_status(pid)
    else:
        raise ValueError(f"'{voice}' không phải giọng của tôi")
    if not st["available"]:
        raise MyVoiceError(st["reason"])
    return st


def lexicon_applies(voice: str | None) -> bool:
    return is_mine(voice) or settings()["lexicon_all_voices"]


def engine_tag(base: str, voice: str | None) -> str:
    """Định danh bộ tạo giọng đưa vào khóa bộ đệm: giọng cũ không từ điển -> GIỮ NGUYÊN `base` (bản giọng cũ vẫn hợp lệ)."""
    k = kind(voice)
    tags = []
    if k == "lora":
        st = lora_status(voice.split(":", 1)[1])
        mc = settings()["lora_max_chars"]
        tags.append(f"lora:{(st.get('adapter_sha256') or 'missing')[:12]}:trim1" + (f":mc{mc}" if mc != 256 else ""))
    elif k == "myclone":
        tags.append(f"myclone:{voice.split(':', 1)[1]}")
    if lexicon_applies(voice):
        tags.append(f"lex:{(lexicon_info()['sha256'] or 'none')[:12]}")
    return "+".join([base] + tags)


def subject_for(voice: str | None) -> str | None:
    """Tên chủ giọng (để kiểm đồng ý 'Giọng nói' của remake)."""
    if not is_mine(voice):
        return None
    pid = voice.split(":", 1)[1]
    p = next((x for x in _profiles() if x["id"] == pid), None)
    return p["owner"] if p else None


def status() -> dict:
    s = settings()
    return {"settings": {k: s[k] for k in FLAGS}, "lora_speed": s["lora_speed"], "lora_max_chars": s["lora_max_chars"],
            "test_override": s["test_override"],
            "approved": s["approved"],
            "lora": lora_status(), "myclone": myclone_status(), "options": options(), "labels": FLAG_LABELS,
            "history": s["history"][-10:]}
