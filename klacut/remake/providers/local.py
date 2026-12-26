"""Provider chạy TRÊN MÁY, không dùng AI (Phase 1): phân tích thông số/cảnh cơ bản, tạo bản xem trước sao chép nguồn."""
from __future__ import annotations

import json
from pathlib import Path

from .base import AIProviderAdapter, Cap, JobContext, ProviderError, ProviderInfo


def _ffmpeg(args: list[str], ctx: JobContext, total: float) -> None:
    import re
    import subprocess
    from ...util import find_binary
    cmd = [find_binary("ffmpeg"), "-v", "error", "-y", "-progress", "pipe:1", "-nostats", *args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for line in p.stdout:
            m = re.match(r"out_time_ms=(\d+)", line.strip())
            if m and total > 0:
                ctx.report(min(0.99, int(m.group(1)) / 1e6 / total))
            if ctx._cancelled():
                p.kill()
                raise ProviderError("cancelled", "Người dùng đã hủy")
        p.wait()
        if p.returncode != 0:
            err = p.stderr.read()[-600:]
            if "No space left" in err:
                raise ProviderError("disk_full", "Ổ đĩa đầy khi ghi video")
            raise ProviderError("internal", f"FFmpeg lỗi: {err}")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except Exception:
                pass


class LocalAnalyzeProvider(AIProviderAdapter):
    info = ProviderInfo("local_analyze", "Phân tích cơ bản (trên máy, không AI)", "local", "1.0",
                        [Cap.ANALYZE], description="FFprobe + dò điểm cắt cảnh bằng FFmpeg. Không dùng mô hình AI.")

    def execute(self, job: dict, ctx: JobContext) -> dict:
        from ..assets import check_video
        from ...reference import _scenes_fast
        src = (ctx.data.get("source") or {}).get("path")
        if not src or not Path(src).exists():
            raise ProviderError("invalid_input", "Chưa có video nguồn")
        ctx.report(0.1, "Đọc thông số")
        chk = check_video(src)
        ctx.check_cancel()
        ctx.report(0.3, "Dò điểm cắt cảnh")
        dur = float(chk["info"].get("duration") or 0)
        cuts = [round(t, 2) for t in _scenes_fast(src) if 0.2 < t < dur - 0.2]
        bounds = [0.0] + cuts + [dur]
        scenes = [{"id": f"s{i + 1:02d}", "start": round(a, 2), "end": round(b, 2), "duration": round(b - a, 2),
                   "status": "chưa phân tích sâu (Phase 2)"}
                  for i, (a, b) in enumerate(zip(bounds, bounds[1:])) if b - a > 0.05]
        out = Path(ctx.out_dir) / "analysis_basic.json"
        out.write_text(json.dumps({"video": chk["info"], "scenes": scenes}, ensure_ascii=False, indent=2), encoding="utf-8")
        ctx.report(1.0, f"{len(scenes)} cảnh")
        return {"outputs": [{"path": str(out), "kind": "analysis", "label": "Phân tích cơ bản"}],
                "scenes": scenes, "notes": "Phân tích cơ bản (không AI): thông số + điểm cắt cảnh"}


class LocalCopyProvider(AIProviderAdapter):
    info = ProviderInfo("local_copy", "Bản xem trước từ nguồn (trên máy, không AI)", "local", "1.0",
                        [Cap.PREVIEW], description="Mã hóa lại video nguồn thành bản xem trước. "
                        "KHÔNG thay người/sản phẩm/giọng — dùng để kiểm thử đường đi preview → timeline.")

    def execute(self, job: dict, ctx: JobContext) -> dict:
        src = (ctx.data.get("source") or {}).get("path")
        if not src or not Path(src).exists():
            raise ProviderError("invalid_input", "Chưa có video nguồn")
        dur = float(((ctx.data.get("source") or {}).get("check") or {}).get("info", {}).get("duration") or 0)
        lim = float(ctx.params.get("max_seconds") or 0)
        out = Path(ctx.out_dir) / "preview_copy.mp4"
        args = ["-i", src]
        if lim > 0:
            args += ["-t", f"{lim:.2f}"]
            dur = min(dur, lim)
        args += ["-vf", "scale='min(1080,iw)':-2,drawtext=text='BAN SAO NGUON - CHUA CO AI':x=20:y=20:fontsize=28:"
                 "fontcolor=white:box=1:boxcolor=black@0.5",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", str(out)]
        _ffmpeg(args, ctx, dur)
        ctx.report(1.0, "Xong")
        return {"outputs": [{"path": str(out), "kind": "video", "label": "Bản sao nguồn (không AI)"}],
                "notes": "Không có xử lý AI"}
