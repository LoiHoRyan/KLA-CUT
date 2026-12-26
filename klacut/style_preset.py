"""STYLE PRESET (Mốc 4): phong cách dựng có phiên bản, áp dụng được thật cho AI AUTOEDIT SMART KLACUT.

Thư viện dùng CHUNG thư mục với bảng prompt cũ: ~/.klacut/styles (style.py). Không có thư viện thứ hai.
  - File preset mới: <id>.json với "schema": 2 (+ ảnh <id>.jpg nếu có).
  - File bảng prompt cũ (schema 1, có "tong_quan") vẫn đọc được: tự chuyển sang dạng mới KHI ĐỌC (không ghi đè file cũ).
  - Nguồn cũ khác (chỉ đọc): ~/.klacut/references/<mã>/board.json | meta.json, khóa "style" trong project.json.
Ghi an toàn: file tạm -> fsync -> giữ bản trước (.bak) -> thay nguyên tử; file hỏng thì mở bản .bak.
Xóa = chuyển vào styles/_thung_rac/ (khôi phục được), chỉ khi có xác nhận.

Bảy nhóm (GROUPS) — mỗi nhóm có số đo / nhận định (kèm "confidence", "evidence") và phần "exec": thông số KLACUT
thực thi được (planner / qe_apply_edl). Kết hợp nhiều preset: chọn nguồn cho từng nhóm, phát hiện xung đột, gộp exec.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path

from . import style as ST
from .util import home_dir

SCHEMA = 2
GROUPS = ("pacing", "transitions", "typography", "color", "music", "layout", "structure")
GROUP_LABEL = {"pacing": "Nhịp dựng", "transitions": "Chuyển cảnh", "typography": "Phụ đề & chữ", "color": "Màu sắc",
               "music": "Nhạc & nhịp", "layout": "Bố cục", "structure": "Cấu trúc nội dung"}
VIDEO_TYPES = ["quảng cáo", "review sản phẩm", "vlog", "bán hàng / livestream", "giải thích / hướng dẫn",
               "bất động sản", "thể thao", "kể chuyện", "khác"]
# Giới hạn thông số thực thi (để preset sửa tay / nhập từ ngoài không làm hỏng bản dựng)
EXEC_LIMITS = {"target_shot": (0.4, 30.0), "shot_min": (0.3, 30.0), "shot_max": (0.5, 60.0),
               "transition_duration": (0.1, 2.0), "transition_every": (1, 10),
               "brightness": (-0.3, 0.3), "contrast": (0.6, 1.6), "saturation": (0.0, 2.0),
               "music_volume": (0.0, 1.0), "max_words": (1, 12)}


class PresetError(RuntimeError):
    pass


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def styles_dir() -> Path:
    return ST.styles_dir()


def empty_group(g: str) -> dict:
    return {"confidence": 0.0, "evidence": [], "exec": {}}


def new_preset(name: str = "Phong cách mới", video_type: str = "khác") -> dict:
    return {"schema": SCHEMA, "id": uuid.uuid4().hex[:12], "name": name, "description": "", "video_type": video_type,
            "group": "", "tags": [], "created": _now(), "updated": _now(), "sources": [], "engine": "manual",
            **{g: empty_group(g) for g in GROUPS}, "unsupported": [], "board": None, "thumbnail": None}


# ============================================================================ chuẩn hóa thông số thực thi
def _clamp(k, v):
    lo, hi = EXEC_LIMITS[k]
    v = float(v)
    v = min(max(v, lo), hi)
    return int(round(v)) if isinstance(lo, int) and isinstance(hi, int) else round(v, 3)


def clean_exec(group: str, ex: dict | None) -> dict:
    """Chỉ giữ thông số KLACUT thực thi được, ép giới hạn; thông số lạ bị bỏ (ghi vào unsupported khi migrate)."""
    from .subtitles import CAPTION_PRESETS
    from .transitions import ALL as TRANS
    from .quickedit import modes
    ex = dict(ex or {})
    out = {}
    if group == "pacing":
        for k in ("target_shot", "shot_min", "shot_max"):
            if ex.get(k) is not None:
                out[k] = _clamp(k, ex[k])
        if ex.get("variation") in ("deu", "xen_ke", "tang_dan", "giam_dan"):
            out["variation"] = ex["variation"]
        if isinstance(ex.get("pattern"), list) and ex["pattern"]:
            out["pattern"] = [round(min(max(float(x), 0.3), 3.0), 3) for x in ex["pattern"][:24]]
    elif group == "transitions":
        k = ex.get("kind")
        if k == "none" or k in TRANS:
            out["kind"] = k
        if ex.get("duration") is not None:
            out["duration"] = _clamp("transition_duration", ex["duration"])
        if ex.get("every") is not None:
            out["every"] = _clamp("transition_every", ex["every"])
    elif group == "typography":
        if ex.get("captions") in ("on", "off"):
            out["captions"] = ex["captions"]
        if ex.get("preset") in CAPTION_PRESETS:
            out["preset"] = ex["preset"]
        st = {}
        s = ex.get("style") or {}
        if s.get("position") in ("top", "center", "bottom"):
            st["position"] = s["position"]
        if s.get("margin_v") is not None:
            st["margin_v"] = int(min(max(float(s["margin_v"]), 20), 900))
        if s.get("size") is not None:
            st["size"] = int(min(max(float(s["size"]), 24), 160))
        for c in ("color", "highlight", "outline_color", "box_color"):
            if isinstance(s.get(c), str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", s[c]):
                st[c] = s[c].upper()
        if s.get("outline") is not None:
            st["outline"] = round(min(max(float(s["outline"]), 0), 12), 1)
        if s.get("box") is not None:
            st["box"] = bool(s["box"])
        if s.get("uppercase") is not None:
            st["uppercase"] = bool(s["uppercase"])
        if s.get("max_words") is not None:
            st["max_words"] = _clamp("max_words", s["max_words"])
        if st:
            out["style"] = st
    elif group == "color":
        if ex.get("mode") in ("none", "auto", "values", "match"):
            out["mode"] = ex["mode"]
        tg = ex.get("target") or {}
        if all(tg.get(k) is not None for k in ("luma", "spread", "sat")):
            out["target"] = {"luma": round(min(max(float(tg["luma"]), 0.1), 0.9), 3),
                             "spread": round(min(max(float(tg["spread"]), 0.03), 0.4), 3),
                             "sat": round(min(max(float(tg["sat"]), 0.0), 0.9), 3)}
        elif out.get("mode") == "match":
            out["mode"] = "auto"
        vals = {k: _clamp(k, v) for k, v in (ex.get("values") or {}).items() if k in ("brightness", "contrast",
                                                                                     "saturation") and v is not None}
        if vals:
            out["values"] = vals
        if ex.get("preset") in modes.COLORS_BASIC and ex.get("preset") not in ("none", "auto"):
            out["preset"] = ex["preset"]
    elif group == "music":
        if ex.get("music_volume") is not None:
            out["music_volume"] = _clamp("music_volume", ex["music_volume"])
        if ex.get("beat_sync") is not None:
            out["beat_sync"] = bool(ex["beat_sync"])
        if ex.get("source_audio") in modes.SOURCE_AUDIO:
            out["source_audio"] = ex["source_audio"]
    elif group == "layout":
        if ex.get("motion") in modes.MOTIONS:
            out["motion"] = ex["motion"]
        if ex.get("aspect") in modes.ASPECTS:
            out["aspect"] = ex["aspect"]
        if ex.get("fit") in modes.FITS:
            out["fit"] = ex["fit"]
    elif group == "structure":
        if ex.get("hook_first") is not None:
            out["hook_first"] = bool(ex["hook_first"])
        if ex.get("hook_s") is not None:
            out["hook_s"] = round(min(max(float(ex["hook_s"]), 0.5), 10.0), 2)
        if ex.get("cta_end") is not None:
            out["cta_end"] = bool(ex["cta_end"])
    return out


def normalize(p: dict) -> dict:
    """Preset v2 đầy đủ khóa, exec sạch. Không đổi đối số."""
    q = copy.deepcopy(p or {})
    base = new_preset()
    out = {**base, **{k: v for k, v in q.items() if k not in GROUPS}}
    out["schema"] = SCHEMA
    out["id"] = str(q.get("id") or base["id"])
    out["name"] = str(q.get("name") or "Phong cách không tên")[:120]
    for g in GROUPS:
        gd = q.get(g) or {}
        out[g] = {**{k: v for k, v in gd.items() if k != "exec"}, "exec": clean_exec(g, gd.get("exec")),
                  "confidence": round(min(max(float(gd.get("confidence") or 0), 0.0), 1.0), 2),
                  "evidence": [str(x)[:300] for x in (gd.get("evidence") or [])][:12]}
    out["tags"] = [str(t)[:40] for t in (q.get("tags") or [])][:20]
    out["unsupported"] = [str(x)[:300] for x in (q.get("unsupported") or [])][:40]
    return out


# ============================================================================ migration từ bảng prompt cũ (schema 1)
def from_board(board: dict, source: dict | None = None) -> dict:
    """Bảng prompt cũ -> preset v2. Chỉ ánh xạ những gì KLACUT thực thi được; phần chỉ là mô tả giữ trong 'board'."""
    b = ST.normalize(board)
    p = new_preset(b["tong_quan"]["ten"] or "Bảng prompt cũ",
                   {"vlog": "vlog", "review sản phẩm": "review sản phẩm", "bán hàng / khuyến mãi": "bán hàng / livestream",
                    "agency / giải thích": "giải thích / hướng dẫn", "tự sự / kể chuyện": "kể chuyện",
                    "hướng dẫn": "giải thích / hướng dẫn"}.get(b["tong_quan"]["the_loai"], "khác"))
    p["engine"] = "migrated"
    p["description"] = b["tong_quan"]["y_tuong"][:600]
    p["sources"] = [dict(source or {"kind": "board"})]
    p["board"] = b
    shot = float(b["cat_ghep"]["shot_tb"] or 0)
    if 0.3 < shot < 30:
        p["pacing"].update(shot_avg=shot, confidence=0.5, evidence=[f"bảng prompt: độ dài cảnh TB {shot}s"],
                           exec={"target_shot": shot})
    tr = b["hieu_ung"]["chuyen_canh"]
    every = {"mọi chỗ nối": 1, "mỗi 2 chỗ nối": 2, "chỉ khi đổi ý": 4, "không": 1}[b["hieu_ung"]["tan_suat"]]
    tmap = {"blur": "blur", "whip": "whip", "zoom": "zoom", "flash": "flash", "dip": "dip", "none": "none"}
    kind = tmap.get(tr, "none") if b["hieu_ung"]["tan_suat"] != "không" else "none"
    p["transitions"].update(dominant=kind, confidence=0.4, evidence=[f"bảng prompt: {tr} / {b['hieu_ung']['tan_suat']}"],
                            exec={"kind": kind, "every": every})
    pd = b["phu_de"]
    pos = pd["vi_tri"]
    p["typography"].update(confidence=0.4, evidence=[f"bảng prompt: phụ đề {pd['preset']} ở {pos}"],
                           exec={"captions": "on" if pd["bat"] else "off", "preset": pd["preset"],
                                 "style": {"position": pos, "color": b["chu"]["mau_chu"], "highlight": b["chu"]["mau_nhan"]}},
                           font_hint=b["chu"]["font"])
    am = b["am_thanh"]
    p["music"].update(bpm=am["bpm"] or None, mood=am["nhac_mood"], confidence=0.4,
                      evidence=[f"bảng prompt: nhạc {am['nhac_mood']} {am['nhac_am_luong']}"],
                      exec={"music_volume": am["nhac_am_luong"], "beat_sync": bool(b["cat_ghep"]["theo_beat"])})
    mv = {"none": "none", "in": "images", "out": "images", "punch": "all"}[b["cat_ghep"]["chuyen_dong"]]
    p["layout"].update(confidence=0.3, evidence=[f"bảng prompt: chuyển động {b['cat_ghep']['chuyen_dong']}"],
                       exec={"motion": mv})
    rows = b["cau_truc"]
    if rows:
        end = max(r["den"] for r in rows) or 1.0
        p["structure"].update(sections=[{"role": r["vai_tro"], "start": round(r["tu"] / end, 3),
                                         "end": round(r["den"] / end, 3), "note": r["hinh"][:120]} for r in rows],
                              confidence=0.4, evidence=["bảng prompt: cấu trúc cảnh"],
                              exec={"hook_first": any("hook" in _fold(r["vai_tro"]) for r in rows),
                                    "cta_end": any("cta" in _fold(r["vai_tro"]) for r in rows)})
    p["unsupported"] = ["Chữ / motion graphics theo từng cảnh (mg_add) chưa tự áp ở AUTOEDIT — giữ trong bảng prompt",
                        "SFX theo mật độ — chưa tự áp ở AUTOEDIT"]
    return normalize(p)


def load_any(data: dict, source: dict | None = None) -> dict:
    if not isinstance(data, dict):
        raise PresetError("Dữ liệu preset không phải đối tượng JSON")
    sch = int(data.get("schema") or (1 if "tong_quan" in data else 0))
    if sch > SCHEMA:
        raise PresetError(f"Preset được tạo bởi KLACUT mới hơn (schema {sch}) — cập nhật KLACUT")
    if sch == 1 or "tong_quan" in data:
        return from_board(data, source)
    if sch == 2:
        return normalize(data)
    raise PresetError("Không nhận ra định dạng preset")


# ============================================================================ lưu / mở an toàn
def _path(pid: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid or ""):
        raise PresetError(f"Mã preset không hợp lệ: {pid}")
    return styles_dir() / f"{pid}.json"


def _write_atomic(p: Path, data: str) -> None:
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if p.exists():
        try:
            json.loads(p.read_text(encoding="utf-8"))
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        except ValueError:
            shutil.copy2(p, p.with_name(f"{p.name}.hong_{int(time.time())}"))
    os.replace(tmp, p)


def save(preset: dict) -> dict:
    p = normalize(preset)
    p["updated"] = _now()
    path = _path(p["id"])
    if path.exists():                               # không ghi đè preset của người khác / bảng prompt cũ cùng tên
        old = json.loads(path.read_text(encoding="utf-8"))
        if int(old.get("schema") or 1) != SCHEMA:
            raise PresetError(f"{path.name} là bảng prompt cũ — preset mới phải có mã khác")
    _write_atomic(path, json.dumps(p, ensure_ascii=False, indent=2))
    return p


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        bak = path.with_name(path.name + ".bak")
        if bak.exists():
            d = json.loads(bak.read_text(encoding="utf-8"))
            d["_recovered"] = f"{path.name} hỏng ({e}); đã mở bản sao lưu"
            return d
        raise PresetError(f"{path.name} hỏng và chưa có bản sao lưu: {e}") from e


def get(pid_or_file: str) -> dict:
    f = Path(pid_or_file)
    if not f.is_file():
        f = styles_dir() / f"{pid_or_file}.json"
    if not f.is_file():
        raise PresetError(f"Không có preset '{pid_or_file}'")
    d = _read(f)
    p = load_any(d, {"kind": "board_file", "path": str(f)})
    if int(d.get("schema") or 1) == 1:              # bảng prompt cũ: mã theo tên file, chỉ đọc
        p["id"] = f.stem
        p["legacy_file"] = str(f)
        p["read_only"] = True
    if d.get("_recovered"):
        p["_recovered"] = d["_recovered"]
    return p


def list_presets(query: str = "", group: str | None = None, video_type: str | None = None) -> list:
    out = []
    q = _fold(query)
    for f in sorted(styles_dir().glob("*.json")):
        try:
            p = get(str(f))
        except (PresetError, ValueError, OSError) as e:
            out.append({"id": f.stem, "name": f.name, "error": str(e)[:200], "file": str(f)})
            continue
        row = {"id": p["id"], "name": p["name"], "video_type": p["video_type"], "group": p.get("group") or "",
               "tags": p.get("tags") or [], "engine": p.get("engine"), "updated": p.get("updated"),
               "read_only": bool(p.get("read_only")), "file": str(f), "thumbnail": p.get("thumbnail"),
               "confidence": {g: p[g]["confidence"] for g in GROUPS}}
        text = _fold(" ".join([p["name"], p.get("description") or "", p["video_type"], row["group"], *row["tags"]]))
        if q and not all(w in text for w in q.split()):
            continue
        if group and row["group"] != group:
            continue
        if video_type and row["video_type"] != video_type:
            continue
        out.append(row)
    return out


def duplicate(pid: str, name: str | None = None) -> dict:
    p = get(pid)
    q = copy.deepcopy(p)
    for k in ("legacy_file", "read_only", "_recovered"):
        q.pop(k, None)
    q["id"] = uuid.uuid4().hex[:12]
    q["name"] = name or f"{p['name']} (bản sao)"
    q["created"] = _now()
    q["sources"] = list(p.get("sources") or []) + [{"kind": "duplicate_of", "id": p["id"]}]
    if p.get("thumbnail") and Path(p["thumbnail"]).is_file():
        dst = styles_dir() / f"{q['id']}.jpg"
        shutil.copy2(p["thumbnail"], dst)
        q["thumbnail"] = str(dst)
    return save(q)


def rename(pid: str, name: str) -> dict:
    if not name.strip():
        raise PresetError("Tên không được rỗng")
    p = get(pid)
    if p.get("read_only"):
        raise PresetError("Bảng prompt cũ chỉ đọc — nhân bản thành preset mới rồi đổi tên")
    p["name"] = name.strip()
    return save(p)


def update(pid: str, patch: dict) -> dict:
    """Sửa thông số: patch = {"name":…, "pacing": {"exec": {"target_shot": 1.8}}, …} (gộp sâu 1 cấp trong nhóm)."""
    p = get(pid)
    if p.get("read_only"):
        raise PresetError("Bảng prompt cũ chỉ đọc — nhân bản thành preset mới rồi sửa")
    for k, v in (patch or {}).items():
        if k in GROUPS and isinstance(v, dict):
            g = p[k]
            for kk, vv in v.items():
                if kk == "exec" and isinstance(vv, dict):
                    ex = dict(g.get("exec") or {})
                    for ek, evv in vv.items():
                        if isinstance(evv, dict) and isinstance(ex.get(ek), dict):
                            ex[ek] = {**ex[ek], **evv}
                        elif evv is None:
                            ex.pop(ek, None)
                        else:
                            ex[ek] = evv
                    g["exec"] = ex
                else:
                    g[kk] = vv
            g.setdefault("evidence", []).append(f"sửa tay {_now()}")
        elif k in ("name", "description", "video_type", "group", "tags"):
            p[k] = v
    return save(p)


def delete(pid: str, confirm: bool = False) -> dict:
    """Không xóa hẳn: chuyển vào styles/_thung_rac (khôi phục được). Cần confirm=True."""
    if not confirm:
        raise PresetError("Xóa preset cần xác nhận (confirm=true)")
    f = _path(pid)
    if not f.is_file():
        raise PresetError(f"Không có preset '{pid}'")
    d = json.loads(f.read_text(encoding="utf-8"))
    if int(d.get("schema") or 1) != SCHEMA:
        raise PresetError("Bảng prompt cũ không xóa từ đây (giữ nguyên dữ liệu cũ)")
    trash = styles_dir() / "_thung_rac"
    trash.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    moved = []
    for x in (f, f.with_name(f.name + ".bak"), f.with_suffix(".jpg")):
        if x.exists():
            dst = trash / f"{stamp}_{x.name}"
            shutil.move(str(x), dst)
            moved.append(str(dst))
    return {"deleted": pid, "trash": moved}


def export_preset(pid: str, dest: str) -> str:
    p = get(pid)
    d = Path(dest)
    if d.is_dir():
        d = d / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', _fold(p['name']))[:50] or p['id']}.zstyle.json"
    if d.exists():
        raise PresetError(f"Đã có file {d} — chọn tên khác (không ghi đè)")
    q = {k: v for k, v in p.items() if k not in ("legacy_file", "read_only", "_recovered", "thumbnail")}
    d.write_text(json.dumps(q, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(d)


def import_preset(src: str, new_id: bool = True) -> dict:
    d = json.loads(Path(src).read_text(encoding="utf-8"))
    p = load_any(d, {"kind": "import", "path": str(src)})
    if new_id or (styles_dir() / f"{p['id']}.json").exists():
        p["id"] = uuid.uuid4().hex[:12]
    p["sources"] = list(p.get("sources") or []) + [{"kind": "import", "path": str(src)}]
    return save(p)


# ============================================================================ dữ liệu cũ (chỉ đọc)
def legacy_sources(project_dirs: list | None = None) -> list:
    """Bảng prompt / kết quả AI cũ trong references và dự án — chỉ liệt kê, không đổi gì."""
    out = []
    refs = home_dir() / "references"
    for d in sorted(refs.glob("*")) if refs.is_dir() else []:
        meta = {}
        if (d / "meta.json").is_file():
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except ValueError:
                meta = {}
        for name in ("board.json", "ai_raw.json"):
            f = d / name
            if f.is_file():
                out.append({"kind": "reference", "id": d.name, "file": str(f), "title": meta.get("title") or d.name,
                            "facts": bool(meta.get("facts"))})
                break
        else:
            if meta.get("facts"):
                out.append({"kind": "reference_facts", "id": d.name, "file": str(d / "meta.json"),
                            "title": meta.get("title") or d.name, "facts": True})
    for pd in project_dirs or []:
        f = Path(pd) / "project.json"
        if f.is_file():
            try:
                pj = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if pj.get("style"):
                out.append({"kind": "project_board", "id": Path(pd).name, "file": str(f), "title": pj.get("name")})
    return out


def import_legacy(item: dict) -> dict:
    """Tạo preset MỚI từ một nguồn cũ (nguồn giữ nguyên)."""
    f = Path(item["file"])
    d = json.loads(f.read_text(encoding="utf-8"))
    src = {"kind": item["kind"], "path": str(f), "id": item.get("id")}
    if item["kind"] == "project_board":
        p = from_board(d.get("style") or {}, src)
    elif item["kind"] == "reference_facts":
        from . import reference as R
        p = from_board(R.board_from_facts(d.get("facts") or {}), src)
        p["name"] = d.get("title") or p["name"]
    else:
        try:
            raw = d if "tong_quan" in d else json.loads(json.dumps(d))
            p = from_board(raw, src)
        except Exception as e:                         # file AI cũ lạ: báo rõ, không đoán
            raise PresetError(f"Không đọc được bảng cũ {f}: {e}") from e
    meta = f.parent / "meta.json"
    if item["kind"].startswith("reference") and meta.is_file():
        facts = (json.loads(meta.read_text(encoding="utf-8")) or {}).get("facts") or {}
        if facts.get("shot_avg"):
            p["pacing"].setdefault("measured", {}).update({k: facts.get(k) for k in ("shot_avg", "shots", "cuts_per_min")})
        if facts.get("sheet") and Path(facts["sheet"]).is_file():
            p["_sheet"] = facts["sheet"]
    p["id"] = uuid.uuid4().hex[:12]
    sheet = p.pop("_sheet", None)
    if sheet:
        dst = styles_dir() / f"{p['id']}.jpg"
        shutil.copy2(sheet, dst)
        p["thumbnail"] = str(dst)
    return save(p)


# ============================================================================ kết hợp nhiều preset
def combine(selection: dict, priority: dict | None = None, name: str | None = None) -> dict:
    """selection = {nhóm: id preset | None}. Trả {"preset": preset gộp (chưa lưu), "conflicts": [...]}.
    priority = {mã xung đột: lựa chọn} để chọn cách xử lý; mặc định giữ nhóm có độ tin cậy cao hơn."""
    priority = priority or {}
    used = {g: get(pid) for g, pid in (selection or {}).items() if pid and g in GROUPS}
    if not used:
        raise PresetError("Chưa chọn preset cho nhóm nào")
    out = new_preset(name or " + ".join(dict.fromkeys(p["name"] for p in used.values())))
    out["engine"] = "combined"
    out["sources"] = [{"kind": "combine", "group": g, "id": p["id"], "name": p["name"]} for g, p in used.items()]
    for g, p in used.items():
        out[g] = copy.deepcopy(p[g])
        out[g]["from"] = {"id": p["id"], "name": p["name"]}
    out["unsupported"] = sorted({u for p in used.values() for u in p.get("unsupported") or []})
    conflicts = []
    pace = out["pacing"]["exec"].get("target_shot")
    tr = out["transitions"]["exec"]
    if pace and tr.get("kind") not in (None, "none") and tr.get("duration"):
        if tr["duration"] > pace * 0.4:
            c = {"id": "tran_vs_pace", "groups": ["pacing", "transitions"],
                 "text": f"Chuyển cảnh dài {tr['duration']}s so với cảnh {pace}s (quá 40% thời lượng cảnh)",
                 "options": {"shorten": f"rút chuyển cảnh còn {round(pace * 0.3, 2)}s",
                             "longer_shots": f"kéo cảnh lên {round(tr['duration'] / 0.3, 2)}s",
                             "cut": "bỏ chuyển cảnh (cắt thẳng)"}}
            ch = priority.get(c["id"], "shorten")
            if ch == "shorten":
                tr["duration"] = round(max(0.1, pace * 0.3), 2)
            elif ch == "longer_shots":
                out["pacing"]["exec"]["target_shot"] = round(tr["duration"] / 0.3, 2)
            else:
                tr["kind"] = "none"
            c["chosen"] = ch
            conflicts.append(c)
    lay = out["layout"]["exec"].get("aspect")
    typ = (out["typography"]["exec"].get("style") or {})
    if lay == "16:9" and typ.get("position") == "center" and out["typography"]["exec"].get("captions") == "on":
        c = {"id": "caption_center_169", "groups": ["layout", "typography"],
             "text": "Phụ đề giữa khung trên video ngang dễ che chủ thể",
             "options": {"bottom": "đưa phụ đề xuống dưới", "keep": "giữ giữa khung"}}
        ch = priority.get(c["id"], "bottom")
        if ch == "bottom":
            typ["position"] = "bottom"
        c["chosen"] = ch
        conflicts.append(c)
    mu = out["music"]["exec"]
    if mu.get("beat_sync") and pace and out["music"].get("bpm"):
        beat = 60.0 / float(out["music"]["bpm"])
        if pace < beat * 0.9:
            c = {"id": "beat_vs_pace", "groups": ["pacing", "music"],
                 "text": f"Cảnh {pace}s ngắn hơn 1 phách nhạc ({beat:.2f}s) — không cắt theo beat được",
                 "options": {"no_beat": "tắt cắt theo beat", "beat_len": f"kéo cảnh lên 1 phách ({beat:.2f}s)"}}
            ch = priority.get(c["id"], "no_beat")
            if ch == "no_beat":
                mu["beat_sync"] = False
            else:
                out["pacing"]["exec"]["target_shot"] = round(beat, 2)
            c["chosen"] = ch
            conflicts.append(c)
    col = out["color"]["exec"]
    if col.get("preset") and col.get("values"):
        c = {"id": "color_double", "groups": ["color"], "text": "Vừa bộ lọc màu vừa chỉnh tay — dễ quá màu",
             "options": {"values": "chỉ dùng thông số chỉnh tay", "preset": "chỉ dùng bộ lọc"}}
        ch = priority.get(c["id"], "values")
        col.pop("preset" if ch == "values" else "values", None)
        c["chosen"] = ch
        conflicts.append(c)
    return {"preset": normalize(out), "conflicts": conflicts}


# ============================================================================ preset -> cấu hình Quick Edit
def to_qe(preset: dict) -> dict:
    """Thông số thực thi cho Quick Edit: {"config": {...}, "plan": {...}} (chỉ nhóm có exec)."""
    p = normalize(preset)
    cfg, plan = {}, {}
    pe = p["pacing"]["exec"]
    if pe:
        plan["pacing"] = pe
    te = p["transitions"]["exec"]
    if "kind" in te:
        cfg["transition"] = te["kind"]
        if te.get("duration"):
            cfg["transition_duration"] = te["duration"]
        if te.get("every"):
            cfg["transition_every"] = te["every"]
    ty = p["typography"]["exec"]
    if ty.get("captions") == "off":
        cfg["captions"] = "none"
    elif ty.get("captions") == "on":
        cfg["captions"] = "auto_on"
    if ty.get("preset"):
        cfg["caption_preset"] = ty["preset"]
    if ty.get("style"):
        cfg["caption_style"] = ty["style"]
    co = p["color"]["exec"]
    if co.get("mode") == "match" and co.get("target"):
        cfg["color"] = "match"
        cfg["color_target"] = co["target"]
    elif co.get("values"):
        cfg["color"] = "values"
        cfg["color_values"] = co["values"]
    elif co.get("preset"):
        cfg["color"] = co["preset"]
    elif co.get("mode") in ("auto", "none"):
        cfg["color"] = co["mode"]
    mu = p["music"]["exec"]
    if "music_volume" in mu:
        cfg["music_volume"] = mu["music_volume"]
    if mu.get("source_audio"):
        cfg["source_audio"] = mu["source_audio"]
    if mu.get("beat_sync"):
        plan["beat_sync"] = True
    la = p["layout"]["exec"]
    for k in ("motion", "fit"):
        if la.get(k):
            cfg[k] = la[k]
    if la.get("aspect"):
        plan["aspect_hint"] = la["aspect"]
    se = p["structure"]["exec"]
    if se:
        plan["structure"] = se
    return {"config": cfg, "plan": plan}
