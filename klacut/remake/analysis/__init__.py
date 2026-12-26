"""Phase 2 — phân tích video bằng AI chạy trên máy (không cloud): cảnh, lời nói, người/vật thể, bám vùng, chuyển động,
kế hoạch remake từng cảnh. Xem pipeline.run()."""
from .pipeline import DEFAULTS, SCHEMA, Cancelled, run

__all__ = ["run", "DEFAULTS", "SCHEMA", "Cancelled"]
