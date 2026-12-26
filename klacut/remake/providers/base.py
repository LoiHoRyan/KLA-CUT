"""AIProviderAdapter: giao diện chung cho mọi nhà cung cấp xử lý (chạy trên máy hoặc cloud).

Mỗi provider khai báo:
  info        id, tên, local/cloud, có phải MOCK, có phải AI thật, phiên bản, khả năng, cần GPU, VRAM, có tính phí
  detect()    có dùng được trên máy này không (thiếu key / thiếu GPU / chưa kích hoạt…)
  validate_config(cfg)  kiểm tra cấu hình (KHÔNG in key ra log)
  estimate(job)         ước tính thời gian + chi phí (None = chưa có bảng giá)
  execute(job, ctx)     chạy job. Local: chạy trực tiếp. Cloud: submit -> poll progress -> download; hủy được.
Lỗi chuẩn hóa bằng ProviderError(code, retryable) để JobManager quyết định thử lại / báo người dùng.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field


class Cap:
    ANALYZE = "analyze"              # phân tích cảnh / thông số
    MIX = "audio_mix"               # trộn lồng tiếng + bản xem trước (Phase 3a)
    VISION = "vision_analyze"       # phân tích AI trên máy (Phase 2): người/vật thể/lời nói/chuyển động
    PREVIEW = "preview"              # tạo bản xem trước
    TTS = "tts"
    LIPSYNC = "lipsync"
    PRODUCT_REPLACE = "product_replace"
    FACE_REPLACE = "face_replace"
    CHARACTER_REPLACE = "character_replace"
    COMPOSE = "compose"


# job kind -> khả năng cần có
JOB_CAPS = {"analyze_basic": Cap.ANALYZE, "analyze_full": Cap.VISION, "dub_tts": Cap.TTS, "dub_mix": Cap.MIX, "preview_copy": Cap.PREVIEW, "mock_remake": Cap.PREVIEW,
            "dub": Cap.LIPSYNC, "voice_clone": Cap.TTS, "product_replace": Cap.PRODUCT_REPLACE,
            "character_replace": Cap.CHARACTER_REPLACE, "full_remake": Cap.COMPOSE}

ERROR_CODES = {
    "no_credit": "Hết tiền / hết hạn mức API",
    "timeout": "Quá thời gian chờ",
    "network": "Mất mạng / không kết nối được",
    "oom": "Không đủ bộ nhớ GPU (VRAM)",
    "no_gpu": "Không tìm thấy GPU NVIDIA",
    "disk_full": "Ổ đĩa không đủ chỗ trống",
    "invalid_input": "Dữ liệu đầu vào không hợp lệ",
    "not_enabled": "Provider chưa được kích hoạt",
    "cancelled": "Đã hủy",
    "interrupted": "Bị gián đoạn (ứng dụng đóng giữa chừng)",
    "internal": "Lỗi nội bộ",
}


class ProviderError(RuntimeError):
    def __init__(self, code: str, msg: str, retryable: bool | None = None):
        super().__init__(msg)
        self.code = code
        self.retryable = retryable if retryable is not None else code in ("timeout", "network", "interrupted")


@dataclass
class ProviderInfo:
    id: str
    name: str
    kind: str                       # "local" | "cloud"
    version: str
    capabilities: list[str]
    is_mock: bool = False           # kết quả giả lập, có nhãn MOCK, KHÔNG được coi là AI thật
    is_ai: bool = False             # có dùng mô hình AI thật không
    needs_gpu: bool = False
    vram_gb: float = 0.0
    paid: bool = False
    description: str = ""
    phase: int = 1                  # phase mà provider này thực sự hoạt động
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class JobContext:
    """Cầu nối provider <-> JobManager: báo tiến độ, kiểm tra hủy, thư mục ra, tài nguyên remake."""

    def __init__(self, data: dict, out_dir, report, cancelled, params: dict | None = None):
        self.data, self.out_dir, self._report, self._cancelled = data, out_dir, report, cancelled
        self.params = params or {}

    def report(self, progress: float, msg: str = "") -> None:
        self._report(max(0.0, min(1.0, float(progress))), msg)

    def check_cancel(self) -> None:
        if self._cancelled():
            raise ProviderError("cancelled", "Người dùng đã hủy")


class AIProviderAdapter(ABC):
    info: ProviderInfo

    def detect(self) -> dict:
        return {"available": True, "reason": ""}

    def validate_config(self, cfg: dict) -> list[str]:
        return []

    def wants_gpu(self, params: dict) -> bool:
        """Job có cần giữ khóa GPU không (mặc định theo info.needs_gpu)."""
        return self.info.needs_gpu

    def estimate(self, job: dict, data: dict) -> dict:
        dur = float(((data.get("source") or {}).get("check") or {}).get("info", {}).get("duration") or 0)
        return {"seconds": None, "cost_usd": None if self.info.paid else 0.0,
                "note": "chưa có bảng giá" if self.info.paid else "miễn phí (chạy trên máy)", "media_seconds": dur}

    @abstractmethod
    def execute(self, job: dict, ctx: JobContext) -> dict:
        """Trả về {'outputs': [{'path', 'kind', 'label'}], 'notes': str}."""
