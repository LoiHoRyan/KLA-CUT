"""Hiệu ứng hạt/ánh sáng phủ lên video (nền trong suốt): lấp lánh, bụi sáng, bokeh, tia nắng,
cánh hoa, tuyết, mưa, confetti. Vẽ bằng numpy + Pillow, xuất .mov (PNG có kênh alpha)."""
from __future__ import annotations

import hashlib
import math
import subprocess
from pathlib import Path

import numpy as np

from .util import CREATE_NO_WINDOW, find_binary

KINDS = {
    "sparkle": "Lấp lánh 4 cánh nhấp nháy (sang, hợp trang sức/mỹ phẩm/sản phẩm mới)",
    "dust": "Bụi sáng li ti bay lên (ấm, hợp tự sự, hoài niệm)",
    "bokeh": "Đốm sáng tròn mờ trôi chậm (lãng mạn, đêm, quán cà phê)",
    "rays": "Tia nắng chiếu xiên đung đưa (bình minh, khám phá, thiên nhiên)",
    "petals": "Cánh hoa rơi xoay (lãng mạn, cưới, mùa xuân)",
    "snow": "Tuyết rơi (mùa đông, Noel)",
    "rain": "Mưa xiên (buồn, tâm trạng)",
    "confetti": "Giấy màu rơi (khai trương, sale, chúc mừng)",
    "lightleak": "Vệt sáng lóe ấm quét ngang (chuyển cảnh, 0.6-1.5 giây)",
}


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _frame_gen(kind: str, W: int, H: int, fps: int, n_frames: int, intensity: float, color: str | None,
               speed: float, seed: int):
    from PIL import Image, ImageDraw, ImageFilter
    R = np.random.default_rng(seed)
    k = max(0.2, min(3.0, intensity))
    sp = max(0.2, min(4.0, speed))
    if kind == "sparkle":
        n = int(28 * k)
        P = dict(x=R.random(n) * W, y=R.random(n) * H, s=R.uniform(6, 22, n) * W / 540, ph=R.random(n),
                 per=R.uniform(0.8, 2.2, n) / sp, vy=R.uniform(-6, -2, n) * W / 540 * sp)
        col = _hex(color or "#FFF6D8")
    elif kind == "dust":
        n = int(90 * k)
        P = dict(x=R.random(n) * W, y=R.random(n) * H, r=R.uniform(1, 3.5, n) * W / 540, a=R.uniform(80, 220, n),
                 vx=R.uniform(-8, 8, n) * sp, vy=R.uniform(-22, -6, n) * sp * W / 540, ph=R.random(n) * 6.28)
        col = _hex(color or "#FFE2A8")
    elif kind == "bokeh":
        n = int(16 * k)
        pal = [_hex(color)] if color else [(255, 214, 140), (255, 160, 200), (150, 200, 255), (255, 255, 255)]
        P = dict(x=R.random(n) * W, y=R.random(n) * H, r=R.uniform(18, 60, n) * W / 540, a=R.uniform(40, 110, n),
                 vx=R.uniform(-6, 6, n) * sp, vy=R.uniform(-10, -2, n) * sp, c=R.integers(0, len(pal), n), ph=R.random(n) * 6.28)
    elif kind == "rays":
        n = int(6 * k) + 2
        P = dict(ang=R.uniform(0.15, 1.2, n), w=R.uniform(0.03, 0.09, n), a=R.uniform(35, 85, n), ph=R.random(n) * 6.28)
        col = _hex(color or "#FFF0C0")
    elif kind == "petals":
        n = int(26 * k)
        pal = [_hex(color)] if color else [(255, 183, 197), (255, 205, 215), (250, 160, 185)]
        P = dict(x=R.random(n) * W, y=R.random(n) * H, s=R.uniform(7, 14, n) * W / 540, rot=R.random(n) * 360,
                 vr=R.uniform(-90, 90, n) * sp, vy=R.uniform(40, 90, n) * sp * W / 540, sw=R.uniform(10, 30, n),
                 ph=R.random(n) * 6.28, c=R.integers(0, len(pal), n))
    elif kind == "snow":
        n = int(120 * k)
        P = dict(x=R.random(n) * W, y=R.random(n) * H, r=R.uniform(1.2, 4.0, n) * W / 540, vy=R.uniform(25, 70, n) * sp * W / 540,
                 sw=R.uniform(5, 18, n), ph=R.random(n) * 6.28, a=R.uniform(150, 255, n))
    elif kind == "rain":
        n = int(140 * k)
        P = dict(x=R.random(n) * W * 1.3, y=R.random(n) * H, L=R.uniform(18, 40, n) * W / 540, v=R.uniform(700, 1100, n) * sp * W / 540,
                 a=R.uniform(70, 150, n))
        col = _hex(color or "#CFE6FF")
    elif kind == "lightleak":
        n = 5
        pal = [_hex(color)] if color else [(255, 140, 40), (255, 80, 120), (255, 210, 90), (255, 170, 200), (255, 255, 230)]
        P = dict(x0=R.uniform(-0.5, 0.1, n) * W, y=R.uniform(0.1, 0.9, n) * H, r=R.uniform(0.18, 0.4, n) * H,
                 vx=R.uniform(0.9, 1.6, n) * W, c=R.integers(0, len(pal), n))
    elif kind == "confetti":
        n = int(70 * k)
        pal = [(255, 64, 64), (255, 196, 0), (46, 204, 113), (52, 152, 219), (155, 89, 182), (255, 255, 255)]
        P = dict(x=R.random(n) * W, y=R.random(n) * H - H, s=R.uniform(6, 12, n) * W / 540, rot=R.random(n) * 360,
                 vr=R.uniform(-300, 300, n) * sp, vy=R.uniform(120, 260, n) * sp * W / 540, sw=R.uniform(10, 40, n),
                 ph=R.random(n) * 6.28, flip=R.uniform(3, 9, n), c=R.integers(0, len(pal), n))
    else:
        raise KeyError(f"Không có hiệu ứng '{kind}'. Có: {list(KINDS)}")

    for f in range(n_frames):
        t = f / fps
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if kind == "sparkle":
            glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            g = ImageDraw.Draw(glow)
            for i in range(len(P["x"])):
                b = max(0.0, math.sin(2 * math.pi * (t / P["per"][i] + P["ph"][i])))
                if b < 0.05:
                    continue
                x, y = P["x"][i], (P["y"][i] + P["vy"][i] * t) % H
                s = P["s"][i] * (0.4 + 0.6 * b)
                a = int(255 * b)
                th = max(1.0, s * 0.12)
                d.polygon([(x, y - s), (x + th, y - th), (x + s, y), (x + th, y + th), (x, y + s), (x - th, y + th),
                           (x - s, y), (x - th, y - th)], fill=col + (a,))
                g.ellipse([x - s * 0.7, y - s * 0.7, x + s * 0.7, y + s * 0.7], fill=col + (int(a * 0.5),))
            img = Image.alpha_composite(glow.filter(ImageFilter.GaussianBlur(4 * W / 540)), img)
        elif kind == "dust":
            for i in range(len(P["x"])):
                x = (P["x"][i] + P["vx"][i] * t + 6 * math.sin(t * 0.8 + P["ph"][i])) % W
                y = (P["y"][i] + P["vy"][i] * t) % H
                r = P["r"][i]
                a = int(P["a"][i] * (0.6 + 0.4 * math.sin(t * 2 + P["ph"][i])))
                d.ellipse([x - r, y - r, x + r, y + r], fill=col + (a,))
            img = Image.alpha_composite(img.filter(ImageFilter.GaussianBlur(1.6 * W / 540)), img)
        elif kind == "bokeh":
            for i in range(len(P["x"])):
                x = (P["x"][i] + P["vx"][i] * t) % W
                y = (P["y"][i] + P["vy"][i] * t) % H
                r = P["r"][i] * (0.9 + 0.1 * math.sin(t + P["ph"][i]))
                c = pal[P["c"][i]]
                d.ellipse([x - r, y - r, x + r, y + r], fill=c + (int(P["a"][i]),))
            img = img.filter(ImageFilter.GaussianBlur(5 * W / 540))
        elif kind == "rays":
            ox, oy = W * 0.92, -H * 0.08
            for i in range(len(P["ang"])):
                ang = P["ang"][i] + 0.04 * math.sin(t * 0.5 * sp + P["ph"][i]) + math.pi / 2
                w = P["w"][i]
                L = H * 1.6
                p1 = (ox + L * math.cos(ang - w), oy + L * math.sin(ang - w))
                p2 = (ox + L * math.cos(ang + w), oy + L * math.sin(ang + w))
                a = int(P["a"][i] * (0.75 + 0.25 * math.sin(t * 0.9 + P["ph"][i])))
                d.polygon([(ox, oy), p1, p2], fill=col + (a,))
            img = img.filter(ImageFilter.GaussianBlur(14 * W / 540))
            # tắt dần về phía xa nguồn sáng
            arr = np.asarray(img).astype(np.float32)
            yy, xx = np.mgrid[0:H, 0:W]
            fall = np.clip(1.2 - np.hypot(xx - ox, yy - oy) / (H * 1.25), 0, 1)
            arr[..., 3] *= fall
            img = Image.fromarray(arr.astype(np.uint8), "RGBA")
        elif kind == "petals":
            for i in range(len(P["x"])):
                y = (P["y"][i] + P["vy"][i] * t) % (H + 40) - 20
                x = (P["x"][i] + P["sw"][i] * math.sin(t * 1.3 + P["ph"][i])) % W
                s = P["s"][i]
                rot = math.radians(P["rot"][i] + P["vr"][i] * t)
                sq = abs(math.cos(t * 2 + P["ph"][i])) * 0.6 + 0.4
                pts = []
                for k2 in range(12):
                    a2 = 2 * math.pi * k2 / 12
                    px, py = s * math.cos(a2), s * 0.55 * sq * math.sin(a2)
                    pts.append((x + px * math.cos(rot) - py * math.sin(rot), y + px * math.sin(rot) + py * math.cos(rot)))
                d.polygon(pts, fill=pal[P["c"][i]] + (225,))
        elif kind == "snow":
            for i in range(len(P["x"])):
                y = (P["y"][i] + P["vy"][i] * t) % H
                x = (P["x"][i] + P["sw"][i] * math.sin(t + P["ph"][i])) % W
                r = P["r"][i]
                d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, int(P["a"][i])))
            img = Image.alpha_composite(img.filter(ImageFilter.GaussianBlur(1.2)), img)
        elif kind == "rain":
            dx = 0.22
            for i in range(len(P["x"])):
                y = (P["y"][i] + P["v"][i] * t) % (H + 60) - 30
                x = (P["x"][i] - dx * P["v"][i] * t) % (W * 1.3) - W * 0.15
                L = P["L"][i]
                d.line([(x, y), (x - dx * L, y + L)], fill=col + (int(P["a"][i]),), width=max(1, int(W / 540)))
        elif kind == "lightleak":
            T = n_frames / fps
            env = math.sin(math.pi * min(1.0, t / max(T, 1e-3))) ** 1.5 * min(1.0, intensity)
            for i in range(len(P["x0"])):
                x = P["x0"][i] + P["vx"][i] * (t / max(T, 1e-3))
                r = P["r"][i]
                d.ellipse([x - r, P["y"][i] - r * 0.7, x + r, P["y"][i] + r * 0.7], fill=pal[P["c"][i]] + (int(125 * env),))
            img = img.filter(ImageFilter.GaussianBlur(40 * W / 540))
        elif kind == "confetti":
            for i in range(len(P["x"])):
                y = (P["y"][i] + P["vy"][i] * t) % (H + 60) - 30
                x = (P["x"][i] + P["sw"][i] * math.sin(t * 2 + P["ph"][i])) % W
                s = P["s"][i]
                rot = math.radians(P["rot"][i] + P["vr"][i] * t)
                wv = s * abs(math.cos(t * P["flip"][i] + P["ph"][i])) + 1
                hv = s * 0.55
                pts = [(-wv, -hv), (wv, -hv), (wv, hv), (-wv, hv)]
                pts = [(x + px * math.cos(rot) - py * math.sin(rot), y + px * math.sin(rot) + py * math.cos(rot)) for px, py in pts]
                d.polygon(pts, fill=pal[P["c"][i]] + (240,))
        yield img.tobytes()


def render(kind: str, out: Path, W: int, H: int, fps: int, duration: float, intensity: float = 1.0,
           color: str | None = None, speed: float = 1.0, seed: int = 7) -> Path:
    """Vẽ ở nửa độ phân giải (hạt mềm, nhanh) rồi lưu .mov PNG có alpha."""
    div = 4 if kind in ("rays", "bokeh", "lightleak") else 2          # hiệu ứng mờ sẵn: vẽ nhỏ hơn cho nhẹ file
    w, h = max(2, W // div // 2 * 2), max(2, H // div // 2 * 2)
    n = max(1, int(round(duration * fps)))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [find_binary("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
           "-r", str(fps), "-i", "-", "-c:v", "png", "-pix_fmt", "rgba", str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    try:
        for fr in _frame_gen(kind, w, h, fps, n, intensity, color, speed, seed):
            p.stdin.write(fr)
        p.stdin.close()
    except BrokenPipeError:
        pass
    err = p.stderr.read().decode("utf-8", "replace")
    p.stderr.close()
    if p.wait() != 0:
        raise RuntimeError(f"Tạo hiệu ứng lỗi: {err[-500:]}")
    return out


def cache_name(kind, W, H, fps, duration, intensity, color, speed, seed) -> str:
    h = hashlib.md5(f"{kind}|{W}x{H}|{fps}|{duration:.2f}|{intensity}|{color}|{speed}|{seed}|v1".encode()).hexdigest()[:10]
    return f"fx_{kind}_{h}.mov"
