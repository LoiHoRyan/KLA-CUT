"""Danh bạ provider. Thêm provider mới: tạo lớp con AIProviderAdapter rồi đăng ký vào REGISTRY."""
from __future__ import annotations

from .base import JOB_CAPS, AIProviderAdapter, ProviderError, ProviderInfo
from .cloud import AlibabaWanAnimate, CloudLipSync, ReplicateWanAnimate
from .local import LocalAnalyzeProvider, LocalCopyProvider
from .local_ai import LocalVisionProvider
from .local_tts import LocalDubMix, LocalVieNeuTTS
from .mock import MockProvider

REGISTRY: dict[str, AIProviderAdapter] = {}
for _cls in (LocalAnalyzeProvider, LocalVisionProvider, LocalVieNeuTTS, LocalDubMix, LocalCopyProvider, MockProvider, ReplicateWanAnimate, AlibabaWanAnimate,
             CloudLipSync):
    _p = _cls()
    REGISTRY[_p.info.id] = _p


def get(pid: str) -> AIProviderAdapter:
    if pid not in REGISTRY:
        raise KeyError(f"Không có provider '{pid}'. Có: {list(REGISTRY)}")
    return REGISTRY[pid]


def for_job(kind: str) -> list[AIProviderAdapter]:
    cap = JOB_CAPS.get(kind)
    return [p for p in REGISTRY.values() if cap in p.info.capabilities]


def listing() -> list[dict]:
    out = []
    for p in REGISTRY.values():
        d = p.info.to_dict()
        try:
            d["detect"] = p.detect()
        except Exception as e:
            d["detect"] = {"available": False, "reason": str(e)[:200]}
        out.append(d)
    return out


__all__ = ["REGISTRY", "get", "for_job", "listing", "ProviderError", "ProviderInfo", "AIProviderAdapter"]
