"""AI MC — worker chạy trong môi trường RIÊNG ~/.klacut/envs/aimc (PyTorch + Ditto). KLACUT gọi qua tiến trình con.

    python ditto_worker.py --selftest <model_dir>
    python ditto_worker.py <job.json>

job.json: {"model_dir", "image", "audio16k" (wav PCM16 mono 16 kHz), "out" (mp4 không tiếng), "cancel_file",
           "emo": 4, "sampling_timesteps": 50, "crop_scale": 2.3, "max_size": 1920}
In ra từng dòng "@@{json}": {"stage","progress","msg"} và dòng cuối {"ok": true|false, ...}.

Thay đổi so với mã gốc Ditto (Apache-2.0, antgroup/ditto-talkinghead) — CHỈ trong tiến trình này, không sửa file gốc:
  - KHÔNG dùng 2 model InsightFace (det_10g / 2d106det: cấm thương mại). Khung mặt ban đầu lấy từ MediaPipe
    FaceLandmarker (Apache-2.0, file face_landmarker.task của chính Ditto) -> 68 điểm chuẩn -> bước landmark203 của Ditto.
  - Hàm trộn ảnh Cython (cần trình biên dịch C) thay bằng bản numpy cùng công thức.
  - librosa chỉ dùng để đổi tần số mẫu; KLACUT luôn đưa âm thanh 16 kHz nên thay bằng scipy.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import types
import wave
from pathlib import Path


def emit(**k):
    print("@@" + json.dumps(k, ensure_ascii=False), flush=True)


# MediaPipe 478 -> 68 điểm kiểu dlib (cằm 17, mày 10, mũi 9, mắt 12, môi 20)
MP68 = [162, 234, 93, 58, 172, 136, 149, 148, 152, 377, 378, 365, 397, 288, 323, 454, 389,
        71, 63, 105, 66, 107, 336, 296, 334, 293, 301,
        168, 197, 5, 4, 75, 97, 2, 326, 305,
        33, 160, 158, 133, 153, 144, 362, 385, 387, 263, 373, 380,
        61, 39, 37, 0, 267, 269, 291, 405, 314, 17, 84, 181, 78, 82, 13, 312, 308, 317, 14, 87]


class Cancelled(Exception):
    pass


def setup_paths(model_dir: Path):
    src = next((p for p in (model_dir / "src").iterdir() if (p / "stream_pipeline_offline.py").exists()), None)
    if src is None:
        raise RuntimeError(f"Không thấy mã nguồn Ditto trong {model_dir / 'src'}")
    ck = model_dir / "checkpoints"
    return src, ck / "ditto_pytorch", ck / "ditto_cfg" / "v0.4_hubert_cfg_pytorch.pkl", \
        ck / "ditto_pytorch" / "aux_models" / "face_landmarker.task"


def install_shims(task_path: Path):
    import numpy as np

    # 1) librosa (chỉ resample)
    lib = types.ModuleType("librosa")

    def resample(y, orig_sr, target_sr):
        from scipy.signal import resample_poly
        g = math.gcd(int(orig_sr), int(target_sr))
        return resample_poly(y, int(target_sr) // g, int(orig_sr) // g).astype(np.float32)
    lib.resample = resample
    sys.modules["librosa"] = lib

    # 3) InsightFace -> lớp rỗng (không nạp file model nào)
    # (đăng ký TRƯỚC khi gói core.aux_models.modules được nạp: __init__ của gói import 2 module này;
    #  landmark106 còn cần scikit-image — không cài vì không dùng)
    for name, cls in (("core.aux_models.insightface_det", "InsightFaceDet"),
                      ("core.aux_models.insightface_landmark106", "Landmark106"),
                      ("core.aux_models.modules.retinaface", "RetinaFace"),
                      ("core.aux_models.modules.landmark106", "Landmark106")):
        m = types.ModuleType(name)

        class _Off:
            def __init__(self, *a, **k):
                pass

            def __call__(self, *a, **k):
                raise RuntimeError("InsightFace đã bị tắt trong KLACUT (dùng MediaPipe)")
        setattr(m, cls, _Off)
        sys.modules[name] = m

    # 2) trộn ảnh (thay Cython)
    import core.utils  # noqa: F401  (gói cha)
    blend = types.ModuleType("core.utils.blend")

    def blend_images_cy(mask, fg, bg, out):
        m = mask[..., None].astype(np.float32)
        np.copyto(out, np.clip(m * fg.astype(np.float32) + (1.0 - m) * bg.astype(np.float32), 0, 255).astype(np.uint8))
    blend.blend_images_cy = blend_images_cy
    sys.modules["core.utils.blend"] = blend

    # 4) khung mặt ban đầu bằng MediaPipe
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    det = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(task_path)), num_faces=1))

    def face68(img):
        res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(img)))
        if not res.face_landmarks:
            return None
        h, w = img.shape[:2]
        pts = np.array([[p.x * w, p.y * h] for p in res.face_landmarks[0]], np.float32)
        return pts[MP68]

    from core.atomic_components import source2info as S2I
    orig = S2I.Source2Info._crop

    def _crop(self, img, last_lmk=None, **kw):
        if last_lmk is None:
            last_lmk = face68(img)
            if last_lmk is None:
                raise RuntimeError("NO_FACE: Không tìm thấy khuôn mặt trong ảnh nhân vật")
        return orig(self, img, last_lmk=last_lmk, **kw)
    S2I.Source2Info._crop = _crop
    return face68


def load_sdk(model_dir: Path):
    src, data_root, cfg, task = setup_paths(model_dir)
    sys.path.insert(0, str(src))
    os.chdir(src)
    import numpy as np  # noqa: F401
    import torch
    if torch.cuda.is_available():
        torch.zeros(1, device="cuda")            # nạp sẵn CUDA/cuDNN của torch cho onnxruntime dùng chung
    try:
        os.add_dll_directory(str(Path(torch.__file__).parent / "lib"))
    except Exception:
        pass
    try:
        import onnxruntime as ort
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
    except Exception as e:
        emit(stage="warn", msg=f"onnxruntime preload: {e}")
    face68 = install_shims(task)
    from stream_pipeline_offline import StreamSDK
    t = time.time()
    sdk = StreamSDK(str(cfg), str(data_root))
    info = {"load_s": round(time.time() - t, 1), "torch": torch.__version__, "cuda": torch.cuda.is_available(),
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "",
            "vram_alloc_mb": round(torch.cuda.memory_allocated() / 2**20) if torch.cuda.is_available() else 0}
    try:
        import onnxruntime as ort
        info["ort_providers"] = sdk.wav2feat.w2f.hubert.model.session.get_providers()
        info["ort_version"] = ort.__version__
    except Exception as e:
        info["ort_providers"] = f"? {e}"
    return sdk, info, face68


def read_wav16k(path: str):
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise RuntimeError("Âm thanh cho Ditto phải là WAV PCM16 mono 16 kHz")
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, np.int16).astype(np.float32) / 32768.0


def render(job: dict) -> dict:
    import numpy as np
    import torch
    t0 = time.time()
    cancel = Path(job["cancel_file"]) if job.get("cancel_file") else None

    def check_cancel():
        if cancel and cancel.exists():
            raise Cancelled()

    emit(stage="load", progress=0.02, msg="Nạp model Ditto…")
    sdk, info, _ = load_sdk(Path(job["model_dir"]))
    check_cancel()
    audio = read_wav16k(job["audio16k"])
    num_f = math.ceil(len(audio) / 16000 * 25)
    setup_kwargs = {"emo": int(job.get("emo", 4)), "sampling_timesteps": int(job.get("sampling_timesteps", 50)),
                    "crop_scale": float(job.get("crop_scale", 2.3)), "max_size": int(job.get("max_size", 1920))}
    emit(stage="face", progress=0.05, msg="Nhận diện khuôn mặt, chuẩn bị nhân vật…")
    out = job["out"]
    sdk.setup(job["image"], out, **setup_kwargs)
    sdk.setup_Nd(N_d=num_f, fade_in=-1, fade_out=-1, ctrl_info={})

    # tiến độ: âm thanh (HuBERT) 5–15 %, chuyển động (LMDM) 15–35 %, dựng khung hình 35–98 %
    w = sdk.wav2feat.w2f
    n_chunks = max(1, math.ceil(num_f / 5))
    orig_call = type(w).__call__
    cnt = {"h": 0, "d": 0, "f": 0}

    def hub_call(self, *a, **k):
        check_cancel()
        cnt["h"] += 1
        if cnt["h"] % 20 == 0:
            emit(stage="audio", progress=0.05 + 0.10 * min(1, cnt["h"] / n_chunks), msg="Đọc âm thanh (HuBERT)…")
        return orig_call(self, *a, **k)
    type(w).__call__ = hub_call

    a2m = sdk.audio2motion
    n_win = max(1, math.ceil(num_f / max(1, a2m.valid_clip_len)))
    a2m_call = type(a2m).__call__

    def lmdm_call(self, *a, **k):
        if cancel and cancel.exists():
            sdk.stop_event.set()
            raise Cancelled()
        cnt["d"] += 1
        emit(stage="motion", progress=0.15 + 0.20 * min(1, cnt["d"] / n_win), msg="Tạo chuyển động mặt & môi…")
        return a2m_call(self, *a, **k)
    type(a2m).__call__ = lmdm_call

    real_writer = sdk.writer
    peak = {"vram": 0}

    class Writer:
        def __call__(self, img, fmt="bgr"):
            if cancel and cancel.exists():
                sdk.stop_event.set()
                raise Cancelled()
            real_writer(img, fmt=fmt)
            cnt["f"] += 1
            if cnt["f"] % 25 == 0 or cnt["f"] == num_f:
                if torch.cuda.is_available():
                    peak["vram"] = max(peak["vram"], torch.cuda.max_memory_allocated() / 2**20)
                emit(stage="frames", progress=0.35 + 0.63 * min(1, cnt["f"] / num_f),
                     msg=f"Dựng khung hình {cnt['f']}/{num_f}")

        def close(self):
            real_writer.close()
    sdk.writer = Writer()

    t1 = time.time()
    feat = sdk.wav2feat.wav2feat(audio)
    check_cancel()
    sdk.audio2motion_queue.put(feat)
    try:
        sdk.close()
    except Cancelled:
        raise
    if isinstance(sdk.worker_exception, Cancelled) or (cancel and cancel.exists()):
        raise Cancelled()
    if cnt["f"] < num_f:
        raise RuntimeError(f"Ditto chỉ dựng {cnt['f']}/{num_f} khung hình")
    tmp = Path(sdk.tmp_output_path)
    tmp.replace(out)
    dur = len(audio) / 16000
    sec = time.time() - t1
    return {"ok": True, "out": out, "frames": cnt["f"], "fps": 25, "audio_s": round(dur, 3), "render_s": round(sec, 1),
            "rtf": round(sec / max(dur, 1e-3), 2), "total_s": round(time.time() - t0, 1), "load": info,
            "vram_peak_torch_mb": round(peak["vram"]), "settings": setup_kwargs,
            "vram_total_used_mb": _smi_used()}


def _smi_used():
    try:
        import subprocess
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return ""


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        try:
            sdk, info, face68 = load_sdk(Path(sys.argv[2]))
            import numpy as np
            info["face_check_blank"] = face68(np.zeros((256, 256, 3), np.uint8)) is None
            info["insightface_files_present"] = [p.name for p in (Path(sys.argv[2]) / "checkpoints").rglob("*")
                                                 if p.name in ("det_10g.onnx", "2d106det.onnx")]
            emit(ok=True, **info)
            return 0
        except Exception as e:
            import traceback
            traceback.print_exc()
            emit(ok=False, error=f"{type(e).__name__}: {e}")
            return 1
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        emit(**render(job))
        return 0
    except Cancelled:
        emit(ok=False, cancelled=True, error="Đã hủy")
        return 3
    except Exception as e:
        import traceback
        traceback.print_exc()
        msg = f"{type(e).__name__}: {e}"
        emit(ok=False, error=msg, no_face="NO_FACE" in msg)
        return 1


if __name__ == "__main__":
    sys.exit(main())
