"""Trộn âm thanh lồng tiếng + dựng bản xem trước (FFmpeg). Video gốc chỉ ĐỌC; hình được chép nguyên (-c:v copy).

- Tiếng gốc: giảm (duck) / tắt (mute) / giữ (keep) đúng ở các đoạn được lồng tiếng, có dốc 80 ms tránh tiếng "bụp".
  LƯU Ý: đây là giảm/tắt TOÀN BỘ tiếng gốc (giọng lẫn nhạc nền) trong đoạn đó — KHÔNG phải tách riêng giọng nói.
  Tách giọng khỏi nhạc cần mô hình riêng (chưa duyệt, chưa làm).
- Mỗi câu: co giãn không đổi cao độ (atempo) rồi đặt đúng thời điểm (adelay).
- Chuẩn hóa độ to -14 LUFS (mức phổ biến cho video mạng xã hội).
"""
from __future__ import annotations

from pathlib import Path

RAMP = 0.08
PAD_BEFORE, PAD_AFTER = 0.12, 0.20


def duck_regions(lines: list[dict], duration: float) -> list[tuple[float, float]]:
    rs = sorted((max(0.0, ln["start"] - PAD_BEFORE), min(duration, ln["end"] + PAD_AFTER))
                for ln in lines if ln.get("mode", "dub") == "dub")
    merged: list[list[float]] = []
    for a, b in rs:
        if merged and a <= merged[-1][1] + 2 * RAMP:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def gain_expr(regions: list[tuple[float, float]], gain: float) -> str:
    """Biểu thức volume FFmpeg: = gain trong vùng, = 1 ngoài vùng, dốc tuyến tính RAMP giây."""
    if not regions:
        return "1"
    g = f"{gain:.5f}"
    parts = [f"(1-(1-{g})*clip(min((t-{a - RAMP:.3f})/{RAMP},({b + RAMP:.3f}-t)/{RAMP}),0,1))" for a, b in regions]
    return "*".join(parts)


LOUD = "loudnorm=I=-14:TP=-1.5:LRA=11"


def build_filter(n_takes: int, placed: list[dict], regions, background: str, duck_db: float, has_audio: bool,
                 duration: float, voice_gain_db: float = 0.0, loudnorm: str = LOUD) -> tuple[str, str, str]:
    """-> (filter_complex, nhãn mix, nhãn giọng). Đầu vào 0 = video gốc, 1..n = bản giọng. [mix] có bản sao [mixw] cho file wav."""
    f = []
    if has_audio:
        base = "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
        if background != "keep":
            gain = 0.0 if background == "mute" else 10 ** (duck_db / 20)
            base += f",volume='{gain_expr(regions, gain)}':eval=frame"
        f.append(base + f",atrim=0:{duration:.3f}[bg]")
    else:
        f.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{duration:.3f}[bg]")
    labels = []
    for k, p in enumerate(placed, start=1):
        ms = int(round(p["place"] * 1000))
        f.append(f"[{k}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                 f"atempo={p['tempo']:.4f},volume={10 ** (voice_gain_db / 20):.4f},adelay={ms}:all=1[v{k}]")
        labels.append(f"[v{k}]")
    if labels:
        f.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,"
                 f"apad,atrim=0:{duration:.3f}[voice]")
        f.append("[voice]asplit=2[voice_a][voice_b]")
        f.append("[bg][voice_a]amix=inputs=2:normalize=0:duration=first,"
                 f"{loudnorm},aresample=48000,asplit=2[mix][mixw]")
        return ";".join(f), "[mix]", "[voice_b]"
    f.append(f"[bg]{loudnorm},aresample=48000,asplit=2[mix][mixw]")
    return ";".join(f), "[mix]", ""


def ffmpeg_args(src: str, takes: list[str], fc: str, mix: str, voice: str, out_dir: Path, ext: str) -> list[str]:
    args = ["-i", src]
    for t in takes:
        args += ["-i", t]
    args += ["-filter_complex", fc,
             "-map", "0:v:0", "-map", mix, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    if ext == ".mp4":
        args += ["-movflags", "+faststart"]
    args += [str(out_dir / f"dub_preview{ext}"), "-map", mix.replace("]", "w]"), "-c:a", "pcm_s16le",
             str(out_dir / "dub_mix.wav")]
    if voice:
        args += ["-map", voice, "-c:a", "pcm_s16le", str(out_dir / "dub_voice.wav")]
    return args


def measure_loudness(src: str, takes: list[str], fc_measure: str) -> dict:
    """Lượt 1 của chuẩn hóa độ to 2 lượt: chỉ xử lý âm thanh (không giải mã hình), đọc số đo loudnorm."""
    import json
    import re
    import subprocess
    from ...util import find_binary
    cmd = [find_binary("ffmpeg"), "-hide_banner", "-nostats", "-vn", "-i", src]
    for t in takes:
        cmd += ["-i", t]
    cmd += ["-filter_complex", fc_measure]
    for lab in ("[mix]", "[mixw]", "[voice_b]"):          # mọi đầu ra của đồ thị phải được dùng
        if lab in fc_measure:
            cmd += ["-map", lab, "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr)
    if p.returncode != 0 or not m:
        raise RuntimeError("Không đo được độ to: " + p.stderr[-400:])
    return json.loads(m.group(0))


def loudnorm_second_pass(meas: dict) -> str:
    return (f"{LOUD}:measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}"
            f":measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:linear=true")
