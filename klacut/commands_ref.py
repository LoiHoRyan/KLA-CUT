"""Lệnh VIDEO THAM CHIẾU + BẢNG PROMPT: lấy mẫu -> AI phân tích -> người dùng sửa bảng -> dựng theo bảng (nhiều lần)."""
from __future__ import annotations

import json
from pathlib import Path

from . import project as P
from . import reference as R
from . import style as ST
from .commands import A, B, N, O, S, Ctx, _r, command

AGENT_RULES = """QUY TẮC:
- Phần cơ bản ĐÃ LÀM xong (cắt, phụ đề, nhạc, chuyển cảnh, SFX ở chỗ nối). KHÔNG xóa/cắt clip trên V1, KHÔNG đổi phụ đề,
  nhạc, chuyển cảnh. KHÔNG gọi export, style_apply, reference_*.
- Việc của bạn: thêm CHỮ / ĐỒ HỌA / HIỆU ỨNG theo mục "Chữ & motion graphics", "Hiệu ứng" và "Cấu trúc cảnh":
  ánh xạ các vai trò cảnh (hook, vấn đề, ý chính, bằng chứng, CTA…) sang đúng lúc TÔI nói ý tương ứng (xem lời thoại
  có mốc thời gian bên dưới). Chữ trên màn lấy từ NỘI DUNG CỦA TÔI — không chép chữ của video mẫu.
- Dùng đúng mẫu đồ họa trong bảng (mg_add template=...), màu chữ/màu nhấn/font của bảng, vị trí chữ lớn theo bảng.
  Mẫu editorial/explainer: text dùng '|' tách tầng, _chú thích_, *nhấn*. bignum: số lớn. data_table: items ['Nhãn|Giá trị'].
- Mật độ chữ: 'ít' ≈ 1 đồ họa / 8-10s, 'vừa' ≈ 1 / 4-5s, 'dày' ≈ 1 / 2-3s. Không để 2 chữ lớn đè nhau cùng lúc.
- Thêm từng cái bằng lệnh; xong thì trả lời 3-5 dòng tóm tắt đã thêm gì, ở giây nào."""


def _store(ctx: Ctx, **kw):
    ctx.p.setdefault("reference", {})
    for k, v in kw.items():
        if k == "style":
            ctx.p["style"] = v
        else:
            ctx.p["reference"][k] = v


@command("reference_set", "(nội bộ) Lưu thông tin video tham chiếu / bảng prompt vào dự án.",
         {"reference": O("bản ghi tham chiếu"), "style": O("bảng prompt")})
def reference_set(ctx: Ctx, reference=None, style=None):
    if reference is not None:
        ctx.p["reference"] = reference
    if style is not None:
        ctx.p["style"] = ST.normalize(style)
    ctx.label = "Lưu tham chiếu / bảng prompt"
    return {"ok": True}


@command("reference_add", "Thêm VIDEO THAM CHIẾU (file trên máy hoặc link TikTok/YouTube/Facebook): tải về, đo nhịp cắt, "
         "độ dài shot, BPM, tạo ảnh tổng quan. Chưa gọi AI (dùng reference_analyze sau).",
         {"source": S("đường dẫn file video hoặc link")}, ["source"], "action")
def reference_add(ctx: Ctx, source):
    meta = R.add(source, on_progress=getattr(ctx, "progress", None))
    ctx.sess.execute("reference_set", {"reference": meta}, actor=ctx.actor)
    f = meta["facts"]
    return {"id": meta["id"], "title": meta.get("title"), "path": meta["path"], "duration": f["duration"],
            "shots": f["shots"], "shot_avg": f["shot_avg"], "cuts_per_min": f["cuts_per_min"], "bpm": f.get("bpm"),
            "sheet": f.get("sheet")}


@command("reference_analyze", "Cho AI (Gemini, xem cả hình lẫn tiếng) phân tích video tham chiếu -> BẢNG PROMPT theo mục "
         "(ý tưởng, nhịp cắt, chữ & đồ họa, phụ đề, hiệu ứng, âm thanh, cấu trúc cảnh). Lưu vào dự án + thư mục tham chiếu.",
         {"notes": S("ghi chú: video của tôi nói về gì / muốn học điểm nào"), "model": S("model Gemini (tùy chọn)"),
          "offline": B("không gọi AI, chỉ điền số đo"),
          "engine": S("gemini (mặc định) | claude | codex | agy — CLI đã đăng nhập, xem ảnh khung hình + lời nói")},
         [], "action")
def reference_analyze(ctx: Ctx, notes="", model=None, offline=False, engine="gemini"):
    ref = ctx.p.get("reference") or {}
    if not ref.get("path"):
        raise RuntimeError("Chưa có video tham chiếu. Dùng reference_add trước.")
    d = R.ref_dir(ref["id"])
    if offline:
        board, used = R.board_from_facts(ref["facts"]), "offline"
    else:
        board, used = R.analyze(ref["path"], ref["facts"], d, notes or "", model,
                                on_progress=getattr(ctx, "progress", None), engine=engine or "gemini")
    board["_nguon"] = {"title": ref.get("title"), "url": ref.get("url") or ref.get("source"), "model": used}
    (d / "board.json").write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx.sess.execute("reference_set", {"style": board}, actor=ctx.actor)
    return {"model": used, "ten": board["tong_quan"]["ten"], "y_tuong": board["tong_quan"]["y_tuong"][:300],
            "scenes": len(board["cau_truc"])}


@command("style_show", "Xem BẢNG PROMPT hiện tại của dự án (JSON + bản chữ).", {}, [], "query")
def style_show(ctx: Ctx):
    b = ST.normalize(ctx.p.get("style"))
    return {"style": b, "markdown": ST.to_markdown(b)}


@command("style_set", "Sửa BẢNG PROMPT: style=bảng đầy đủ, hoặc patch={'chu': {'mau_nhan': '#FF3B3B'}, ...} để sửa vài ô.",
         {"style": O("bảng đầy đủ"), "patch": O("chỉ các ô cần sửa, theo mục")})
def style_set(ctx: Ctx, style=None, patch=None):
    b = ST.normalize(style if style is not None else ctx.p.get("style"))
    for sec, vals in (patch or {}).items():
        if isinstance(vals, dict) and isinstance(b.get(sec), dict):
            b[sec].update(vals)
        else:
            b[sec] = vals
    ctx.p["style"] = ST.normalize(b)
    ctx.label = "Sửa bảng prompt"
    return {"ok": True, "ten": ctx.p["style"]["tong_quan"]["ten"]}


@command("style_save", "Lưu bảng prompt hiện tại thành MẪU dùng lại cho video khác (~/.klacut/styles).",
         {"name": S("tên mẫu")}, [], "action")
def style_save(ctx: Ctx, name=None):
    f = ST.save(ctx.p.get("style") or {}, name)
    return {"file": str(f)}


@command("style_list", "Liệt kê các mẫu bảng prompt đã lưu.", {}, [], "query")
def style_list(ctx: Ctx):
    return {"styles": ST.list_styles()}


@command("style_load", "Nạp 1 mẫu bảng prompt đã lưu vào dự án.", {"name": S("tên mẫu hoặc đường dẫn .json")}, ["name"])
def style_load(ctx: Ctx, name):
    ctx.p["style"] = ST.load(name)
    ctx.label = f"Nạp mẫu {name}"
    return {"ten": ctx.p["style"]["tong_quan"]["ten"]}


def codex_prompt(board: dict) -> str:
    return ("Dựng video trong dự án KLACUT đang mở theo BẢNG PHONG CÁCH bên dưới (rút từ video tham chiếu).\n"
            "Bước 1: gọi style_apply mode=base (tự cắt, phụ đề, nhạc, chuyển cảnh, SFX theo bảng).\n"
            "Bước 2: đọc lời thoại có mốc thời gian (captions trong project_show/timeline_show) rồi thêm chữ/đồ họa/hiệu "
            "ứng theo bảng.\n" + AGENT_RULES.replace("KHÔNG gọi export, style_apply, reference_*.", "") +
            "\nBước 3: export draft=true và báo tôi đường dẫn.\n\n" + ST.to_markdown(board))


@command("style_prompt", "Xuất BẢNG PROMPT thành đoạn lệnh để dán cho Codex (hoặc agent khác).", {}, [], "query")
def style_prompt(ctx: Ctx):
    return {"prompt": codex_prompt(ctx.p.get("style") or {})}


# ------------------------------------------------------------------ dựng theo bảng
@command("style_reset", "(nội bộ) Xóa bản dựng cũ, đặt lại video gốc lên V1 để dựng lại theo bảng.",
         {"media": S("mã media video chính"), "src_in": N("giây"), "src_out": N("giây")}, ["media"])
def style_reset(ctx: Ctx, media, src_in=0.0, src_out=None):
    from .commands import _add_clip
    for t in ctx.p["tracks"]:
        t["clips"] = []
    ctx.p["captions"]["items"] = []
    m = ctx.media(media)
    c = _add_clip(ctx, media, src_in=float(src_in or 0), src_out=float(src_out if src_out is not None else m["duration"]))
    ctx.p["style_base"] = {"media": media, "src_in": float(src_in or 0),
                           "src_out": float(src_out if src_out is not None else m["duration"])}
    ctx.label = "Đặt lại để dựng theo bảng"
    return {"ok": True, "clip": c["id"]}


def _main_media(p: dict, ref_path: str | None) -> tuple[str, float, float]:
    sb = p.get("style_base")
    if sb and sb.get("media") in p["media"]:
        return sb["media"], sb["src_in"], sb["src_out"]
    base = next((t for t in p["tracks"] if t["kind"] == "video"), None)
    cl = sorted(base["clips"], key=lambda c: c["start"]) if base else []
    cl = [c for c in cl if p["media"][c["media"]]["kind"] == "video"]
    if cl:
        mid = cl[0]["media"]
        same = [c for c in cl if c["media"] == mid]
        return mid, min(float(c["src_in"]) for c in same), max(float(c["src_out"]) for c in same)
    for mid, m in p["media"].items():
        if m["kind"] == "video" and m.get("path") != ref_path:
            return mid, 0.0, float(m["duration"])
    raise RuntimeError("Chưa có video của bạn trong dự án. Nhập media (video của bạn) trước.")


PACE = {"rất nhanh": (0.05, 0.3), "nhanh": (0.08, 0.4), "vừa": (0.12, 0.5), "chậm": (0.18, 0.7)}
DENS = {"ít": (4.0, 8), "vừa": (2.0, 20), "dày": (1.0, 60)}


def apply_base(sess, board: dict, actor: str = "style", say=None) -> list[str]:
    say = say or (lambda s: None)
    b = ST.normalize(board)
    log: list[str] = []
    ex = lambda n, a: sess.execute(n, a, actor=actor)  # noqa: E731
    p = sess.load()
    mid, a0, b0 = _main_media(p, (p.get("reference") or {}).get("path"))
    cid = ex("style_reset", {"media": mid, "src_in": a0, "src_out": b0})["clip"]
    m = sess.load()["media"][mid]
    cg, ph, hu, at = b["cat_ghep"], b["phu_de"], b["hieu_ung"], b["am_thanh"]
    pad, msil = PACE.get(b["tong_quan"]["nhip"], (0.1, 0.45))
    if cg["cat_khoang_lang"] and m.get("has_audio"):
        say("Cắt khoảng lặng…")
        try:
            r = ex("auto_vlog_cut", {"clip": cid, "pad": pad, "min_silence": msil,
                                     "zoom_alt": max(1.0, min(1.3, float(cg["zoom_xen_ke"] or 1.0))),
                                     "fillers": bool(cg["bo_tu_dem"])})
            log.append(f"cắt khoảng lặng: {r['segments']} đoạn, bỏ {r['removed_seconds']}s")
        except Exception as e:
            log.append(f"bỏ qua cắt khoảng lặng: {e}")
    tl = sess.load()
    v1 = sorted(next(t for t in tl["tracks"] if t["kind"] == "video")["clips"], key=lambda c: c["start"])
    if cg["chuyen_dong"] in ("in", "out"):
        for c in v1:
            if P.clip_duration(c) >= 2.5:
                ex("clip_motion", {"clip": c["id"], "mode": cg["chuyen_dong"], "strength": 0.08})
        log.append(f"Ken Burns {cg['chuyen_dong']}")
    if ph["bat"] and m.get("has_audio"):
        say("Tạo phụ đề (Whisper)…")
        kw = [k.strip() for k in ph["tu_khoa"].split(",") if k.strip()]
        ex("captions_preset", {"name": ph["preset"], **({"emphasis": kw} if kw else {})})
        ex("captions_style", {"position": ph["vi_tri"], "emphasis_color": b["chu"]["mau_nhan"]})
        try:
            r = ex("captions_generate", {})
            log.append(f"phụ đề {ph['preset']}: {r['items']} câu")
        except Exception as e:
            log.append(f"chưa tạo được phụ đề: {e}")
    if at["nhac_mood"] != "không nhạc":
        from . import audiolib
        songs = [x for x in audiolib.search("", kind="music", mood=at["nhac_mood"], limit=60, safe_only=True)
                 if 20 <= (x.get("dur") or 60) <= 420]
        if at["bpm"]:
            songs.sort(key=lambda x: 0)            # chưa có BPM từng bài -> giữ thứ tự
        if songs:
            ex("music_add", {"library": "lib:" + songs[0]["id"], "volume": float(at["nhac_am_luong"] or 0.16)})
            log.append(f"nhạc: {songs[0]['name']}")
            if cg["theo_beat"] or cg["chuyen_dong"] == "punch":
                try:
                    ex("beat_fx", {"kind": "zoom", "every": 2 if b["tong_quan"]["nhip"] in ("nhanh", "rất nhanh") else 4,
                                   "amount": 0.06})
                    log.append("giật zoom theo beat")
                except Exception as e:
                    log.append(f"bỏ qua beat: {e}")
        else:
            log.append(f"không tìm thấy nhạc '{at['nhac_mood']}' trong thư viện của bạn (kết nối thư viện để có nhạc)")
    if hu["chuyen_canh"] != "none" and hu["tan_suat"] != "không":
        every, gap = {"mọi chỗ nối": (1, 0.0), "mỗi 2 chỗ nối": (2, 0.0), "chỉ khi đổi ý": (3, 2.5)}[hu["tan_suat"]]
        r = ex("transition_add", {"kind": hu["chuyen_canh"], "all": True, "every": every, "min_gap": gap,
                                  "sfx": at["sfx"] != "không"})
        log.append(f"chuyển cảnh {hu['chuyen_canh']} x{r['applied']}")
    if "lightleak" in hu["fx"]:
        ex("fx_add", {"kind": "lightleak", "start": 0.0, "duration": 0.8, "intensity": 0.7})
    return log


def run_agent(sess, board: dict, say=None, llm=None) -> str:
    from .agent import Agent
    from .llm import LLM
    from .util import api_key, load_config
    cfg = load_config()
    if llm is None:                              # Mốc 5: đúng nhà cung cấp đã chọn, không tự đổi sang Gemini
        llm = LLM.from_config()
    p = sess.load()
    lines = [f"{_r(i['start'])}-{_r(i['end'])}s: {i['text']}" for i in p["captions"]["items"]]
    dur = P.timeline_duration(p)
    msg = (f"Thêm chữ/đồ họa cho video của tôi (dài {dur:.1f}s) theo bảng phong cách.\n{AGENT_RULES}\n\n"
           f"LỜI THOẠI CỦA TÔI (mốc thời gian trên timeline):\n" + ("\n".join(lines) or "(không có phụ đề)") +
           "\n\n" + ST.to_markdown(board))
    ag = Agent(sess, llm, on_event=lambda k, d: say and k == "tool" and say(f"Agent: {d.get('name', '')}"),
               max_steps=40, actor="style-agent")
    return ag.run(msg)


@command("style_apply", "DỰNG THEO BẢNG PROMPT. mode=base: cắt, phụ đề, nhạc, chuyển cảnh, SFX (không cần AI). "
         "mode=full: base + AI thêm chữ/đồ họa theo từng cảnh. Mỗi lần chạy dựng lại từ video gốc (sửa bảng rồi chạy lại).",
         {"mode": {"type": "string", "enum": ["base", "full"], "description": "mặc định full"},
          "export": B("xuất bản nháp sau khi dựng, mặc định true"), "draft": B("nháp nửa độ phân giải, mặc định true")},
         [], "action")
def style_apply(ctx: Ctx, mode="full", export=True, draft=True):
    say = getattr(ctx, "progress", None) or (lambda s: None)
    board = ctx.p.get("style")
    if not board:
        raise RuntimeError("Dự án chưa có bảng prompt. Phân tích video tham chiếu hoặc nạp mẫu trước.")
    log = apply_base(ctx.sess, board, say=say)
    note = ""
    agent_error = None
    if mode == "full":
        say("AI đang thêm chữ & đồ họa theo bảng…")
        try:
            note = run_agent(ctx.sess, board, say)
        except Exception as e:
            agent_error = str(e)
    b = ST.normalize(board)
    if b["am_thanh"]["sfx"] != "không":
        gap, cnt = DENS.get(b["am_thanh"]["sfx"], (2.0, 20))
        try:
            r = ctx.sess.execute("sfx_auto", {"on": ["text", "mg"], "min_gap": gap, "max_count": cnt, "use_library": True},
                                 actor="style")
            log.append(f"SFX: {len(r.get('added', []))}")
        except Exception as e:
            log.append(f"bỏ qua SFX: {e}")
    out = None
    if export:
        say("Xuất bản nháp…")
        out = ctx.sess.execute("export", {"draft": bool(draft)}, actor="style").get("out")
    return {"steps": log, "agent": note, "agent_error": agent_error, "out": out}
