"""Chạy TRONG môi trường VoxCPM2 (Python riêng của bộ tạo giọng): clone nối tiếp từ 1 câu mẫu.
Giữ model trong bộ nhớ giữa các câu. Mỗi dòng stdin 1 yêu cầu JSON
{"model_dir", "lora_dir"?, "text", "ref_wav", "ref_text", "seed", "out"} -> mỗi dòng stdout bắt đầu "@@" + JSON {"ok", "seconds"|"error"}."""
import json
import os
import sys
import traceback

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"


def reply(d: dict) -> None:
    sys.stdout.write("@@" + json.dumps(d, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    import numpy as np
    import soundfile as sf
    import torch
    from voxcpm import VoxCPM
    tts, loaded = None, None
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            key = (req["model_dir"], req.get("lora_dir"))
            if tts is None or loaded != key:
                tts = None
                torch.cuda.empty_cache()
                kw = {}
                if req.get("lora_dir"):                  # giọng đã train: LoRA (lora_config.json lưu cạnh trọng số)
                    from voxcpm.model.voxcpm2 import LoRAConfig
                    lc = json.loads(open(os.path.join(req["lora_dir"], "lora_config.json"), encoding="utf-8").read())
                    kw = {"lora_config": LoRAConfig(**lc["lora_config"]), "lora_weights_path": req["lora_dir"]}
                tts = VoxCPM.from_pretrained(req["model_dir"], load_denoiser=False, optimize=False, device="cuda",
                                             local_files_only=True, **kw)
                loaded = key
            rate = int(tts.tts_model.sample_rate)
            torch.manual_seed(int(req["seed"]))
            audio = np.asarray(tts.generate(text=req["text"], cfg_value=2.0, inference_timesteps=10,
                                            prompt_wav_path=req["ref_wav"], prompt_text=req["ref_text"]))
            if len(audio) < rate * 0.3 or not np.isfinite(audio).all():
                reply({"ok": False, "error": "Âm thanh tạo ra không hợp lệ (quá ngắn hoặc lỗi số)"})
                continue
            sf.write(req["out"], audio, rate, format="WAV", subtype="PCM_16")
            reply({"ok": True, "seconds": round(len(audio) / rate, 3)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            reply({"ok": False, "error": f"{type(e).__name__}: {e}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
