"""Khung adapter cho provider CLOUD (Phase 1: CHỈ KHAI BÁO, CHƯA KÍCH HOẠT, KHÔNG GỌI MẠNG).

Sẽ hiện thực ở Phase 3 (lip-sync) / Phase 5 (thay nhân vật) sau khi bạn chọn dịch vụ và duyệt chi phí.
Quy tắc khi kích hoạt:
- Key đọc từ biến môi trường / config.json, KHÔNG in ra log, KHÔNG ghi vào jobs.json.
- Chỉ gửi khi có đồng ý 'cloud_upload' + người dùng bấm duyệt TỪNG job (job.cloud_approved).
- Hiện ước tính chi phí trước khi gửi.
"""
from __future__ import annotations

import os

from .base import AIProviderAdapter, Cap, JobContext, ProviderError, ProviderInfo


class _CloudStub(AIProviderAdapter):
    key_env = ""
    key_cfg = ""

    def _key(self) -> str | None:
        from ...util import load_config
        if self.key_env and os.environ.get(self.key_env):
            return os.environ[self.key_env]
        return ((load_config().get("remake_keys") or {}).get(self.key_cfg)) or None

    def detect(self) -> dict:
        has = bool(self._key())
        return {"available": False, "has_key": has,
                "reason": f"Chưa kích hoạt (dự kiến Phase {self.info.phase}). "
                          + ("Đã có key." if has else f"Chưa có key ({self.key_env}).")}

    def validate_config(self, cfg: dict) -> list[str]:
        errs = []
        if not self._key():
            errs.append(f"Thiếu API key ({self.key_env} hoặc config.json → remake_keys.{self.key_cfg})")
        return errs

    def execute(self, job: dict, ctx: JobContext) -> dict:
        raise ProviderError("not_enabled", f"{self.info.name}: chưa kích hoạt ở Phase 1 — không gửi dữ liệu nào.",
                            retryable=False)


class ReplicateWanAnimate(_CloudStub):
    info = ProviderInfo("replicate_wan_animate", "Replicate · Wan 2.2 Animate (thay nhân vật)", "cloud", "wan-2.2",
                        [Cap.CHARACTER_REPLACE], is_ai=True, paid=True, phase=5,
                        description="Thay toàn bộ nhân vật theo chuyển động video gốc. Đoạn ≤ ~30s.")
    key_env, key_cfg = "REPLICATE_API_TOKEN", "replicate"


class AlibabaWanAnimate(_CloudStub):
    info = ProviderInfo("alibaba_wan_animate", "Alibaba Model Studio · wan2.2-animate-mix", "cloud", "wan-2.2",
                        [Cap.CHARACTER_REPLACE], is_ai=True, paid=True, phase=5,
                        description="Thay nhân vật, video nguồn 2–30s, xuất 480p/720p.")
    key_env, key_cfg = "DASHSCOPE_API_KEY", "dashscope"


class CloudLipSync(_CloudStub):
    info = ProviderInfo("cloud_lipsync", "Lip-sync cloud (chọn ở Phase 3)", "cloud", "-",
                        [Cap.LIPSYNC], is_ai=True, paid=True, phase=3,
                        description="Khớp khẩu hình chất lượng cao cho cảnh khó.")
    key_env, key_cfg = "LIPSYNC_API_KEY", "lipsync"
