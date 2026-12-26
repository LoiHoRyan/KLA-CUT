"""Lệnh AI MC – Đồng bộ khẩu hình. Module độc lập: dữ liệu ở <dự án>/aimc/, chỉ lệnh 'aimc_to_timeline' sửa
project.json (qua Session.execute nên Hoàn tác / Làm lại được). Không đụng tới AI Remake, Voice, Media Hunter."""
from __future__ import annotations

from pathlib import Path

from . import project as P
from .commands import N, S, Ctx, _add_clip, command
from .aimc import env as E
from .aimc.store import AimcStore

EPS = 1e-3


def _free(track: dict, a: float, b: float) -> bool:
    return all(P.clip_end(c) <= a + EPS or c["start"] >= b - EPS for c in track["clips"])


@command("aimc_status", "AI MC: tình trạng model, cấu hình hiện tại và lịch sử render của dự án.", {}, [], "query")
def aimc_status(ctx: Ctx):
    st = AimcStore(ctx.sess.dir).load()
    return {"engine": E.status(), "settings": st["settings"], "audio": st.get("audio"),
            "character": st.get("character"), "background": st.get("background"),
            "renders": AimcStore(ctx.sess.dir).renders()}


@command("aimc_to_timeline",
         "AI MC: đưa video AI MC đã render vào timeline tại vị trí 'start' (giây). Chọn track video đầu tiên còn trống "
         "đúng khoảng đó; nếu không có thì tạo track video mới phía trên. Không ghi đè clip có sẵn, âm thanh đi theo clip "
         "(không tạo thêm lớp âm thanh). Hoàn tác được.",
         {"path": S("file MP4 AI MC"), "start": N("vị trí trên timeline (giây), mặc định 0"), "name": S("tên clip")},
         ["path"])
def aimc_to_timeline(ctx: Ctx, path, start=0.0, name=""):
    from .commands_vlog import _import_path
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Không thấy video: {p}")
    start = max(0.0, float(start or 0.0))
    mid = _import_path(ctx, p)
    m = ctx.p["media"][mid]
    label = name or f"AI MC {p.stem.replace('AI_MC_', '')}"
    if m.get("name", "").startswith("AI_MC_") or not m.get("name"):
        m["name"] = label
    end = start + float(m["duration"])
    vids = [t for t in ctx.p["tracks"] if t["kind"] == "video"]
    tr = next((t for t in vids if not t.get("locked") and _free(t, start, end)), None)
    created = False
    if tr is None:
        n = len(vids) + 1
        tid = f"V{n}"
        while any(t["id"] == tid for t in ctx.p["tracks"]):
            n += 1
            tid = f"V{n}"
        idx = max(i for i, t in enumerate(ctx.p["tracks"]) if t["kind"] == "video")
        tr = {"id": tid, "kind": "video", "name": "AI MC", "clips": []}
        ctx.p["tracks"].insert(idx + 1, tr)
        created = True
    is_main = tr is vids[0] if vids else True
    # Âm thanh gốc nằm trong clip -> giữ tiếng (mute=False), vai trò 'voice' để nhạc nền tự hạ khi MC nói.
    c = _add_clip(ctx, mid, track=tr["id"], start=start, name=label, mute=False, role="voice",
                  fit="cover" if is_main else "contain")
    ctx.label = f"Đưa {label} vào timeline ({tr['id']} @ {start:.2f}s)"
    return {"media": mid, "track": tr["id"], "track_created": created, "clip": c["id"], "start": round(start, 3),
            "end": round(end, 3)}
