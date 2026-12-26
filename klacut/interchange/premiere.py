"""Premiere Pro: ghi FCP7 XML (xmeml v4) — File > Import trong Premiere.
Đơn vị thời gian = khung hình (timebase = fps dự án, không NTSC).
Basic Motion: scale = % so với kích thước gốc của file; center = độ lệch tâm / kích thước khung (y hướng xuống)."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape


def pathurl(path: str) -> str:
    p = str(Path(path).resolve()).replace("\\", "/")
    if len(p) > 1 and p[1] == ":":                       # C:/... -> file://localhost/C%3a/...
        return "file://localhost/" + p[0] + "%3a" + quote(p[2:], safe="/")
    return "file://localhost" + quote(p, safe="/")


def _rate(fps: int) -> str:
    return f"<rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate>"


class _W:
    def __init__(self, fps: int):
        self.fps = fps
        self.files: dict[str, str] = {}
        self.n = 0

    def f(self, t: float) -> int:
        return int(round(t * self.fps))

    def media_frames(self, c: dict) -> int:
        if c["kind"] == "image":
            return self.f(3600)
        return self.f(float(c["media"].get("duration") or c["duration"]))

    def file(self, c: dict) -> str:
        key = c["path"]
        if key in self.files:
            return f'<file id="{self.files[key]}"/>'
        fid = f"file-{len(self.files) + 1}"
        self.files[key] = fid
        m = c["media"]
        dur = self.media_frames(c)
        media = []
        if c["kind"] != "audio":
            media.append(f"<video><samplecharacteristics>{_rate(self.fps)}<width>{int(m.get('width') or 0)}</width>"
                         f"<height>{int(m.get('height') or 0)}</height></samplecharacteristics></video>")
        if c["has_audio"]:
            sr = int(m.get("sample_rate") or 48000)
            media.append(f"<audio><samplecharacteristics><depth>16</depth><samplerate>{sr}</samplerate>"
                         f"</samplecharacteristics><channelcount>2</channelcount></audio>")
        return (f'<file id="{fid}"><name>{escape(Path(key).name)}</name><pathurl>{escape(pathurl(key))}</pathurl>'
                f"{_rate(self.fps)}<duration>{dur}</duration><media>{''.join(media)}</media></file>")

    def clip(self, c: dict, kind: str, extra: str = "", src_track: int = 1, links: str = "") -> str:
        self.n += 1
        cid = f"clipitem-{self.n}"
        start, end = self.f(c["start"]), self.f(c["start"] + c["duration"])
        if c["kind"] == "image":
            cin, cout = 0, end - start
        else:
            cin, cout = self.f(c["src_in"]), self.f(c["src_out"])
        speed = ""
        if abs(c["speed"] - 1.0) > 1e-4 and c["kind"] != "image":
            speed = ("<filter><effect><name>Time Remap</name><effectid>timeremap</effectid>"
                     "<effectcategory>motion</effectcategory><effecttype>motion</effecttype>"
                     f"<mediatype>video</mediatype><parameter><parameterid>speed</parameterid><name>speed</name>"
                     f"<valuemin>-100000</valuemin><valuemax>100000</valuemax><value>{c['speed'] * 100:.4f}</value>"
                     "</parameter><parameter><parameterid>reverse</parameterid><name>reverse</name>"
                     "<value>FALSE</value></parameter><parameter><parameterid>frameblending</parameterid>"
                     "<name>frameblending</name><value>FALSE</value></parameter></effect></filter>")
        st = f"<sourcetrack><mediatype>{kind}</mediatype><trackindex>{src_track}</trackindex></sourcetrack>" \
            if kind == "audio" else ""
        return (f'<clipitem id="{cid}"><name>{escape(c["name"])}</name><enabled>TRUE</enabled>'
                f"<duration>{self.media_frames(c)}</duration>{_rate(self.fps)}"
                f"<start>{start}</start><end>{end}</end><in>{cin}</in><out>{cout}</out>"
                f"{self.file(c)}{st}{speed}{extra}{links}</clipitem>")


def motion(geo: dict, W: int, H: int) -> str:
    return ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion"
            "</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>"
            "<parameter><parameterid>scale</parameterid><name>Scale</name><valuemin>0</valuemin>"
            f"<valuemax>10000</valuemax><value>{geo['s'] * 100:.4f}</value></parameter>"
            "<parameter><parameterid>center</parameterid><name>Center</name><value>"
            f"<horiz>{geo['dx'] / W:.6f}</horiz><vert>{geo['dy'] / H:.6f}</vert></value></parameter>"
            "</effect></filter>")


def level(v: float) -> str:
    return ("<filter><effect><name>Audio Levels</name><effectid>audiolevels</effectid><effectcategory>audiolevels"
            "</effectcategory><effecttype>audiolevels</effecttype><mediatype>audio</mediatype><parameter>"
            "<parameterid>level</parameterid><name>Level</name><valuemin>0</valuemin><valuemax>3.98109</valuemax>"
            f"<value>{max(0.0, min(3.98109, v)):.5f}</value></parameter></effect></filter>")


def build_xml(tl: dict, overlay: dict | None = None, name: str | None = None) -> str:
    W, H, fps = tl["W"], tl["H"], tl["fps"]
    w = _W(fps)
    vtracks, atracks = [], []
    clip_audio = []                       # tiếng của clip video -> track audio riêng
    for tr in tl["video_tracks"]:
        items = []
        for c in tr["clips"]:
            items.append(w.clip(c, "video", motion(c["geo"], W, H)))
            if c["kind"] == "video" and c["has_audio"] and c["volume"] > 0:
                clip_audio.append(c)
        vtracks.append(items)
    if overlay:
        oc = {"path": overlay["path"], "kind": "video", "has_audio": False, "name": "KLACUT chữ + phụ đề",
              "media": {"duration": overlay["duration"], "width": W, "height": H},
              "start": 0.0, "duration": overlay["duration"], "src_in": 0.0, "src_out": overlay["duration"],
              "speed": 1.0}
        vtracks.append([w.clip(oc, "video", motion({"s": 1.0, "dx": 0.0, "dy": 0.0}, W, H))])
    if clip_audio:
        atracks.append([w.clip(c, "audio", level(c["volume"])) for c in clip_audio])
    for tr in tl["audio_tracks"]:
        atracks.append([w.clip(c, "audio", level(c["volume"])) for c in tr["clips"] if c["volume"] > 0])
    atracks = [t for t in atracks if t]
    dur = w.f(tl["duration"])
    vx = "".join(f"<track>{''.join(t)}<enabled>TRUE</enabled><locked>FALSE</locked></track>" for t in vtracks)
    ax = "".join(f"<track>{''.join(t)}<enabled>TRUE</enabled><locked>FALSE</locked>"
                 f"<outputchannelindex>{1 + i % 2}</outputchannelindex></track>" for i, t in enumerate(atracks))
    seq = name or tl["name"]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
            f'<sequence id="sequence-1"><name>{escape(seq)}</name><duration>{dur}</duration>{_rate(fps)}'
            "<timecode><rate><timebase>{0}</timebase><ntsc>FALSE</ntsc></rate><string>00:00:00:00</string>"
            "<frame>0</frame><displayformat>NDF</displayformat></timecode>".format(fps) +
            f"<media><video><format><samplecharacteristics>{_rate(fps)}<width>{W}</width><height>{H}</height>"
            "<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio><fielddominance>none"
            "</fielddominance></samplecharacteristics></format>" + vx + "</video>"
            "<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>16</depth>"
            "<samplerate>48000</samplerate></samplecharacteristics></format>" + ax + "</audio></media>"
            "</sequence></xmeml>\n")
