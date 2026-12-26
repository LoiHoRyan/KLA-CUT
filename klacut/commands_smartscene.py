"""Lệnh Smart Scene + Auto QC (Phase 1). Kế hoạch cảnh lưu trong project.json (meta.smart_scene) -> lưu / mở lại /
Hoàn tác như mọi thay đổi khác; bản sao để đọc / sửa tay: <dự án>/smart_scene/plan.json (nhập lại bằng scene_plan_import).
Không đụng TTS cũ, Voice V2 (chỉ gọi), LoRA 120, AI Render Server, AI MC, AI Remake."""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import media as M
from . import project as P
from .commands import A, B, I, N, O, S, Ctx, command
from .smartscene import build as BD
from .smartscene import plan as PL

PRESET_SIZE = {"tiktok": (1080, 1920), "reels": (1080, 1920), "shorts": (1080, 1920), "square": (1080, 1080),
               "youtube_1080p": (1920, 1080)}


def _plan(ctx: Ctx) -> dict:
    pl = (ctx.p.get("meta") or {}).get("smart_scene")
    if not pl:
        raise RuntimeError("Dự án chưa có kế hoạch cảnh — chạy scene_plan_create trước")
    return pl


def _mirror(ctx: Ctx, plan: dict) -> str:
    d = ctx.sess.dir / "smart_scene"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "plan.json"
    P.save_json(f, plan)
    return str(f)


def _abs(ctx: Ctx, s: str | None) -> str | None:
    if not s:
        return None
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = ctx.sess.dir / p
    return str(p.resolve())


def _media_entry(path: str, ctx: Ctx, reason: str, confidence: str, src_in: float = 0.0) -> dict:
    info = M.probe(path)
    return {"path": info["path"], "name": info["name"], "kind": info["kind"], "reason": reason,
            "confidence": confidence, "src_in": float(src_in), "locked": True,
            "duration": float(info["duration"]) if info["kind"] == "video" else None,
            "width": info.get("width"), "height": info.get("height"), "sha256": PL.sha256_file(info["path"])}


def _finish_media(plan: dict, W: int, H: int) -> None:
    for sc in plan["scenes"]:
        m = sc.get("media") or {}
        if m.get("path") and not m.get("sha256"):
            info = M.probe(m["path"])
            m.update(sha256=PL.sha256_file(m["path"]), width=info.get("width"), height=info.get("height"))
        if m.get("path") and not sc.get("fit"):
            sc["fit"] = PL.choose_fit(m.get("width"), m.get("height"), W, H)


def _matched_flags(script_words: list[str], aligned: list[dict], asr: list[dict]) -> list[bool]:
    from .align import clean, score
    out, j = [], 0
    for w, a in zip(script_words, aligned):
        ok = False
        while j < len(asr) and asr[j]["e"] < a["s"] - 0.3:
            j += 1
        for k in range(j, min(len(asr), j + 6)):
            if abs(asr[k]["s"] - a["s"]) <= 0.05 and score(clean(w), clean(asr[k]["w"])) > 0:
                ok = True
                break
        out.append(ok)
    return out


def _synth_scene(ctx: Ctx, sc: dict, seed: int | None = None) -> tuple[dict, bool]:
    from . import voice_v2 as V2
    folder = ctx.sess.assets / "smart_scene" / "voice"
    r = V2.synthesize(sc["text"], folder, seed=seed if seed is not None else (sc.get("audio") or {}).get("seed"))
    m = r["meta"]
    return ({"path": str(r["path"]), "sha256": m["sha256"], "seed": m["seed"], "text": m["text"],
             "seconds": float(m.get("seconds") or M.probe(r["path"])["duration"]), "trim": m.get("trim"),
             "engine": m.get("engine")}, not r.get("cached"))


# =================================================================== lập kế hoạch
@command("scene_plan_create",
         "SMART SCENE: lập kế hoạch cảnh từ kịch bản đã duyệt + giọng đọc + thư viện media + dữ liệu sản phẩm đã duyệt. "
         "Giọng: 'voice' (file WAV/MP3, căn mốc từng chữ bằng Whisper có sẵn) hoặc voice_mode='voice_v2' (KLACUT Voice V2 "
         "từng câu, sửa câu nào tạo lại câu đó). Gợi ý media có sẵn (không sinh hình); chữ trên hình chỉ lấy từ 'approved'. "
         "Chưa đặt gì lên timeline — duyệt rồi chạy scene_build.",
         {"script": S("kịch bản (mỗi câu / dòng)"), "script_path": S("hoặc file .txt"),
          "voice": S("file giọng WAV/MP3"), "voice_mode": {"type": "string", "enum": ["file", "voice_v2"],
                                                          "description": "mặc định file"},
          "library": A("thư mục / file ảnh, video sản phẩm"), "approved": O("dữ liệu đã duyệt (xem smartscene/plan.py)"),
          "approved_path": S("hoặc file JSON dữ liệu đã duyệt"),
          "preset": {"type": "string", "enum": list(PRESET_SIZE), "description": "tỷ lệ khung, mặc định tiktok (9:16)"},
          "music": S("nhạc nền (tùy chọn)"), "music_volume": N("mặc định 0.12"), "captions": B("phụ đề theo kịch bản, mặc định true"),
          "language": S("mặc định vi")}, [])
def scene_plan_create(ctx: Ctx, script=None, script_path=None, voice=None, voice_mode="file", library=None, approved=None,
                      approved_path=None, preset="tiktok", music=None, music_volume=0.12, captions=True, language=None):
    if script_path:
        script = Path(_abs(ctx, script_path)).read_text(encoding="utf-8-sig")
    if not (script or "").strip():
        raise PL.PlanError("Chưa có kịch bản")
    if approved_path:
        approved = json.loads(Path(_abs(ctx, approved_path)).read_text(encoding="utf-8-sig"))
    ap = PL.normalize_approved(approved)
    if ap["logo"]:
        ap["logo"] = _abs(ctx, ap["logo"])
    W, H = PRESET_SIZE[preset]
    fps = int(ctx.p["settings"]["fps"])
    ctx.p["settings"].update(width=W, height=H)
    if ctx.p["settings"].get("loudness") is None:
        ctx.p["settings"]["loudness"] = -14.0
    words = [t["w"] for t in PL.tokenize(script)]
    t0 = time.time()
    if voice_mode == "file":
        vp = _abs(ctx, voice)
        if not vp or not Path(vp).is_file():
            raise PL.PlanError("Chưa có file giọng đọc (hoặc chọn voice_mode='voice_v2')")
        vinfo = M.probe(vp)
        total = float(vinfo["duration"])
        from .align import align
        from .transcribe import transcribe_range
        asr = transcribe_range(vp, 0.0, total, language=language or "vi")
        aligned, ok = align(words, asr)
        flags = _matched_flags(words, aligned, asr)
        scenes, issues = PL.build_scenes(script, ap, aligned, total, fps)
        for sc in scenes:
            if not flags[sc["w0"]] and sc["w0"] > 0:
                sc["timing"] = {"estimated": True}
        voice_d = {"mode": "file", "path": vinfo["path"], "sha256": PL.sha256_file(vinfo["path"]), "duration": total}
        alignment = {"source": "whisper", "matched": ok, "total": len(words), "ratio": round(ok / max(1, len(words)), 3),
                     "words": aligned}
        synth = None
    else:
        scenes, issues = PL.build_scenes(script, ap, None, 0.0, fps)
        made = 0
        for sc in scenes:
            sc["audio"], new = _synth_scene(ctx, sc)
            made += int(new)
        PL.layout_sequential(scenes, [sc["audio"]["seconds"] for sc in scenes], fps)
        voice_d = {"mode": "voice_v2", "engine": "klacut_voice_v2_ft126", "duration": scenes[-1]["end"]}
        alignment, synth = None, {"generated": made, "reused": len(scenes) - made}
    lib = PL.scan_library([_abs(ctx, x) for x in (library or [])], ap, exclude={ap["logo"], voice_d.get("path")})
    PL.suggest_media(scenes, lib, probe=M.probe)
    plan = PL.new_plan(preset=preset, width=W, height=H, fps=fps, script=script, approved=ap, voice=voice_d,
                       alignment=alignment, library=[x["path"] for x in lib],
                       library_inputs=[_abs(ctx, x) for x in (library or [])], scenes=scenes, issues=issues,
                       captions=bool(captions),
                       music={"path": _abs(ctx, music), "volume": float(music_volume)} if music else None)
    _finish_media(plan, W, H)
    ctx.p.setdefault("meta", {})["smart_scene"] = plan
    chk = PL.check_plan(plan)
    ctx.label = f"Smart Scene: lập kế hoạch {len(scenes)} cảnh"
    return {"scenes": len(scenes), "duration": round(scenes[-1]["end"], 3), "issues": issues, "check": chk["summary"],
            "fail": chk["fail"], "needs_review": chk["needs_review"], "alignment": {k: v for k, v in (alignment or {}).items()
                                                                                  if k != "words"},
            "voice_synth": synth, "library_files": len(lib), "seconds": round(time.time() - t0, 1),
            "plan_file": _mirror(ctx, plan)}


@command("scene_plan_show", "SMART SCENE: xem kế hoạch cảnh (thời gian, lời, media, chữ trên hình, đã duyệt chưa).", {}, [],
         "query")
def scene_plan_show(ctx: Ctx):
    pl = _plan(ctx)
    return {"preset": pl["preset"], "voice": pl["voice"], "issues": pl["issues"],
            "scenes": [{k: sc.get(k) for k in ("id", "kind", "start", "end", "text", "overlays", "approved", "fit",
                                                "timing")} | {"media": {k: (sc.get("media") or {}).get(k) for k in
                                                                         ("name", "path", "reason", "confidence")},
                                                               "voice": (sc.get("audio") or {}).get("seed")}
                       for sc in pl["scenes"]]}


@command("scene_check", "SMART SCENE: KIỂM TRƯỚC DỰNG — media có thật + đúng mã băm, giá/mã có trong dữ liệu duyệt, "
         "giọng đúng file đã căn, cảnh đã duyệt. FAIL chặn dựng.", {}, [], "query")
def scene_check(ctx: Ctx):
    return PL.check_plan(_plan(ctx))


def _allowed_overlays(ap: dict) -> set[tuple]:
    al = {("code", p["code"]) for p in ap["products"]} | {("price", PL.fmt_vnd(p["amount"])) for p in ap["prices"]}
    al |= {("fact", f["text"]) for f in ap["facts"]} | {("title", ap["headline"]), ("title", ap["brand"])}
    c = ap["contact"]
    al.add(("contact", "\n".join(x for x in (("Hotline " + c["hotline"]) if c.get("hotline") else "",
                                              c.get("website", "")) if x)))
    if ap["logo"]:
        al.add(("logo", None))
    return al


@command("scene_plan_set",
         "SMART SCENE: sửa 1 cảnh (hoặc scene='all' để duyệt tất cả): đổi media (file có sẵn), điểm vào video, fit, "
         "chuyển động ảnh, ẩn chữ trên hình theo loại, duyệt. Voice V2: đổi 'text' -> chỉ tạo lại giọng câu đó. "
         "File giọng: lời gắn với giọng nên không đổi lời được.",
         {"scene": S("mã cảnh (s01...) hoặc 'all'"), "media": S("file ảnh/video thay thế"), "src_in": N("giây vào video"),
          "fit": {"type": "string", "enum": ["cover", "contain", "blur"], "description": "cách lấp khung"},
          "kenburns": {"type": "string", "enum": ["in", "out", "panL", "panR", "up", "down", "none"],
                       "description": "chuyển động ảnh tĩnh"},
          "overlays_off": A("ẩn chữ trên hình loại: code/price/fact/title/contact/logo"), "approved": B("duyệt cảnh"),
          "text": S("lời mới (chỉ Voice V2)"), "seed": I("seed giọng mới (chỉ Voice V2, = Tạo lại)")}, ["scene"])
def scene_plan_set(ctx: Ctx, scene, media=None, src_in=None, fit=None, kenburns=None, overlays_off=None, approved=None,
                   text=None, seed=None):
    pl = _plan(ctx)
    if scene == "all":
        if approved is None:
            raise KeyError("scene='all' chỉ dùng để duyệt / bỏ duyệt tất cả")
        for sc in pl["scenes"]:
            sc["approved"] = bool(approved)
        ctx.label = f"Smart Scene: {'duyệt' if approved else 'bỏ duyệt'} tất cả cảnh"
        _mirror(ctx, pl)
        return {"approved": bool(approved), "scenes": len(pl["scenes"])}
    sc = next((x for x in pl["scenes"] if x["id"] == scene), None)
    if sc is None:
        raise KeyError(f"Không có cảnh {scene}")
    out = {"scene": scene, "voice_regenerated": [], "voice_reused": 0}
    if media:
        sc["media"] = _media_entry(_abs(ctx, media), ctx, "bạn chọn", "đã chọn", src_in or 0.0)
        sc["fit"] = PL.choose_fit(sc["media"]["width"], sc["media"]["height"], pl["width"], pl["height"])
    elif src_in is not None:
        sc["media"]["src_in"] = float(src_in)
    if fit:
        sc["fit"] = fit
    if kenburns:
        sc["kenburns"] = {"mode": kenburns, "strength": 0.06}
    if overlays_off is not None:
        bad = set(overlays_off) - {"code", "price", "fact", "title", "contact", "logo"}
        if bad:
            raise KeyError(f"Loại chữ không có: {bad}")
        sc["overlays_off"] = list(overlays_off)
    if text is not None or seed is not None:
        if pl["voice"]["mode"] == "file":
            raise RuntimeError("Lời gắn với file giọng đã thu — chỉ sửa được hình / chữ trên hình. "
                               "Muốn đổi lời: dùng Voice V2 hoặc thay file giọng rồi lập lại kế hoạch.")
        if text is not None:
            t = " ".join(text.split())
            if not t:
                raise RuntimeError("Lời trống")
            toks = t.split()
            _h, unknown = PL.find_codes(toks, pl["approved"])
            if unknown:
                raise RuntimeError(f"Mã {[c for _i, c in unknown]} không có trong dữ liệu đã duyệt")
            by_amt = {p["amount"] for p in pl["approved"]["prices"]}
            badp = [a for _i, a in PL.find_prices(toks) if a not in by_amt]
            if badp:
                raise RuntimeError(f"Giá {[PL.fmt_vnd(a) for a in badp]} không có trong dữ liệu đã duyệt")
            sc["text"] = t
            idx = pl["scenes"].index(sc)
            ov, _iss = PL.overlays_for(toks, idx, len(pl["scenes"]), pl["approved"], sc["kind"] == "cta",
                                       idx == len(pl["scenes"]) - 1)
            sc["overlays"] = ov
        old = sc.get("audio") or {}
        sc["audio"], new = _synth_scene(ctx, sc, seed=seed)
        if new or sc["audio"]["sha256"] != old.get("sha256"):
            out["voice_regenerated"].append(scene)
        out["voice_reused"] = len(pl["scenes"]) - len(out["voice_regenerated"])
        PL.layout_sequential(pl["scenes"], [x["audio"]["seconds"] for x in pl["scenes"]], pl["fps"])
        pl["voice"]["duration"] = pl["scenes"][-1]["end"]
    if approved is not None:
        sc["approved"] = bool(approved)
    elif media or fit or kenburns or overlays_off is not None or text is not None:
        sc["approved"] = False             # đổi rồi -> cần duyệt lại
    _finish_media(pl, pl["width"], pl["height"])
    ctx.label = f"Smart Scene: sửa cảnh {scene}"
    _mirror(ctx, pl)
    return out


@command("scene_plan_import",
         "SMART SCENE: nạp lại plan.json đã sửa tay (đổi media / fit / duyệt / bớt chữ trên hình). Chữ trên hình phải có "
         "trong dữ liệu đã duyệt; không đổi lời / mốc cảnh của file giọng.", {"path": S("mặc định smart_scene/plan.json")}, [])
def scene_plan_import(ctx: Ctx, path=None):
    pl = _plan(ctx)
    f = Path(_abs(ctx, path) if path else ctx.sess.dir / "smart_scene" / "plan.json")
    new = json.loads(f.read_text(encoding="utf-8-sig"))
    old = {sc["id"]: sc for sc in pl["scenes"]}
    allowed = _allowed_overlays(pl["approved"])
    changed = []
    if [s["id"] for s in new.get("scenes", [])] != list(old):
        raise RuntimeError("plan.json phải giữ nguyên danh sách cảnh (mã s01...) — tách / gộp cảnh: lập lại kế hoạch")
    for ns in new["scenes"]:
        sc = old[ns["id"]]
        if ns.get("text") != sc["text"] or abs(float(ns["start"]) - sc["start"]) > 1e-3 or \
                abs(float(ns["end"]) - sc["end"]) > 1e-3:
            raise RuntimeError(f"{ns['id']}: không đổi lời / mốc cảnh qua plan.json")
        for o in ns.get("overlays") or []:
            key = (o.get("type"), o.get("text") if o.get("type") != "logo" else None)
            if key not in allowed:
                raise RuntimeError(f"{ns['id']}: chữ '{o.get('text')}' không có trong dữ liệu đã duyệt")
        before = PL.scene_hash(sc), sc.get("approved")
        nm = ns.get("media") or {}
        if nm.get("path") and nm["path"] != (sc.get("media") or {}).get("path"):
            sc["media"] = _media_entry(_abs(ctx, nm["path"]), ctx, "sửa trong plan.json", "đã chọn",
                                       nm.get("src_in") or 0.0)
        elif nm.get("src_in") is not None and sc.get("media"):
            sc["media"]["src_in"] = float(nm["src_in"])
        for k in ("fit", "kenburns", "overlays_off", "approved"):
            if k in ns:
                sc[k] = ns[k]
        sc["overlays"] = ns.get("overlays", sc["overlays"])
        if (PL.scene_hash(sc), sc.get("approved")) != before:
            changed.append(sc["id"])
    _finish_media(pl, pl["width"], pl["height"])
    ctx.label = f"Smart Scene: nạp plan.json ({len(changed)} cảnh đổi)"
    _mirror(ctx, pl)
    return {"changed": changed}


# =================================================================== dựng
@command("scene_build",
         "SMART SCENE: tạo / cập nhật timeline theo kế hoạch cảnh (sau khi kiểm trước dựng không còn FAIL). Chỉ dựng lại "
         "cảnh đã đổi; giọng chỉ đặt lại khi giọng đổi. Clip vẫn sửa tay được; Hoàn tác được.",
         {"scene": S("chỉ dựng lại cảnh này (tùy chọn)"), "force": B("dựng lại tất cả")}, [])
def scene_build(ctx: Ctx, scene=None, force=False):
    pl = _plan(ctx)
    chk = PL.check_plan(pl)
    if not chk["ready"]:
        raise RuntimeError("Kiểm trước dựng còn lỗi: " + "; ".join(
            f"{i['scene'] or ''} {i['check']}: {i['detail']}".strip() for i in chk["items"] if i["status"] == "FAIL"))
    r = BD.build(ctx, pl, only=[scene] if scene else None, force=bool(force))
    pl["last_build"] = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), **{k: r[k] for k in ("rebuilt", "voice_replaced")}}
    ctx.label = f"Smart Scene: dựng {len(r['rebuilt'])} cảnh" + (" + giọng" if r["voice_replaced"] else "")
    _mirror(ctx, pl)
    return {**r, "needs_review": chk["needs_review"]}


# =================================================================== xuất + QC
@command("scene_export",
         "SMART SCENE: xuất video bằng engine xuất có sẵn (export), rồi đo độ lớn âm; lệch chuẩn của dự án (> 0,3 LU) hoặc "
         "đỉnh > -1,5 dBTP thì chuẩn hóa 2 lượt (giữ nguyên hình). Chạy qc_run sau đó.",
         {"out": S("file .mp4"), "draft": B("bản nháp nửa độ phân giải"), "encoder": S("auto|nvenc|x264")}, ["out"], "action")
def scene_export(ctx: Ctx, out, draft=False, encoder=None):
    from .commands import REGISTRY
    from .smartscene import qc as QC
    pl = _plan(ctx)
    o = _abs(ctx, out)
    e = REGISTRY["export"].func(ctx, out=o, preset=pl.get("preset", "tiktok"), draft=bool(draft), encoder=encoder)
    target = ctx.p["settings"].get("loudness")
    e["loudness"] = QC.normalize_loudness(o, float(target)) if target is not None else {"changed": False,
                                                                                      "reason": "dự án chưa cài mức chuẩn"}
    return e


# =================================================================== QC
@command("qc_run",
         "AUTO QC: đo thật file MP4 đã xuất so với kế hoạch cảnh: số khung, độ phân giải, giải mã, đồng bộ tiếng–hình, "
         "LUFS + true peak, cảnh đen / đứng hình, chữ trong vùng an toàn, đủ cảnh / đủ giọng / trùng đoạn, đủ mã + giá "
         "đã duyệt, nghe lại lời (Whisper có sẵn). PASS / FAIL / NEEDS_REVIEW; báo cáo JSON + HTML.",
         {"video": S("file MP4 đã xuất"), "draft": B("file là bản nháp (nửa độ phân giải)"),
          "asr": B("nghe lại lời bằng Whisper có sẵn, mặc định true")}, ["video"], "action")
def qc_run(ctx: Ctx, video, draft=False, asr=True, progress=None):
    from .smartscene import qc as QC
    pl = _plan(ctx)
    rep = QC.run(ctx.p, pl, _abs(ctx, video), draft=bool(draft), asr=bool(asr), sess_dir=ctx.sess.dir)
    out = ctx.sess.dir / "smart_scene" / "qc"
    out.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("qc_%Y%m%d_%H%M%S")
    (out / f"{stem}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"{stem}.html").write_text(QC.html(rep), encoding="utf-8")
    return {"status": rep["status"], "counts": rep["counts"], "report": str(out / f"{stem}.html"),
            "json": str(out / f"{stem}.json"),
            "problems": [i for i in rep["items"] if i["status"] != "PASS"][:30]}
