"""Việc giao cho Open Design: motion graphics (MP4) và thumbnail/poster (PNG).
Mỗi việc có 1 thư mục riêng trong dự án KLACUT: assets/opendesign/<job>/ — được import vào Open Design làm
thư mục dự án, nên mọi file agent tạo ra nằm ngay trong dự án KLACUT."""
from __future__ import annotations

import json
import time
from pathlib import Path

KINDS = {
    "motion": {"label": "Motion graphics (MP4)", "ext": (".mp4", ".mov", ".webm"), "out": "klacut_output.mp4"},
    "thumbnail": {"label": "Thumbnail / poster (PNG)", "ext": (".png", ".jpg", ".jpeg", ".webp"),
                  "out": "klacut_output.png"},
}


def prompt(kind: str, brief: str, W: int, H: int, fps: int = 30, duration: float = 5.0,
           brand: dict | None = None, design_system_path: str | None = None, refs: dict | None = None,
           ref_note: str = "") -> str:
    brief = " ".join((brief or "").split())
    if not brief:
        raise ValueError("Chưa nhập nội dung yêu cầu")
    if kind not in KINDS:
        raise ValueError(f"Loại việc không hợp lệ: {kind}")
    out = KINDS[kind]["out"]
    lines = []
    if kind == "motion":
        lines += [f"Create a {duration:g}-second motion graphics video, {W}x{H} px, {fps} fps, for a short vertical "
                  "social video (TikTok/Reels/Shorts).",
                  f"Brief (Vietnamese, keep every on-screen text exactly as written, with correct diacritics): {brief}",
                  "Render the final video with the local HyperFrames renderer (od media generate --surface video "
                  f"--model hyperframes-html) and save the final MP4 in the project root as `{out}`.",
                  f"The video must be exactly {duration:g} seconds, no audio track needed."]
    else:
        lines += [f"Design a {W}x{H} px thumbnail / cover image for a short social video.",
                  f"Brief (Vietnamese, keep every on-screen text exactly as written, with correct diacritics): {brief}",
                  f"Export the final design as a PNG image in the project root named `{out}` "
                  "(e.g. od export <file>.html --format image --image-format png).",
                  "Large readable text, strong contrast, keep important content inside the central safe area."]
    if brand:
        c, f = brand["colors"], brand["fonts"]
        lines += [f"Brand: {brand['name']}. Colors: primary {c['primary']}, secondary {c['secondary']}, "
                  f"accent {c['accent']}, text {c['text']}, background {c['background']}. "
                  f"Fonts: heading {f['heading']}, body {f['body']}."]
        if brand.get("tone"):
            lines.append(f"Tone: {brand['tone']}")
        if design_system_path:
            lines.append(f"Brand design system (DESIGN.md, tokens.css, logo) is in `{design_system_path}` inside this "
                         "project — follow it and use the logo file from there if a logo is needed.")
    from .refs import prompt_lines
    lines += prompt_lines(refs or {}, ref_note)
    lines.append("Do not ask follow-up questions; make reasonable creative choices and finish with the file saved.")
    return "\n".join(lines)


def new_job_dir(assets: Path, kind: str) -> Path:
    base = assets / "opendesign"
    base.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    d, k = base / f"{kind}_{stamp}", 1
    while d.exists():
        k += 1
        d = base / f"{kind}_{stamp}_{k}"
    d.mkdir()
    return d


def snapshot(d: Path) -> dict[str, float]:
    return {str(p.relative_to(d)): p.stat().st_mtime for p in d.rglob("*") if p.is_file()}


def _visible(d: Path, p: Path) -> bool:
    """Bỏ thư mục ẩn của Open Design (.od-frames, .od-skills…) và gói bộ nhận diện đã chép vào."""
    rel = p.relative_to(d).parts
    return not any(x.startswith(".") for x in rel) and rel[0] not in ("brand", "refs")


def find_output(d: Path, kind: str, before: dict[str, float]) -> Path | None:
    """File kết quả: ưu tiên đúng tên đã yêu cầu; nếu không có, file mới nhất đúng loại tạo sau khi bắt đầu."""
    exts = KINDS[kind]["ext"]
    named = d / KINDS[kind]["out"]
    if named.is_file() and named.stat().st_size > 0:
        return named
    new = [p for p in d.rglob("*") if p.is_file() and p.suffix.lower() in exts and p.stat().st_size > 0
           and _visible(d, p) and before.get(str(p.relative_to(d))) != p.stat().st_mtime]
    return max(new, key=lambda p: p.stat().st_mtime) if new else None


def html_candidates(d: Path, before: dict[str, float]) -> list[Path]:
    return sorted((p for p in d.rglob("*.html") if _visible(d, p)
                   and before.get(str(p.relative_to(d))) != p.stat().st_mtime),
                  key=lambda p: p.stat().st_mtime, reverse=True)


def write_record(d: Path, rec: dict) -> None:
    (d / "klacut_job.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
