"""Xuất dự án sang Premiere Pro (FCP7 XML) / CapCut PC (bản nháp). Chỉ ĐỌC dự án, không sửa dự án.
Chuyển: cắt clip + âm thanh + chữ/đồ họa/phụ đề đã dựng thành 1 video nền trong suốt (track trên cùng) + .srt."""
from __future__ import annotations

import time
from pathlib import Path

from .commands import B, S, Ctx, _resolve_path, command


def _prep(ctx: Ctx, text: bool):
    from . import interchange as X
    if not any(t["clips"] for t in ctx.p["tracks"]):
        raise RuntimeError("Timeline đang trống, chưa có gì để xuất")
    tl = X.timeline(ctx.p)
    return X, tl, (text and tl["has_text"])


@command("export_premiere",
         "Xuất dự án sang Premiere Pro: file FCP7 XML (Premiere: File > Import) + lớp chữ/phụ đề trong suốt "
         "(ProRes 4444 .mov, track trên cùng) + .srt. Mặc định vào exports/<tên>_premiere_<giờ>/.",
         {"out_dir": S("thư mục đầu ra (tùy chọn)"), "text": B("dựng lớp chữ/phụ đề trong suốt (mặc định có)")},
         [], "action")
def export_premiere(ctx: Ctx, out_dir=None, text=True):
    from .interchange import overlay as OV, premiere as PR
    X, tl, want_text = _prep(ctx, text)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    d = _resolve_path(ctx, out_dir) if out_dir else ctx.sess.dir / "exports" / f"{_safe(ctx.p['name'])}_premiere_{stamp}"
    d.mkdir(parents=True, exist_ok=True)
    ovl = OV.render_overlay(ctx.p, d / "KLACUT_chu_phu_de.mov", tl["duration"]) if want_text else None
    xml = d / f"{_safe(ctx.p['name'])}.xml"
    xml.write_text(PR.build_xml(tl, ovl), encoding="utf-8")
    srt = OV.write_srt(ctx.p, d / f"{_safe(ctx.p['name'])}.srt")
    return {"folder": str(d), "xml": str(xml), "overlay": ovl and ovl["path"], "srt": srt and srt["path"],
            "clips": sum(len(t["clips"]) for t in tl["video_tracks"] + tl["audio_tracks"]),
            "not_transferred": X.limits(tl)}


@command("export_capcut",
         "Xuất dự án sang CapCut PC: tạo 1 bản nháp MỚI trong thư mục nháp CapCut (không đụng bản nháp cũ) gồm cắt "
         "clip + âm thanh + lớp chữ/phụ đề trong suốt (track trên cùng). Nên đóng CapCut trước khi xuất, mở lại để thấy.",
         {"root": S("thư mục nháp CapCut (mặc định %LOCALAPPDATA%/CapCut/User Data/Projects/com.lveditor.draft)"),
          "name": S("tên bản nháp (mặc định: tên dự án + giờ)"), "text": B("dựng lớp chữ/phụ đề (mặc định có)")},
         [], "action")
def export_capcut(ctx: Ctx, root=None, name=None, text=True):
    from .interchange import capcut as CC, overlay as OV
    X, tl, want_text = _prep(ctx, text)
    r = Path(root).expanduser() if root else CC.default_root()
    if not r.is_dir():
        raise FileNotFoundError(f"Không thấy thư mục nháp CapCut: {r} (CapCut PC đã cài và mở ít nhất 1 lần chưa?)")
    base = CC.safe_name(name or f"{ctx.p['name']} KLACUT {time.strftime('%m%d %H%M')}")
    folder, k = r / base, 1
    while folder.exists():
        k += 1
        folder = r / f"{base} ({k})"
    running = CC.capcut_running()
    ovl = None
    if want_text:
        folder.mkdir(parents=True)
        ovl = OV.render_overlay(ctx.p, folder / "KLACUT_chu_phu_de.mov", tl["duration"])
    info = CC.build(tl, ovl, folder)
    srt = OV.write_srt(ctx.p, folder / "KLACUT_phu_de.srt")
    return {**info, "name": folder.name, "srt": srt and srt["path"], "capcut_running": running,
            "not_transferred": X.limits(tl)}


def _safe(s: str) -> str:
    from .interchange.capcut import safe_name
    return safe_name(s or "KLACUT")
