"""CapCut PC (quốc tế, bản 9.x): ghi 1 bản nháp mới vào thư mục nháp của CapCut.
Dựng từ mẫu đã làm sạch (capcut_template.json — lấy từ bản nháp CapCut 9.7, đã bỏ mã máy / đường dẫn).
Thời gian = micro giây. clip.scale = tỉ lệ so với 'vừa khung' (CapCut mặc định); transform x/y = độ lệch tâm theo
nửa khung, y hướng LÊN. KHÔNG sửa bản nháp cũ hay root_meta_info.json của CapCut."""
from __future__ import annotations

import copy
import json
import os
import re
import time
import uuid
from pathlib import Path

TEMPLATE = Path(__file__).with_name("capcut_template.json")


def default_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"


def _id() -> str:
    u = str(uuid.uuid4()).upper()
    return u[:14] + u[14:18].lower() + u[18:]          # kiểu CapCut: 8-4-4(thường)-4-12


def _us(t: float) -> int:
    return int(round(float(t) * 1_000_000))


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip(" .")
    return s[:80] or "KLACUT"


def ratio(W: int, H: int) -> str:
    for r, (a, b) in {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:3": (4, 3), "3:4": (3, 4),
                      "4:5": (4, 5)}.items():
        if W * b == H * a:
            return r
    return "original"


class Draft:
    def __init__(self, W: int, H: int, fps: int, name: str):
        self.t = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        self.d = copy.deepcopy(self.t["content"])
        self.W, self.H = W, H
        self.d.update(id=_id(), name="", fps=float(fps))
        self.d["canvas_config"].update(ratio=ratio(W, H), width=W, height=H)
        self.mats = self.d["materials"]
        self.media_ids: dict[tuple, str] = {}
        self.name = name

    def _aux(self, kind: str, **kw) -> str:
        m = copy.deepcopy(self.t["aux"][kind])
        m["id"] = _id()
        m.update(kw)
        self.mats[kind].append(m)
        return m["id"]

    def material(self, c: dict, path: str | None = None, dur: float | None = None, w=None, h=None) -> str:
        path = str(Path(path or c["path"]).resolve()).replace("\\", "/")
        kind = "audio" if c["kind"] == "audio" else ("photo" if c["kind"] == "image" else "video")
        key = (path, kind)
        if key in self.media_ids:
            return self.media_ids[key]
        m = copy.deepcopy(self.t[f"{kind}_material"])
        mid = _id()
        name = Path(path).name
        if kind == "audio":
            m.update(id=mid, name=name, path=path, duration=_us(dur if dur is not None else c["media"]["duration"]),
                     local_material_id=str(uuid.uuid4()), music_id=str(uuid.uuid4()))
            self.mats["audios"].append(m)
        else:
            md = c.get("media") or {}
            m.update(id=mid, path=path, material_name=name, local_material_id=str(uuid.uuid4()),
                     width=int(w or md.get("width") or self.W), height=int(h or md.get("height") or self.H))
            if kind == "video":
                m.update(duration=_us(dur if dur is not None else md.get("duration") or 0),
                         has_audio=bool(c.get("has_audio")))
            self.mats["videos"].append(m)
        self.media_ids[key] = mid
        return mid

    def track(self, kind: str) -> dict:
        tr = copy.deepcopy(self.t[f"{kind}_track"])
        tr.update(id=_id(), attribute=0, segments=[])
        self.d["tracks"].append(tr)
        return tr

    def _timing(self, seg: dict, c: dict) -> None:
        src_d = c["duration"] * c["speed"] if c["kind"] != "image" else c["duration"]
        seg["source_timerange"] = {"start": _us(c["src_in"]) if c["kind"] != "image" else 0, "duration": _us(src_d)}
        seg["target_timerange"] = {"start": _us(c["start"]), "duration": _us(c["duration"])}
        seg["speed"] = float(c["speed"]) if c["kind"] != "image" else 1.0

    def video_seg(self, tr: dict, c: dict, layer: int, main: bool, path=None, geo=None, w=None, h=None) -> dict:
        seg = copy.deepcopy(self.t["video_segment"])
        seg["id"] = _id()
        seg["material_id"] = self.material(c, path, w=w, h=h)
        self._timing(seg, c)
        geo = geo or c["geo"]
        k = geo["s"] / geo["s_fit"] if geo.get("s_fit") else 1.0
        seg["clip"]["scale"] = {"x": round(k, 6), "y": round(k, 6)}
        seg["clip"]["transform"] = {"x": round(geo["dx"] / (self.W / 2), 6), "y": round(-geo["dy"] / (self.H / 2), 6)}
        seg["uniform_scale"] = {"on": True, "value": 1.0}
        seg["volume"] = float(c["volume"]) if c.get("has_audio") else 1.0
        seg["last_nonzero_volume"] = 1.0
        seg["render_index"] = seg["track_render_index"] = layer
        seg["track_attribute"] = 0
        canvas = {"type": "canvas_blur", "blur": 0.375} if (main and geo.get("mode") == "blur") else {}
        seg["extra_material_refs"] = [
            self._aux("speeds", speed=seg["speed"]), self._aux("placeholder_infos"), self._aux("canvases", **canvas),
            self._aux("sound_channel_mappings"), self._aux("material_colors"), self._aux("vocal_separations")]
        tr["segments"].append(seg)
        return seg

    def audio_seg(self, tr: dict, c: dict, layer: int) -> dict:
        seg = copy.deepcopy(self.t["audio_segment"])
        seg["id"] = _id()
        seg["material_id"] = self.material(c)
        self._timing(seg, c)
        seg["volume"] = float(c["volume"])
        seg["render_index"] = 0
        seg["track_render_index"] = layer
        seg["extra_material_refs"] = [
            self._aux("speeds", speed=seg["speed"]), self._aux("placeholder_infos"), self._aux("beats"),
            self._aux("sound_channel_mappings"), self._aux("vocal_separations")]
        tr["segments"].append(seg)
        return seg

    def meta(self, folder: Path, duration_us: int) -> dict:
        m = copy.deepcopy(self.t["meta"])
        now = int(time.time() * 1_000_000)
        m.update(draft_fold_path=str(folder).replace("\\", "/"), draft_root_path=str(folder.parent),
                 draft_id=_id(), draft_name=folder.name, draft_cover="", tm_draft_create=now, tm_draft_modified=now,
                 tm_duration=duration_us)
        return m


def build(tl: dict, overlay: dict | None, folder: Path) -> dict:
    """Ghi bản nháp vào 'folder' (mới, hoặc chỉ chứa file lớp chữ vừa dựng). Trả về thông tin bản nháp."""
    if (folder / "draft_content.json").exists():
        raise FileExistsError(f"Thư mục nháp đã có: {folder}")
    dr = Draft(tl["W"], tl["H"], tl["fps"], folder.name)
    layer = 0
    n_seg = 0
    for i, t in enumerate(tl["video_tracks"]):
        if not t["clips"]:
            continue
        tr = dr.track("video")
        for c in t["clips"]:
            dr.video_seg(tr, c, layer, main=(i == 0))
            n_seg += 1
        layer += 1
    ovl_path = None
    if overlay:
        tr = dr.track("video")
        oc = {"path": overlay["path"], "kind": "video", "has_audio": False, "media": {"duration": overlay["duration"],
              "width": tl["W"], "height": tl["H"]}, "start": 0.0, "duration": overlay["duration"],
              "src_in": 0.0, "src_out": overlay["duration"], "speed": 1.0, "volume": 1.0}
        dr.video_seg(tr, oc, layer, main=False, geo={"s": 1.0, "s_fit": 1.0, "dx": 0.0, "dy": 0.0})
        ovl_path = overlay["path"]
        layer += 1
        n_seg += 1
    for t in tl["audio_tracks"]:
        clips = t["clips"]
        if not clips:
            continue
        tr = dr.track("audio")
        for c in clips:
            dr.audio_seg(tr, c, layer)
            n_seg += 1
        layer += 1
    dur = _us(tl["duration"])
    dr.d["duration"] = dur
    folder.mkdir(parents=True, exist_ok=True)
    content = json.dumps(dr.d, ensure_ascii=False, separators=(",", ":"))
    # Chỉ ghi draft_content + draft_meta_info. KHÔNG tạo Timelines/ hay timeline_layout.json: CapCut 9.7 tự tạo khi
    # mở lần đầu; tạo sẵn (thiếu file đính kèm) làm CapCut không mở được bản nháp (đã thử trên máy thật).
    (folder / "draft_content.json").write_text(content, encoding="utf-8")
    (folder / "draft_meta_info.json").write_text(json.dumps(dr.meta(folder, dur), ensure_ascii=False),
                                                 encoding="utf-8")
    return {"folder": str(folder), "draft_id": dr.d["id"], "segments": n_seg, "tracks": len(dr.d["tracks"]),
            "overlay": ovl_path, "duration": tl["duration"]}


def capcut_running() -> bool:
    if os.name != "nt":
        return False
    import subprocess
    from ..util import CREATE_NO_WINDOW
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CapCut.exe", "/NH"], capture_output=True, text=True,
                       errors="replace", creationflags=CREATE_NO_WINDOW)
    return "capcut.exe" in (r.stdout or "").lower()
