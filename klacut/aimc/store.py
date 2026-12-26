"""Lưu cấu hình + lịch sử render AI MC theo dự án (<dự án>/aimc/aimc.json) và thư viện nhân vật dùng chung
(~/.klacut/aimc/characters/<id>/). Ghi nguyên tử; KHÔNG BAO GIỜ xóa video đã render."""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path

from ..util import home_dir

ASPECTS = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1)}
RESOLUTIONS = {"720p": 720, "1080p": 1080}
EMOTIONS = {"natural": ("Tự nhiên", 4), "happy": ("Vui vẻ", 3)}          # chỉ số cảm xúc của Ditto (Neutral=4, Happy=3)
# Đo trên RTX 4060: 20 bước chỉ nhanh hơn ~7 % (phần chậm là dựng khung hình, không phải bước khuếch tán).
QUALITY = {"standard": ("Chuẩn (50 bước)", 50), "fast": ("Nhanh hơn ~7% (20 bước)", 20)}
BG_MODES = ("keep", "preset", "custom")
PRESETS = {"newsroom": "Phòng tin tức (xanh dương)", "studio": "Studio tối", "office": "Văn phòng sáng",
           "showroom": "Showroom ấm"}

DEFAULTS = {
    "aspect": "9:16", "resolution": "1080p", "emotion": "natural", "quality": "standard",
    "bg_mode": "keep", "bg_preset": "newsroom", "char_scale": 1.0, "char_x": 0.5, "char_y": 1.0,
}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:                  # Windows: file đang được đọc
            time.sleep(0.1)
    os.replace(tmp, path)


def _read(path: Path, default):
    for i in range(40):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.1)
    return json.loads(path.read_text(encoding="utf-8"))


def canvas_size(aspect: str, resolution: str) -> tuple[int, int]:
    a, b = ASPECTS[aspect]
    short = RESOLUTIONS[resolution]
    if a == b:
        return short, short
    if a < b:
        return short, int(round(short * b / a / 2)) * 2
    return int(round(short * a / b / 2)) * 2, short


# ------------------------------------------------------------------ theo dự án
class AimcStore:
    def __init__(self, project_dir: str | Path):
        self.root = Path(project_dir) / "aimc"
        self.path = self.root / "aimc.json"

    def load(self) -> dict:
        d = _read(self.path, None) or {"version": 1, "created": now(), "settings": {}, "audio": None,
                                        "character": None, "background": None, "renders": []}
        d["settings"] = {**DEFAULTS, **(d.get("settings") or {})}
        d.setdefault("renders", [])
        return d

    def save(self, d: dict) -> None:
        d["updated"] = now()
        _atomic_write(self.path, d)

    def update(self, fn) -> dict:
        d = self.load()
        fn(d)
        self.save(d)
        return d

    def import_input(self, src: str | Path, sub: str) -> Path:
        """Chép file đầu vào vào <dự án>/aimc/inputs/<sub>/ (dự án tự chứa đủ file). Không ghi đè file đã có."""
        src = Path(src)
        d = self.root / "inputs" / sub
        d.mkdir(parents=True, exist_ok=True)
        dst = d / src.name
        if dst.exists():
            if dst.stat().st_size == src.stat().st_size:
                return dst
            dst = d / f"{src.stem}_{uuid.uuid4().hex[:6]}{src.suffix}"
        shutil.copy2(src, dst)
        return dst

    def set_audio(self, path: str, info: dict, consent: bool) -> dict:
        p = self.import_input(path, "audio")
        rec = {"source": str(path), "path": str(p), "name": Path(path).name, "duration": info.get("duration"),
               "sample_rate": info.get("sample_rate"), "consent": bool(consent), "consent_time": now() if consent else None}
        self.update(lambda d: d.__setitem__("audio", rec))
        return rec

    def set_audio_consent(self, ok: bool) -> None:
        def fn(d):
            if d.get("audio"):
                d["audio"]["consent"], d["audio"]["consent_time"] = bool(ok), (now() if ok else None)
        self.update(fn)

    def set_character(self, char: dict | None) -> None:
        self.update(lambda d: d.__setitem__("character", char))

    def set_background(self, path: str | None, kind: str | None) -> None:
        rec = None
        if path:
            p = self.import_input(path, "background")
            rec = {"source": str(path), "path": str(p), "name": Path(path).name, "kind": kind}
        self.update(lambda d: d.__setitem__("background", rec))

    def set_settings(self, **kw) -> dict:
        def fn(d):
            for k, v in kw.items():
                if k in DEFAULTS:
                    d["settings"][k] = v
        return self.update(fn)["settings"]

    def renders_dir(self) -> Path:
        return self.root / "renders"

    def new_render_id(self) -> str:
        return time.strftime("r%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]

    def add_render(self, rec: dict) -> None:
        self.update(lambda d: d["renders"].append(rec))

    def patch_render(self, rid: str, **kw) -> None:
        def fn(d):
            for r in d["renders"]:
                if r["id"] == rid:
                    r.update(kw)
        self.update(fn)

    def renders(self) -> list[dict]:
        out = []
        for r in reversed(self.load()["renders"]):
            r = dict(r)
            r["exists"] = bool(r.get("out")) and Path(r["out"]).exists()
            out.append(r)
        return out


# ------------------------------------------------------------------ thư viện nhân vật (dùng chung mọi dự án)
def characters_dir() -> Path:
    return home_dir() / "aimc" / "characters"


def list_characters() -> list[dict]:
    out = []
    d = characters_dir()
    if not d.exists():
        return out
    for sub in sorted(d.iterdir()):
        meta = _read(sub / "meta.json", None) if sub.is_dir() else None
        if meta and Path(meta.get("image", "")).exists():
            out.append(meta)
    return sorted(out, key=lambda m: m.get("created", ""), reverse=True)


def add_character(image: str | Path, name: str, owner: str, attested: bool) -> dict:
    if not attested:
        raise RuntimeError("Cần xác nhận bạn có quyền dùng hình ảnh nhân vật này")
    if not name.strip() or not owner.strip():
        raise RuntimeError("Cần tên nhân vật và tên người trong ảnh / người cho phép")
    src = Path(image)
    if not src.exists():
        raise FileNotFoundError(str(src))
    cid = "ch_" + time.strftime("%Y%m%d%H%M%S_") + uuid.uuid4().hex[:4]
    d = characters_dir() / cid
    d.mkdir(parents=True, exist_ok=True)
    dst = d / ("image" + src.suffix.lower())
    shutil.copy2(src, dst)
    meta = {"id": cid, "name": name.strip(), "image": str(dst), "source": str(src), "created": now(),
            "consent": {"owner": owner.strip(), "attested": True, "time": now(),
                        "text": "Tôi có quyền sử dụng hình ảnh nhân vật này (là tôi, hoặc người trong ảnh đã đồng ý) "
                                "để tạo video AI nói theo âm thanh."}}
    _atomic_write(d / "meta.json", meta)
    return meta


def get_character(cid: str) -> dict | None:
    return next((c for c in list_characters() if c["id"] == cid), None)
