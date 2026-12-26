"""VoxCPM2 LoRA fine-tune — KLACUT "Train giọng nâng cao" (chép từ gói TTS_V2_VOXCPM2 ft/zt_train.py, thêm nút Dừng).
Dừng: tạo file <out_dir>/STOP -> lưu latest sau bước hiện tại rồi thoát (chạy lại = tiếp tục).

Gốc: VoxCPM2 LoRA fine-tune (may phu). Dung .venv + model VoxCPM2 da cai, KHONG sua model goc.

Bam theo scripts/train_voxcpm_finetune.py cua repo VoxCPM tag 2.0.3 (cung ma nguon voi goi voxcpm 2.0.3 da cai —
da so SHA-256 tung file .py), nhung KHONG can argbind / datasets / tensorboardX:
  - model: VoxCPM2Model.from_local(training=True, lora_config) -> chi tham so LoRA duoc hoc, VAE dong bang;
  - du lieu: manifest jsonl (audio 48 kHz, text) -> librosa nap 16 kHz (nhu duong inference), token hoa bang tokenizer
    cua model; dong goi bang AudioFeatureProcessingPacker cua goi voxcpm (nap thang file packers.py);
  - vong lap: AdamW, cosine + warmup (transformers), autocast bf16, GradScaler, cat gradient, tich luy gradient,
    loss = loss/diff + loss/stop (nhu cau hinh chinh thuc).
Them cho an toan: kiem NaN/Inf, danh gia validation co dinh seed, early stopping, checkpoint + resume (lora weights,
optimizer, scheduler, buoc, best, RNG), log tung buoc (loss, lr, grad_norm, VRAM, RAM, thoi gian).
Cach dung:  python zt_train.py <config.json> [--smoke]
  --smoke: nap model + 2 micro-step forward/backward + 1 buoc optimizer tren GPU, do VRAM, KHONG luu checkpoint."""
import ctypes
import importlib.util
import json
import math
import os
import random
import shutil
import sys
import time
import traceback
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
GB = 1024 ** 3


class PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


K32, PSAPI = ctypes.windll.kernel32, ctypes.windll.psapi
K32.GetCurrentProcess.restype = ctypes.c_void_p
PSAPI.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
PSAPI.GetProcessMemoryInfo.restype = ctypes.c_int


def ram() -> dict:
    c = PMC()
    c.cb = ctypes.sizeof(PMC)
    if not PSAPI.GetProcessMemoryInfo(K32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise OSError(f"GetProcessMemoryInfo loi {K32.GetLastError()}")
    return {"ws_gb": round(c.WorkingSetSize / GB, 2), "peak_ws_gb": round(c.PeakWorkingSetSize / GB, 2)}


def log_line(path: Path, rec: dict):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_packers():
    import voxcpm
    p = Path(voxcpm.__file__).parent / "training" / "packers.py"
    spec = importlib.util.spec_from_file_location("zt_voxcpm_packers", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.AudioFeatureProcessingPacker


def main():
    import numpy as np
    import torch

    cfg_path = Path(sys.argv[1]).resolve()
    smoke = "--smoke" in sys.argv
    C = json.loads(cfg_path.read_text(encoding="utf-8"))
    base = cfg_path.parent
    pkg = (base / C["package_dir"]).resolve()
    out = (base / C["out_dir"]).resolve() if not smoke else (base / C["out_dir"]).resolve().with_name("smoke_run")
    out.mkdir(parents=True, exist_ok=True)
    LOG = out / "train_log.jsonl"
    seed = int(C["seed"])
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)

    import librosa
    from transformers import get_cosine_schedule_with_warmup
    from safetensors.torch import save_file, load_file
    from voxcpm.model.voxcpm2 import VoxCPM2Model, LoRAConfig

    model_dir = pkg / "model" / "VoxCPM2"
    t0 = time.time()
    lcfg = LoRAConfig(**C["lora"])
    model = VoxCPM2Model.from_local(str(model_dir), optimize=False, training=True, lora_config=lcfg)
    tok = model.text_tokenizer
    if model.audio_vae.sample_rate != C["sample_rate"]:
        raise RuntimeError(f"sample_rate {C['sample_rate']} != AudioVAE {model.audio_vae.sample_rate}")
    fps = model.audio_vae.sample_rate / model.audio_vae.hop_length
    patch = model.config.patch_size

    def load_split(name):
        rows = [json.loads(l) for l in (pkg / C[name]).read_text(encoding="utf-8").splitlines() if l.strip()]
        items, dropped = [], []
        for r in rows:
            wav, _ = librosa.load(str(pkg / r["audio"]), sr=C["sample_rate"], mono=True)
            ids = tok(r["text"])
            est = len(ids) + math.ceil(math.ceil(len(wav) / C["sample_rate"] * fps) / patch) + 2
            if est > C["max_sample_tokens"]:
                dropped.append(r["id"])
                continue
            items.append({"id": r["id"], "text_ids": ids, "audio": wav.astype(np.float32), "est_tokens": est})
        return items, dropped

    train, drop_t = load_split("train_manifest")
    val, drop_v = load_split("val_manifest")
    if smoke:
        train, val = train[:4], val[:2]
    Packer = load_packers()
    device = torch.device("cuda")
    packer = Packer(dataset_cnt=1, max_len=model.config.max_length, patch_size=patch, feat_dim=model.config.feat_dim,
                    audio_vae=model.audio_vae.to(device))
    audio_vae = model.audio_vae
    del model.audio_vae
    fd = C.get("frozen_dtype", "float32")
    if fd == "bfloat16":                                     # trong so goc dong bang -> bf16 (nhu inference); LoRA giu fp32
        for n, prm in model.named_parameters():
            if not prm.requires_grad:
                prm.data = prm.data.to(torch.bfloat16)
    model = model.to(device)
    model.train()
    load_s = round(time.time() - t0, 1)
    trainable = [p for p in model.parameters() if p.requires_grad]
    n_train_params = sum(p.numel() for p in trainable)
    n_all = sum(p.numel() for p in model.parameters())
    if not trainable or any("lora" not in n for n, p in model.named_parameters() if p.requires_grad):
        raise RuntimeError("Tham so duoc hoc khong phai chi LoRA — dung")

    def collate(batch):
        def pad(seqs, v):
            m = max(s.shape[0] for s in seqs)
            return torch.stack([torch.nn.functional.pad(s, (0, m - s.shape[0]), value=v) for s in seqs])
        text = pad([torch.tensor(b["text_ids"], dtype=torch.int32) for b in batch], -100)
        audio = pad([torch.tensor(b["audio"], dtype=torch.float32) for b in batch], -100.0)
        return packer(audio_tokens=audio.to(device), text_tokens=text.to(device),
                      task_ids=torch.ones(text.size(0), dtype=torch.int32, device=device),
                      dataset_ids=torch.zeros(text.size(0), dtype=torch.int32, device=device),
                      is_prompts=[False] * len(batch), ref_audio_tokens=None)

    bs, accum, epochs = int(C["batch_size"]), int(C["grad_accum_steps"]), float(C["epochs"])
    order_rng = random.Random(seed)
    per_step = bs * accum
    if C.get("max_steps"):                                   # KLACUT: số bước cố định (mặc định 120 như Ken LoRA 120)
        epochs = max(epochs, int(C["max_steps"]) * per_step / max(1, len(train)))
    order = []
    for _ in range(math.ceil(epochs)):
        ix = list(range(len(train)))
        order_rng.shuffle(ix)
        order += ix
    per_step = bs * accum
    max_steps = (int(C["max_steps"]) if C.get("max_steps") else int(len(train) * epochs) // per_step) if not smoke else 1
    steps_per_epoch = len(train) / per_step
    lambdas = C["lambdas"]
    opt = torch.optim.AdamW(trainable, lr=C["learning_rate"], weight_decay=C["weight_decay"])
    warm = max(1, int(round(max_steps * C["warmup_ratio"])))
    sched = get_cosine_schedule_with_warmup(opt, num_warmup_steps=warm, num_training_steps=max_steps)
    scaler = torch.amp.GradScaler("cuda")
    val_every = max(1, int(round(steps_per_epoch * C["val_every_epochs"])))
    st = {"step": 0, "best_val": None, "best_step": None, "bad_vals": 0, "history": [], "stopped": None}
    latest = out / "latest"
    if latest.exists() and not smoke:                        # resume
        sd = load_file(str(latest / "lora_weights.safetensors"))
        miss = model.load_state_dict(sd, strict=False)
        if miss.unexpected_keys:
            raise RuntimeError(f"resume: khoa la {miss.unexpected_keys[:3]}")
        opt.load_state_dict(torch.load(latest / "optimizer.pth", map_location="cpu", weights_only=True))
        sched.load_state_dict(torch.load(latest / "scheduler.pth", map_location="cpu", weights_only=False))
        st = json.loads((latest / "zt_state.json").read_text(encoding="utf-8"))
        rng = torch.load(latest / "rng.pth", map_location="cpu", weights_only=False)
        torch.set_rng_state(rng["torch"])
        torch.cuda.set_rng_state(rng["cuda"])
        print(f"Tiep tuc tu buoc {st['step']}", flush=True)

    def lora_state():
        return {k: v.detach().to("cpu").contiguous() for k, v in model.state_dict().items() if "lora_" in k}

    def save(tag):
        d = out / tag
        tmp = out / (tag + ".tmp")
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        save_file(lora_state(), str(tmp / "lora_weights.safetensors"))
        (tmp / "lora_config.json").write_text(json.dumps(
            {"base_model": str(model_dir), "lora_config": lcfg.model_dump()}, indent=2), encoding="utf-8")
        torch.save(opt.state_dict(), tmp / "optimizer.pth")
        torch.save(sched.state_dict(), tmp / "scheduler.pth")
        torch.save({"torch": torch.get_rng_state(), "cuda": torch.cuda.get_rng_state()}, tmp / "rng.pth")
        (tmp / "zt_state.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        if d.exists():
            shutil.rmtree(d)
        tmp.rename(d)

    def run_val():
        model.eval()
        cpu_rng, cuda_rng = torch.get_rng_state(), torch.cuda.get_rng_state()
        torch.manual_seed(1234)                              # cung nhieu/thoi diem flow-matching moi lan -> so duoc
        torch.cuda.manual_seed_all(1234)
        tot, sub = [], {}
        with torch.no_grad():
            for i in range(0, len(val), bs):
                p = collate(val[i:i + bs])
                with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                    o = model(p["text_tokens"], p["text_mask"], p["audio_feats"], p["audio_mask"], p["loss_mask"],
                              p["position_ids"], p["labels"], progress=0.0, sample_generate=False)
                t = 0.0
                for k, v in o.items():
                    if k.startswith("loss/"):
                        t = t + lambdas.get(k, 1.0) * v.float()
                        sub.setdefault(k, []).append(float(v.detach()))
                tot.append(float(t))
        torch.set_rng_state(cpu_rng)
        torch.cuda.set_rng_state(cuda_rng)
        model.train()
        return sum(tot) / len(tot), {k: sum(v) / len(v) for k, v in sub.items()}

    info = {"event": "start", "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "smoke": smoke, "load_s": load_s,
            "train_n": len(train), "val_n": len(val), "dropped_train": drop_t, "dropped_val": drop_v,
            "max_est_tokens": max([x["est_tokens"] for x in train + val]), "trainable_params": n_train_params,
            "all_params": n_all, "max_steps": max_steps, "steps_per_epoch": round(steps_per_epoch, 2),
            "warmup_steps": warm, "val_every": val_every, "frozen_dtype": fd, "config": C, "ram": ram(),
            "vram_after_load_gb": round(torch.cuda.memory_allocated() / GB, 2)}
    log_line(LOG, info)
    print(json.dumps({k: info[k] for k in info if k != "config"}, ensure_ascii=False), flush=True)
    if st["step"] == 0 and not smoke:
        v, vs = run_val()
        st["history"].append({"step": 0, "val": round(v, 5), **{k: round(x, 5) for k, x in vs.items()}})
        log_line(LOG, {"event": "val", "step": 0, "val": v, **vs})
        print(f"val buoc 0 (goc, chua hoc): {v:.4f} {vs}", flush=True)
    torch.cuda.reset_peak_memory_stats()
    t_train = time.time()
    user_stop = False
    stop_file = out / "STOP"
    stop_file.unlink(missing_ok=True)
    while st["step"] < max_steps and not st.get("stopped"):
        if stop_file.exists():
            user_stop = True
            stop_file.unlink(missing_ok=True)
            print("NGUOI DUNG DUNG - luu latest", flush=True)
            break
        step = st["step"]
        ts = time.time()
        opt.zero_grad(set_to_none=True)
        losses = {}
        for m in range(accum):
            k0 = (step * accum + m) * bs
            batch = [train[order[(k0 + j) % len(order)]] for j in range(bs)]
            p = collate(batch)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                o = model(p["text_tokens"], p["text_mask"], p["audio_feats"], p["audio_mask"], p["loss_mask"],
                          p["position_ids"], p["labels"], progress=step / max(1, max_steps))
            tot = 0.0
            for k, v in o.items():
                if k.startswith("loss/"):
                    tot = tot + v * lambdas.get(k, 1.0) / accum
                    losses.setdefault(k, []).append(float(v.detach()))
            if not torch.isfinite(tot):
                st["stopped"] = f"NaN/Inf loss o buoc {step} micro {m}"
                break
            scaler.scale(tot).backward()
        if st.get("stopped"):
            break
        scaler.unscale_(opt)
        gn = torch.nn.utils.clip_grad_norm_(trainable, max_norm=C["max_grad_norm"])
        if not torch.isfinite(gn):
            st["stopped"] = f"grad_norm NaN/Inf o buoc {step}"
            break
        scaler.step(opt)
        scaler.update()
        sched.step()
        st["step"] = step + 1
        rec = {"event": "train", "step": st["step"], "epoch": round(st["step"] / steps_per_epoch, 3),
               "lr": opt.param_groups[0]["lr"], "grad_norm": round(float(gn), 4),
               **{k: round(sum(v) / len(v), 5) for k, v in losses.items()}, "step_s": round(time.time() - ts, 2),
               "vram_peak_alloc_gb": round(torch.cuda.max_memory_allocated() / GB, 2),
               "vram_peak_reserved_gb": round(torch.cuda.max_memory_reserved() / GB, 2), **ram()}
        log_line(LOG, rec)
        print(json.dumps(rec, ensure_ascii=False), flush=True)
        if smoke:
            break
        if st["step"] % val_every == 0 or st["step"] == max_steps:
            v, vs = run_val()
            h = {"step": st["step"], "epoch": rec["epoch"], "val": round(v, 5), **{k: round(x, 5) for k, x in vs.items()}}
            st["history"].append(h)
            improved = st["best_val"] is None or v < st["best_val"] - C["early_stop_min_delta"]
            if improved:
                st["best_val"], st["best_step"], st["bad_vals"] = v, st["step"], 0
            else:
                st["bad_vals"] += 1
            log_line(LOG, {"event": "val", **h, "best_step": st["best_step"], "bad_vals": st["bad_vals"]})
            print(f"VAL buoc {st['step']}: {v:.4f} (tot nhat {st['best_val']:.4f} @ {st['best_step']}, "
                  f"khong cai thien {st['bad_vals']})", flush=True)
            save(f"step_{st['step']:05d}")
            if improved:
                save("best")
            if st["bad_vals"] >= C["early_stop_patience"]:
                st["stopped"] = f"early stopping: {st['bad_vals']} lan validation khong cai thien"
            save("latest")
    st["train_s_this_run"] = round(time.time() - t_train, 1)
    end = {"event": "end", "user_stop": user_stop, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "step": st["step"], "max_steps": max_steps,
           "stopped": st.get("stopped"), "best_step": st["best_step"], "best_val": st["best_val"],
           "train_s_this_run": st["train_s_this_run"],
           "vram_peak_alloc_gb": round(torch.cuda.max_memory_allocated() / GB, 2),
           "vram_peak_reserved_gb": round(torch.cuda.max_memory_reserved() / GB, 2), "ram": ram()}
    log_line(LOG, end)
    if not smoke:
        save("latest")
    print(json.dumps(end, ensure_ascii=False), flush=True)
    bad = st.get("stopped") and st["stopped"].startswith(("NaN", "grad_norm"))
    print("TRAIN: LOI - " + st["stopped"] if bad else ("SMOKE: DAT" if smoke else "TRAIN: XONG"))
    return 2 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        traceback.print_exc()
        print(f"TRAIN: LOI - {type(e).__name__}: {e}" + (" (OOM)" if "out of memory" in str(e).lower() else ""))
        sys.exit(2)
