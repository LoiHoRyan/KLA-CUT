"""Provider AI THẬT chạy trên máy (Phase 2): YOLOX-s (ONNX) + faster-whisper + bám vùng/chuyển động.

Không gửi gì ra ngoài. GPU NVIDIA nếu có (khóa GPU, giới hạn VRAM), không thì CPU.
"""
from __future__ import annotations

from pathlib import Path

from .base import AIProviderAdapter, Cap, JobContext, ProviderError, ProviderInfo


class LocalVisionProvider(AIProviderAdapter):
    info = ProviderInfo(
        "local_vision", "Phân tích AI trên máy (YOLOX-s + Whisper)", "local", "2.0", [Cap.VISION],
        is_ai=True, needs_gpu=False, vram_gb=0.0, phase=2,
        description=("Cảnh, lời nói tiếng Việt, người/vật thể (COCO, không nhận SKU), bám vùng sản phẩm khoanh tay, "
                     "chuyển động, kế hoạch remake từng cảnh. Chạy hoàn toàn trên máy."),
        extra={"models": ["yolox_s.onnx (35 MB, Apache-2.0)", "Whisper đã có sẵn trong máy (không tự tải)"]})

    def detect(self) -> dict:
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            return {"available": False, "reason": "Chưa cài onnxruntime (pip install onnxruntime-gpu)"}
        from ..analysis import models
        st = models.verify()
        return {"available": True, "reason": "" if st["ok"] else
                f"{st['reason']} — bước phát hiện người/vật thể sẽ bị bỏ qua (bấm 'Tải YOLOX-s')",
                "model_ok": st["ok"]}

    def wants_gpu(self, params: dict) -> bool:
        if params.get("use_gpu") is False:
            return False
        from .. import sysinfo
        return sysinfo.gpu_info() is not None

    def execute(self, job: dict, ctx: JobContext) -> dict:
        from ..analysis import Cancelled, run
        from ..store import sha256 as file_sha
        src = (ctx.data.get("source") or {}).get("path")
        if not src or not Path(src).exists():
            raise ProviderError("invalid_input", "Chưa có video nguồn")
        sha = (ctx.data.get("source") or {}).get("sha256") or file_sha(Path(src))
        out_dir = Path(ctx.out_dir)
        rp_dir = out_dir.parents[1]
        params = dict(ctx.params or {})
        rois = [r for r in (ctx.data.get("product_rois") or []) if r.get("box_norm")]
        try:
            res = run(src, out_dir, rp_dir / "cache" / "analysis", src_sha=sha, params=params, rois=rois,
                      force_scene=params.get("scene_id"), report=ctx.report, cancelled=ctx._cancelled)
        except Cancelled:
            raise ProviderError("cancelled", "Người dùng đã hủy")
        except MemoryError as e:
            raise ProviderError("oom", f"Thiếu bộ nhớ: {e}")
        except OSError as e:
            if "No space" in str(e):
                raise ProviderError("disk_full", "Ổ đĩa đầy khi ghi kết quả phân tích")
            raise
        m = res["manifest"]
        adir = Path(res["dir"])
        scenes = [_summary(s, adir) for s in res["scenes"]]
        parts = []
        if m["ai_parts"]["asr"]:
            dev = "dùng kết quả đã lưu" if m["stages"]["asr"].get("cached") else m["models"]["asr"]["device"]
            parts.append(f"lời nói ({m['models']['asr']['name']}, {dev})")
        else:
            parts.append(f"lời nói: chưa chạy — {m['models']['asr']['reason']}")
        det = m["stages"]["vision"].get("detector") or {}
        parts.append(f"người/vật thể (YOLOX-s, {det.get('device') or 'dùng kết quả đã lưu'})" if m["ai_parts"]["detection"]
                     else f"người/vật thể: chưa chạy — {m['stages']['vision'].get('reason')}")
        note = (f"AI trên máy · {len(scenes)} cảnh · " + " · ".join(parts)
                + f" · {m['speed']['total_seconds']}s cho {m['speed']['video_seconds']}s video")
        outs = [{"path": str(adir / "remake_plan.json"), "kind": "analysis", "label": "Kế hoạch remake từng cảnh"},
                {"path": str(adir / "manifest.json"), "kind": "analysis", "label": "Thông tin lần phân tích"}]
        return {"outputs": outs, "scenes": scenes, "notes": note,
                "analysis": {"version": out_dir.name, "dir": str(adir), "is_ai": True, "is_mock": False,
                             "ai_parts": m["ai_parts"], "created": m["created"], "speed": m["speed"],
                             "vram": {k: m["vram"].get(k) for k in ("available", "gpu", "peak_delta_mb", "peak_used_mb",
                                                                    "total_mb")},
                             "scene_id": params.get("scene_id")}}


def _summary(s: dict, adir: Path) -> dict:
    kf = next((k for k in s["keyframes"] if k["role"] == "mid"), (s["keyframes"] or [None])[0])
    return {"id": s["id"], "shot": s["shot"], "start": s["start"], "end": s["end"], "duration": s["duration"],
            "boundary_in": s["boundary_in"], "thumb": str(adir / kf["path"]) if kf else None,
            "transcript": (s["transcript"]["text"] or "")[:400], "persons": len(s["persons"]),
            "products": [p["label"] for p in s["products"]],
            "difficulty": s["difficulty"]["score"], "level": s["difficulty"]["level"],
            "method": (s["suggested_methods"] or [""])[0], "warnings": len(s["warnings"]),
            "status": "đã phân tích (AI trên máy)", "is_ai": True}
