"""Thư viện SFX / nhạc của riêng bạn (thư mục lớn, vd. bộ 20GB SFX): lập chỉ mục để tìm & chèn, không chép file.

Cấu hình: "audio_libraries": [đường dẫn thư mục, ...] trong ~/.klacut/config.json (lệnh audiolib_add tự ghi).
Chỉ mục lưu ở ~/.klacut/audiolib_index.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import unicodedata
import wave
from pathlib import Path

from .util import home_dir, load_config, save_config

AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".aif", ".aiff"}

# Tên thư mục -> loại (music/sfx) và tâm trạng. So khớp không dấu, theo chữ con.
MUSIC_HINTS = ["bgm", "nhac", "music", "hoa tau", "hoi hop", "lang man", "loops", "ma mi", "conan", "dan toc", "omfg",
               "pop", "remix", "soi noi", "thieu nhi", "truyen cam hung", "tuoi sang", "tuoi sang", "tuc gian", "u am",
               "vinh quang", "kevin macleod", "timelapse", "future world"]
SFX_HINTS = ["sfx", "sound effect", "whoosh", "impact", "rise", "subdrop", "sub drop", "hud", "camera", "ting", "ring",
             "sung", "phanh", "xe", "may bay", "tau", "san bay", "dong vat", "hat hoi", "khan gia", "troll", "truot",
             "phao", "bom", "gio", "mua", "sam", "robot", "moi truong", "hieu ung", "hai", "vui nhon", "war", "sony"]
MOODS = {"lãng mạn": ["lang man", "romantic", "love"], "hồi hộp": ["hoi hop", "suspense", "tension"],
         "sôi nổi": ["soi noi", "energetic", "upbeat", "edm"], "u ám": ["u am", "dark", "sad"],
         "vinh quang": ["vinh quang", "epic", "glory"], "tươi sáng": ["tuoi sang", "happy", "bright"],
         "tức giận": ["tuc gian", "angry"], "ma mị": ["ma mi", "horror", "mysterious"],
         "truyền cảm hứng": ["truyen cam hung", "inspir", "motivat"], "thiếu nhi": ["thieu nhi", "kids"],
         "dân tộc": ["dan toc", "traditional"], "hài hước": ["hai", "vui nhon", "funny", "comedy"],
         "tương lai": ["future", "tech"], "chill": ["chill", "lofi", "relax"]}
# Thư mục dễ dính bản quyền khi đăng/ quảng cáo (nhạc phim, bài hát, thư viện thương mại)
RISKY_HINTS = ["conan", "tom and jerry", "nhac tong hop", "remix", "pop", "sony pictures", "omfg", "kevin macleod"]
# Vai trò SFX tự động -> từ khóa tìm trong thư viện của bạn
ROLE_QUERIES = {
    "whoosh": ["whoosh", "swoosh", "swish", "woosh"], "whoosh_fast": ["whoosh", "swish", "swoosh"],
    "swoosh_up": ["rise", "riser", "swoosh up", "whoosh"], "swoosh_down": ["swoosh", "down", "whoosh"],
    "hit": ["cinematic hit", "soft impact", "punch", "impact", "boom", "sub drop", "subdrop"], "riser": ["riser", "rise", "build"],
    "pop": ["pop", "bubble", "ting"], "bubble": ["bubble", "pop"], "click": ["click", "hud", "ui", "tick"],
    "ding": ["ding", "ting", "bell", "chime"], "notify": ["notification", "ting", "ring"],
    "cash": ["kaching", "ka ching", "cash register", "coins drop", "coin"], "shutter": ["camera", "shutter", "chup"],
    "typing": ["typing", "keyboard", "type"],
}


# Nhóm ưu tiên cho từng vai trò (khớp không dấu theo tên thư mục)
ROLE_CATS = {
    "whoosh": ["whoosh"], "whoosh_fast": ["whoosh"], "swoosh_up": ["whoosh", "rise"], "swoosh_down": ["whoosh"],
    "hit": ["sub drop", "subdrop", "whoosh"], "riser": ["whoosh", "rise"],
    "pop": ["ting", "hieu ung", "hud"], "bubble": ["ting"], "click": ["hud", "ting", "interface"],
    "ding": ["ting", "ring", "hieu ung"], "notify": ["ring", "ting", "hud"],     "shutter": ["camera"], "typing": ["hud", "interface"],
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9%]+", " ", s).strip()


def index_path() -> Path:
    return home_dir() / "audiolib_index.json"


def libraries() -> list[str]:
    return [p for p in (load_config().get("audio_libraries") or []) if p]


def _kind(cat: str, sub: str, name: str) -> str:
    c = norm(cat + " " + sub)
    if any(h in c for h in MUSIC_HINTS) and not any(h in norm(cat) for h in ("sound effect", "sfx", "whoosh")):
        return "music"
    return "sfx"


def _moods(text: str) -> list[str]:
    t = norm(text)
    return [m for m, keys in MOODS.items() if any(k in t for k in keys)]


def _wav_duration(p: Path) -> float | None:
    try:
        with wave.open(str(p)) as w:
            return round(w.getnframes() / float(w.getframerate()), 2)
    except Exception:
        return None


def scan(paths: list[str] | None = None) -> dict:
    paths = paths or libraries()
    items, cats = [], {}
    for root in paths:
        root_p = Path(root)
        if not root_p.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(root_p):
            for fn in files:
                p = Path(dirpath) / fn
                if p.suffix.lower() not in AUDIO_EXT:
                    continue
                rel = p.relative_to(root_p)
                cat = rel.parts[0] if len(rel.parts) > 1 else "(gốc)"
                sub = "/".join(rel.parts[1:-1])
                kind = _kind(cat, sub, p.stem)
                dur = _wav_duration(p) if p.suffix.lower() == ".wav" else None
                if dur is not None and kind == "sfx" and dur > 45:
                    kind = "music" if any(h in norm(cat) for h in ("nhac", "bgm", "music")) else "sfx"
                iid = hashlib.md5(str(p).encode("utf-8")).hexdigest()[:8]
                items.append({"id": iid, "name": p.stem, "path": str(p), "cat": cat, "sub": sub, "kind": kind,
                              "dur": dur, "moods": _moods(cat + " " + sub + " " + p.stem),
                              "risky": any(h in norm(cat + " " + sub) for h in RISKY_HINTS),
                              "key": norm(cat + " " + sub + " " + p.stem)})
                c = cats.setdefault(cat, {"count": 0, "kind": kind})
                c["count"] += 1
    data = {"roots": paths, "items": items, "categories": cats}
    index_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _CACHE.clear()
    return {"files": len(items), "categories": len(cats),
            "music": sum(1 for i in items if i["kind"] == "music"), "sfx": sum(1 for i in items if i["kind"] == "sfx")}


_CACHE: dict = {}


def load() -> dict:
    if "data" in _CACHE:
        return _CACHE["data"]
    f = index_path()
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"roots": [], "items": [], "categories": {}}
    _CACHE["data"] = data
    _CACHE["by_id"] = {i["id"]: i for i in data["items"]}
    return data


def get(iid: str) -> dict | None:
    load()
    return _CACHE["by_id"].get(iid.replace("lib:", ""))


def add_library(path: str) -> dict:
    p = str(Path(path).expanduser())
    if not Path(p).is_dir():
        raise RuntimeError(f"Không thấy thư mục: {p}")
    cfg = load_config()
    libs = [x for x in (cfg.get("audio_libraries") or []) if x]
    if p not in libs:
        libs.append(p)
    cfg["audio_libraries"] = libs
    save_config(cfg)
    return scan(libs)


def search(query: str = "", kind: str | None = None, category: str | None = None, mood: str | None = None,
           limit: int = 30, safe_only: bool = False) -> list[dict]:
    data = load()
    q = norm(query)
    toks = [t for t in q.split() if t]
    catn = norm(category) if category else None
    moodn = norm(mood) if mood else None
    res = []
    for it in data["items"]:
        if kind and it["kind"] != kind:
            continue
        if catn and catn not in norm(it["cat"]):
            continue
        if safe_only and it.get("risky"):
            continue
        if moodn and not any(moodn in norm(m) for m in it["moods"]) and moodn not in it["key"]:
            continue
        if toks:
            hits = sum(1 for t in toks if t in it["key"])
            if hits == 0:
                continue
            score = hits * 10 + (5 if all(t in norm(it["name"]) for t in toks) else 0)
        else:
            score = 1
        res.append((score, it))
    res.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [dict(it) for _s, it in res[:max(1, int(limit))]]


def duration(it: dict) -> float | None:
    if it.get("dur"):
        return it["dur"]
    try:
        from .media import probe
        d = round(float(probe(it["path"])["duration"]), 2)
        it["dur"] = d
        return d
    except Exception:
        return None


def pick_for_role(role: str, seed: int = 0) -> dict | None:
    """Chọn 1 SFX trong thư viện của bạn cho vai trò (whoosh, pop, ding...). Ưu tiên tiếng ngắn."""
    if not load()["items"]:
        return None
    rnd = random.Random(f"{role}{seed}")
    pref = [norm(c) for c in ROLE_CATS.get(role, [])]
    in_pref = (lambda c: any(p in norm(c["cat"]) for p in pref)) if pref else (lambda c: False)
    short = (lambda L: [c for c in L if (c.get("dur") or 1.0) <= 3.0])
    named_all, cands_all = [], []
    for q in ROLE_QUERIES.get(role, [role]):
        qn = norm(q)
        cands = [c for c in search(q, kind="sfx", limit=300) if not c.get("risky")]
        named = [c for c in cands if qn in norm(c["name"])]
        for pool in ((short(named), named) if not pref else
                     (short([c for c in named if in_pref(c)]), [c for c in named if in_pref(c)])):
            if pool:
                return rnd.choice(pool[:12])
        named_all += named
        cands_all += cands
    if pref:            # nhóm đúng loại dù tên file không chứa từ khóa (vd. thư mục Subdrop)
        pool = [c for c in load()["items"] if c["kind"] == "sfx" and not c.get("risky") and in_pref(c)]
        pool = short(pool) or pool
        if pool:
            return rnd.choice(sorted(pool, key=lambda c: c["name"])[:20])
    for pool in (short(named_all), named_all, cands_all):
        if pool:
            return rnd.choice(pool[:12])
    return None
