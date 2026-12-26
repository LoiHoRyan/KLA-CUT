"""Lệnh Voice Dataset Studio (Phase 3a.1-A): hồ sơ giọng cá nhân, kịch bản, bản thu, kiểm tra, duyệt, chia tập, xuất.
Dữ liệu ở ~/.klacut/voices/ (dùng chung mọi dự án), KHÔNG đụng project/timeline. Không huấn luyện, không tải mô hình."""
from __future__ import annotations

from .commands import A, B, N, S, Ctx, command
from .remake import require_enabled
from .voicestudio import store as VS


def _vp(pid: str) -> VS.VoiceProfile:
    require_enabled()
    return VS.VoiceProfile.open(pid)


@command("voice_profile", "Giọng của tôi: list | create | show | revoke | delete hồ sơ giọng cá nhân. Tạo hồ sơ cần "
         "xác nhận chủ giọng (attest=true), tên chủ giọng và phạm vi dùng. delete xóa HẲN mọi bản thu (cần confirm = id).",
         {"action": S("list | create | show | revoke | delete"), "profile": S("id hồ sơ"), "name": S("tên hồ sơ"),
          "owner": S("tên chủ giọng"), "scope": S("phạm vi được dùng giọng"), "attest": B("tôi là chủ giọng & đồng ý"),
          "target_minutes": N("mục tiêu phút đã duyệt (mặc định 45)"), "builtin_script": B("nạp kịch bản mẫu (mặc định có)"),
          "reason": S("lý do thu hồi"), "confirm": S("nhập lại id hồ sơ để xóa")}, ["action"], "action")
def voice_profile(ctx: Ctx, action, profile=None, name="", owner="", scope="", attest=False, target_minutes=45,
                  builtin_script=True, reason="", confirm=""):
    require_enabled()
    if action == "list":
        return {"profiles": VS.list_profiles()}
    if action == "create":
        vp = VS.VoiceProfile.create(name, owner, scope, bool(attest), float(target_minutes), bool(builtin_script))
        return {"created": vp.id, "stats": vp.stats()}
    vp = _vp(profile)
    if action == "show":
        p = vp.profile()
        return {"profile": {k: p[k] for k in ("id", "name", "created", "target_minutes", "crypto", "consent")},
                "stats": vp.stats(), "splits": vp.data().get("split_meta")}
    if action == "revoke":
        return {"consent": vp.revoke_consent(reason)}
    if action == "delete":
        if confirm != vp.id:
            raise ValueError("Xóa hồ sơ giọng là KHÔNG hoàn tác — truyền confirm = id hồ sơ")
        return {"deleted": vp.delete()}
    raise ValueError("action không hợp lệ")


@command("voice_script", "Giọng của tôi: xem / thêm kịch bản thu. add: danh sách câu; import_text: dán đoạn văn, tự tách câu.",
         {"profile": S("id hồ sơ"), "action": S("list | add | import_text"), "sentences": A("các câu (add)"),
          "text": S("đoạn văn (import_text)"), "style": S("phong cách: tu_nhien, gioi_thieu, nhan_gia, keu_goi, nguoi_dung…")},
         ["profile", "action"], "action")
def voice_script(ctx: Ctx, profile, action, sentences=None, text="", style="nguoi_dung"):
    vp = _vp(profile)
    if action == "list":
        d = vp.data()["sentences"]
        return {"sentences": [{**s, "status": (d.get(s["id"]) or {}).get("status", "todo"),
                               "takes": len((d.get(s["id"]) or {}).get("takes", []))} for s in vp.script()]}
    if action == "add":
        return vp.add_script([(t, style) for t in (sentences or [])], source="user")
    if action == "import_text":
        return vp.import_script_text(text, style)
    raise ValueError("action không hợp lệ")


@command("voice_take", "Giọng của tôi: nhập file âm thanh làm bản thu cho 1 câu (không ghi đè bản cũ), hoặc xóa 1 bản thu.",
         {"profile": S("id hồ sơ"), "action": S("import | delete | show | rank (xếp hạng + đề xuất, không đổi gì) | advice"),
          "sentence": S("id câu (s0001…)"),
          "path": S("file âm thanh"), "take": S("id bản thu")}, ["profile", "action", "sentence"], "action")
def voice_take(ctx: Ctx, profile, action, sentence, path=None, take=None):
    vp = _vp(profile)
    if action == "import":
        t = vp.import_audio(sentence, path)
        return {"take": {k: t[k] for k in ("id", "metrics", "qc")}}
    if action == "delete":
        vp.delete_take(sentence, take)
        return {"deleted": take}
    if action == "rank":
        e = vp.data()["sentences"].get(sentence) or {}
        return {"suggestion": vp.suggest(sentence),
                "takes": [{"id": t["id"], "status": t["status"], "result": (t.get("qc") or {}).get("result"),
                           "score": t.get("score"), "aspects": {k: a["grade"] for k, a in (t.get("qc") or {}).get("aspects", {}).items()}}
                          for t in e.get("takes", [])]}
    if action == "advice":
        return {"advice": vp.mic_advice(sentence, take)}
    if action == "show":
        e = vp.data()["sentences"].get(sentence) or {}
        return {"sentence": vp.sentence(sentence), "entry": {**e, "takes": [
            {k: v for k, v in t.items() if k != "fingerprint"} for t in e.get("takes", [])]}}
    raise ValueError("action không hợp lệ")


@command("voice_review", "Giọng của tôi: duyệt (approve) hoặc loại (reject) 1 bản thu. Bản thu không đạt kiểm tra chỉ duyệt "
         "được khi force=true kèm ghi chú.",
         {"profile": S("id hồ sơ"), "sentence": S("id câu"), "take": S("id bản thu"), "decision": S("approve | reject"),
          "note": S("ghi chú"), "force": B("duyệt dù không đạt (bắt buộc ghi chú)")},
         ["profile", "sentence", "take", "decision"], "action")
def voice_review(ctx: Ctx, profile, sentence, take, decision, note="", force=False):
    if force and not note.strip():
        raise ValueError("Duyệt cưỡng bức cần ghi chú lý do")
    return _vp(profile).review(sentence, take, decision, note, bool(force))


@command("voice_dataset", "Giọng của tôi: thống kê, chia train/val/test (test bị khóa, chống rò rỉ), kiểm tra rò rỉ, xuất bộ "
         "dữ liệu (WAV + metadata.csv tương thích VieNeu finetune — KHÔNG mã hóa).",
         {"profile": S("id hồ sơ"), "action": S("stats | split | leakage | export"), "out_dir": S("thư mục xuất"),
          "normalize": B("chuẩn hóa âm lượng khi xuất (chỉ nhân hệ số, mặc định có)")},
         ["profile", "action"], "action")
def voice_dataset(ctx: Ctx, profile, action, out_dir=None, normalize=True):
    vp = _vp(profile)
    if action == "stats":
        return vp.stats()
    if action == "split":
        return vp.assign_splits()
    if action == "leakage":
        return vp.leakage_check()
    if action == "export":
        if not out_dir:
            raise ValueError("Cần out_dir")
        return {"exported": vp.export(out_dir, normalize=bool(normalize)), "warning": "Thư mục xuất KHÔNG mã hóa — xóa khi không dùng nữa."}
    raise ValueError("action không hợp lệ")


@command("voice_asr", "Giọng của tôi: kiểm tra đọc đúng lời bằng Whisper có sẵn trong máy (tiến trình riêng, khóa GPU chung).",
         {"profile": S("id hồ sơ"), "action": S("start | status | cancel"), "all": B("kiểm tra lại cả bản đã kiểm tra")},
         ["profile", "action"], "action")
def voice_asr(ctx: Ctx, profile, action, all=False):
    import json
    from .voicestudio import asr_check as AC
    vp = _vp(profile)
    if action == "start":
        st = _asr_status(vp)
        if st.get("state") in ("loading", "running") and _alive(st.get("pid")):
            raise RuntimeError("Đang kiểm tra rồi")
        proc = AC.popen(vp, bool(all))
        _PROCS.append(proc)
        del _PROCS[:-4]
        return {"started": proc.pid, "pending": len(AC.pending(vp, bool(all)))}
    if action == "status":
        return _asr_status(vp)
    if action == "cancel":
        AC.cancel_file(vp).write_text(json.dumps({"by": "user"}), encoding="utf-8")
        return {"cancel_requested": True}
    raise ValueError("action không hợp lệ")


_PROCS: list = []


def _alive(pid) -> bool:
    from .remake import sysinfo
    return bool(pid) and sysinfo.pid_alive(pid)


def _asr_status(vp) -> dict:
    import json
    from .voicestudio import asr_check as AC
    try:
        st = json.loads(AC.job_file(vp).read_text(encoding="utf-8"))
    except Exception:
        return {"state": "idle"}
    if st.get("state") in ("loading", "running") and not _alive(st.get("pid")):
        st["state"], st["msg"] = "failed", "Tiến trình kiểm tra đã dừng bất thường (xem asr_job.log)"
    return st
