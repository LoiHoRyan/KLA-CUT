"""Phát hiện người / vật thể bằng YOLOX-s (ONNX, COCO 80 lớp) — GPU CUDA nếu có, không thì CPU.

Giới hạn trung thực: COCO chỉ có lớp chung ('bottle', 'cup', 'cell phone'…). KHÔNG nhận diện thương hiệu/SKU.
Sản phẩm cụ thể -> người dùng khoanh vùng thủ công (ROI) rồi bám theo bằng template matching.
"""
from __future__ import annotations

import time

import numpy as np

COCO = ["person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light",
        "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
        "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
        "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard",
        "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
        "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
        "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard", "cell phone",
        "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
        "hair drier", "toothbrush"]
COCO_VI = {"person": "người", "bottle": "chai", "cup": "cốc", "cell phone": "điện thoại", "handbag": "túi xách",
           "backpack": "ba lô", "laptop": "laptop", "book": "sách/hộp phẳng", "bowl": "bát", "vase": "lọ",
           "wine glass": "ly", "remote": "điều khiển", "scissors": "kéo", "teddy bear": "gấu bông",
           "toothbrush": "bàn chải", "hair drier": "máy sấy", "suitcase": "vali", "umbrella": "ô",
           "keyboard": "bàn phím", "mouse": "chuột", "clock": "đồng hồ", "sports ball": "bóng", "tie": "cà vạt"}
# vật thể cầm tay / bày bán được -> "ứng viên sản phẩm" (chỉ là lớp COCO chung)
PRODUCT_LIKE = {"bottle", "cup", "wine glass", "cell phone", "handbag", "backpack", "suitcase", "umbrella", "laptop",
                "book", "bowl", "vase", "remote", "scissors", "teddy bear", "toothbrush", "hair drier", "keyboard",
                "mouse", "clock", "sports ball", "tie", "banana", "apple", "orange", "donut", "cake", "sandwich",
                "spoon", "fork", "knife", "tv", "microwave", "toaster"}


def _letterbox(img: np.ndarray, size: int = 640) -> tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nh, nw = int(round(h * r)), int(round(w * r))
    if (nh, nw) != (h, w):
        from PIL import Image
        img = np.asarray(Image.fromarray(img).resize((nw, nh), Image.BILINEAR))
    pad = np.full((size, size, 3), 114, np.uint8)
    pad[:nh, :nw] = img
    return np.ascontiguousarray(pad.transpose(2, 0, 1)[None].astype(np.float32)), r


def _grids(size: int = 640, strides=(8, 16, 32)):
    gs, ss = [], []
    for s in strides:
        n = size // s
        yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        gs.append(np.stack((xv, yv), 2).reshape(-1, 2))
        ss.append(np.full((n * n, 1), s))
    return np.concatenate(gs, 0).astype(np.float32), np.concatenate(ss, 0).astype(np.float32)


def nms(boxes: np.ndarray, scores: np.ndarray, thr: float) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= thr]
    return keep


class Detector:
    """Một phiên ONNX cho cả lần phân tích. Giới hạn VRAM của ORT-CUDA (gpu_mem_limit) để không tranh GPU."""

    def __init__(self, model_path: str, prefer_gpu: bool = True, vram_limit_mb: int = 1536, size: int = 640):
        import onnxruntime as ort
        try:
            from ...transcribe import _add_nvidia_dll_dirs
            _add_nvidia_dll_dirs()
        except Exception:
            pass
        self.size, self.model_path = size, model_path
        so = ort.SessionOptions()
        so.log_severity_level = 3
        avail = ort.get_available_providers()
        provs: list = []
        if prefer_gpu and "CUDAExecutionProvider" in avail:
            provs.append(("CUDAExecutionProvider", {"device_id": 0, "gpu_mem_limit": int(vram_limit_mb) * 1024 * 1024,
                                                    "arena_extend_strategy": "kSameAsRequested",
                                                    "cudnn_conv_algo_search": "HEURISTIC"}))
        provs.append("CPUExecutionProvider")
        self.fallback_reason = ""
        try:
            self.sess = ort.InferenceSession(model_path, sess_options=so, providers=provs)
        except Exception as e:                       # thiếu cuDNN/cuBLAS… -> CPU
            self.fallback_reason = f"Không mở được CUDA ({str(e)[:160]}) -> chạy CPU"
            self.sess = ort.InferenceSession(model_path, sess_options=so, providers=["CPUExecutionProvider"])
        self.device = "cuda" if self.sess.get_providers()[0] == "CUDAExecutionProvider" else "cpu"
        if prefer_gpu and self.device == "cpu" and not self.fallback_reason:
            self.fallback_reason = ("onnxruntime trên máy không có CUDA" if "CUDAExecutionProvider" not in avail
                                    else "CUDA không khởi tạo được -> CPU")
        self.inp = self.sess.get_inputs()[0].name
        self.grids, self.strides = _grids(size)
        self.times: list[float] = []
        self._decoded = None

    def _run(self, x):
        return self.sess.run(None, {self.inp: x})[0][0]

    def __call__(self, bgr: np.ndarray, conf: float = 0.35, nms_thr: float = 0.45) -> list[dict]:
        """bgr: HxWx3 uint8. Trả về [{'cls','label','score','box':[x1,y1,x2,y2] (px của ảnh vào)}]."""
        x, r = _letterbox(bgr, self.size)
        t = time.perf_counter()
        try:
            out = self._run(x)
        except Exception as e:
            if self.device != "cuda":
                raise
            import onnxruntime as ort                 # lỗi CUDA lúc chạy thật (OOM…) -> chuyển CPU, ghi lý do
            self.fallback_reason = f"Lỗi CUDA khi chạy ({str(e)[:160]}) -> chuyển CPU"
            so = ort.SessionOptions()
            so.log_severity_level = 3
            self.sess = ort.InferenceSession(self.model_path, sess_options=so,
                                             providers=["CPUExecutionProvider"])
            self.device = "cpu"
            out = self._run(x)
        self.times.append(time.perf_counter() - t)
        if self._decoded is None:                     # mô hình xuất có/không giải mã lưới sẵn
            self._decoded = float(np.median(out[:, 2])) > 4.0
        if not self._decoded:
            out = out.copy()
            out[:, :2] = (out[:, :2] + self.grids) * self.strides
            out[:, 2:4] = np.exp(np.clip(out[:, 2:4], -10, 10)) * self.strides
        scores_all = out[:, 4:5] * out[:, 5:]
        cls = scores_all.argmax(1)
        sc = scores_all[np.arange(len(cls)), cls]
        m = sc >= conf
        if not m.any():
            return []
        b, sc, cls = out[m, :4], sc[m], cls[m]
        boxes = np.stack([b[:, 0] - b[:, 2] / 2, b[:, 1] - b[:, 3] / 2, b[:, 0] + b[:, 2] / 2, b[:, 1] + b[:, 3] / 2], 1) / r
        h, w = bgr.shape[:2]
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h)
        res = []
        for c in np.unique(cls):                      # NMS theo từng lớp
            idx = np.where(cls == c)[0]
            for k in nms(boxes[idx], sc[idx], nms_thr):
                i = idx[k]
                bb = boxes[i]
                if (bb[2] - bb[0]) < 4 or (bb[3] - bb[1]) < 4:
                    continue
                res.append({"cls": int(c), "label": COCO[int(c)], "score": round(float(sc[i]), 3),
                            "box": [round(float(v), 1) for v in bb]})
        res.sort(key=lambda d: -d["score"])
        return res

    def stats(self) -> dict:
        ts = self.times[1:] or self.times               # bỏ lần đầu (khởi động)
        return {"device": self.device, "frames": len(self.times),
                "ms_per_frame": round(1000 * float(np.mean(ts)), 1) if ts else None,
                "first_ms": round(1000 * self.times[0], 1) if self.times else None,
                "fallback_reason": self.fallback_reason}

    def close(self):
        self.sess = None
