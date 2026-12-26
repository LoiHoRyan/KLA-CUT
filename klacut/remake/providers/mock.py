"""Provider GIẢ LẬP (MOCK) — chỉ để kiểm thử luồng job/phiên bản/giao diện.

Kết quả là video nguồn có dải chữ đỏ "MOCK - KHONG PHAI KET QUA AI". KHÔNG được báo là AI đã chạy,
KHÔNG được áp dụng vào timeline (JobManager/lệnh apply chặn).
params.simulate = no_credit | timeout | network | oom | crash  -> giả lập lỗi để kiểm thử xử lý lỗi.
params.use_gpu = True -> đi qua khóa GPU / kiểm tra VRAM như một job nặng.
"""
from __future__ import annotations

import time
from pathlib import Path

from .base import AIProviderAdapter, Cap, JobContext, ProviderError, ProviderInfo
from .local import _ffmpeg


class MockProvider(AIProviderAdapter):
    info = ProviderInfo("mock", "MOCK — giả lập (không phải AI)", "local", "1.0",
                        [Cap.ANALYZE, Cap.PREVIEW, Cap.TTS, Cap.LIPSYNC, Cap.PRODUCT_REPLACE, Cap.FACE_REPLACE,
                         Cap.CHARACTER_REPLACE, Cap.COMPOSE],
                        is_mock=True, description="Chạy thử luồng xử lý. Kết quả có nhãn MOCK, không dùng được.")

    def execute(self, job: dict, ctx: JobContext) -> dict:
        sim = ctx.params.get("simulate")
        for i in range(5):
            ctx.check_cancel()
            ctx.report(0.1 + i * 0.1, "Giả lập xử lý")
            time.sleep(float(ctx.params.get("step_sleep", 0.05)))
        if sim == "no_credit":
            raise ProviderError("no_credit", "MOCK: giả lập hết credit API")
        if sim == "timeout":
            raise ProviderError("timeout", "MOCK: giả lập quá thời gian")
        if sim == "network":
            raise ProviderError("network", "MOCK: giả lập mất mạng")
        if sim == "oom":
            raise ProviderError("oom", "MOCK: giả lập tràn VRAM")
        if sim == "crash":
            raise ValueError("MOCK: giả lập lỗi lập trình")
        src = (ctx.data.get("source") or {}).get("path")
        if not src or not Path(src).exists():
            raise ProviderError("invalid_input", "Chưa có video nguồn")
        dur = min(8.0, float(((ctx.data.get("source") or {}).get("check") or {}).get("info", {}).get("duration") or 8))
        out = Path(ctx.out_dir) / "mock_preview.mp4"
        _ffmpeg(["-i", src, "-t", f"{dur:.2f}", "-vf",
                 "scale='min(720,iw)':-2,drawbox=x=0:y=ih/2-40:w=iw:h=80:color=red@0.75:t=fill,"
                 "drawtext=text='MOCK - KHONG PHAI KET QUA AI':x=(w-tw)/2:y=h/2-14:fontsize=28:fontcolor=white",
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-an", str(out)], ctx, dur)
        ctx.report(1.0, "Xong (MOCK)")
        return {"outputs": [{"path": str(out), "kind": "video", "label": "MOCK — không phải kết quả AI"}],
                "notes": "Kết quả giả lập"}
