"""AI REMAKE — module tái tạo video bán hàng từ video tham chiếu (Phase 1: nền móng).

Bật/tắt bằng feature flag: config.json -> "features": {"ai_remake": true}
hoặc biến môi trường KLACUT_FEATURE_AI_REMAKE=1 (0 để tắt cưỡng bức).
Khi tắt: không có tab, mọi lệnh remake_* từ chối chạy; phần mềm cũ không bị ảnh hưởng.

Phase 1 KHÔNG có mô hình AI thật. Mọi kết quả từ provider "mock" đều có nhãn MOCK và không được
áp dụng vào timeline.
"""
from __future__ import annotations

import os

FLAG = "ai_remake"


def is_enabled(cfg: dict | None = None) -> bool:
    env = os.environ.get("KLACUT_FEATURE_AI_REMAKE")
    if env is not None and env.strip() != "":
        return env.strip().lower() in ("1", "true", "yes", "on")
    if cfg is None:
        from ..util import load_config
        cfg = load_config()
    return bool((cfg.get("features") or {}).get(FLAG, False))


def set_enabled(on: bool) -> None:
    from ..util import load_config, save_config
    cfg = load_config()
    feats = dict(cfg.get("features") or {})
    feats[FLAG] = bool(on)
    cfg["features"] = feats
    save_config(cfg)


class RemakeDisabled(RuntimeError):
    pass


def require_enabled() -> None:
    if not is_enabled():
        raise RemakeDisabled("AI Remake đang TẮT. Bật trong menu Công cụ → 'Bật AI Remake (thử nghiệm)' "
                             "hoặc config.json: \"features\": {\"ai_remake\": true}.")
