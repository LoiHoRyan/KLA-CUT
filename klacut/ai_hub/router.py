"""AI HYBRID ROUTER (Mốc 5, Phase 2): mặc định LOCAL; cloud chỉ khi người dùng CHỦ ĐỘNG chọn hoặc đồng ý đề xuất.

route(task, choice=None):
- choice=None  -> provider LOCAL tốt nhất đang sẵn sàng cho tác vụ đó.
- choice=<id>  -> đúng provider người dùng chọn, sau khi kiểm tra nó THẬT SỰ hỗ trợ tác vụ (không chạy sai chức năng).
- Local không chạy được -> LocalUnavailable: nguyên nhân + cách sửa + danh sách cloud CÓ THỂ dùng (chỉ là đề xuất —
  router KHÔNG tự gọi cloud). Người dùng đồng ý thì gọi lại route(task, choice=<cloud>), và request vẫn phải qua cổng
  duyệt chi phí (ai_hub.cost).
"""
from __future__ import annotations

from . import providers as PV

# thứ tự ưu tiên LOCAL cho từng tác vụ (chỉ provider có tích hợp thật)
LOCAL_ORDER = {
    "video_understanding": ["ollama_vl", "local_signal"],
    "captions": ["whisper"],
    "tts": ["voice_v2", "voice_v3", "voice_v4", "lora120"],
    "script": ["whisper"],                 # Local chỉ làm được: chia câu từ file lời đọc có sẵn (Whisper)
    "caption_cards": [],
    "media_search": ["media_hunter"],
    "image_gen": [],
    "video_gen": [],
}
FIX_HINT = {
    "ollama_vl": "Bật Ollama và kiểm tra đã có model Qwen3-VL (ollama list).",
    "whisper": "Cài faster-whisper và đặt model Whisper sẵn trong máy (KLACUT không tự tải model lớn).",
    "voice_v2": "Bật AI Render Server: D:\\KlacutDeploy\\LOCAL_MAYCHU\\START_AI_RENDER_LOCAL.bat",
    "voice_v3": "Bật AI Render Server (START_AI_RENDER_LOCAL.bat) — V3 chạy trên server.",
    "voice_v4": "Bật AI Render Server (START_AI_RENDER_LOCAL.bat) — V4 chạy trên server.",
    "lora120": "Kiểm tra môi trường giọng LoRA 120 (Voice Studio).",
    "local_signal": "Cài FFmpeg (KLACUT cần ffmpeg).",
    "media_hunter": "Cài yt-dlp cho môi trường KLACUT (KLACUT không tự cài).",
}


class LocalUnavailable(RuntimeError):
    def __init__(self, task: str, reasons: list, suggestions: list):
        self.task, self.reasons, self.suggestions = task, reasons, suggestions
        txt = f"AI Local chưa làm được '{PV.TASKS.get(task, task)}'."
        if reasons:
            txt += " Nguyên nhân: " + "; ".join(f"{r['name']}: {r['detail']}" for r in reasons) + "."
        fixes = [r["fix"] for r in reasons if r.get("fix")]
        if fixes:
            txt += " Cách sửa: " + " ".join(dict.fromkeys(fixes))
        if suggestions:
            txt += (" Có thể dùng cloud (CẦN bạn chọn và duyệt chi phí, KLACUT không tự gọi): "
                    + ", ".join(f"{s['name']} [{s['state_label']}]" for s in suggestions) + ".")
        super().__init__(txt)


class Unsupported(RuntimeError):
    pass


def candidates(task: str, provs: list | None = None) -> list[dict]:
    provs = provs if provs is not None else PV.all_providers()
    return [p.row() for p in provs if task in p.tasks]


def route(task: str, choice: str | None = None, provs: list | None = None) -> dict:
    if task not in PV.TASKS:
        raise Unsupported(f"Tác vụ không có: {task}")
    provs = provs if provs is not None else PV.all_providers()
    by = {p.id: p for p in provs}
    if choice:
        p = by.get(choice)
        if p is None:
            raise Unsupported(f"Không có provider '{choice}'")
        if task not in p.tasks:
            raise Unsupported(f"{p.name} không hỗ trợ '{PV.TASKS[task]}' trong KLACUT — không chạy. Hỗ trợ: "
                              + ", ".join(PV.TASKS[t] for t in p.tasks))
        if p.state in ("no_key", "missing"):
            raise Unsupported(f"{p.name}: {PV.STATES.get(p.state, p.state)} — {p.detail}")
        return {**p.row(), "routed": "user_choice", "needs_approval": p.paid}
    reasons = []
    for pid in LOCAL_ORDER.get(task, []):
        p = by.get(pid)
        if p is None:
            continue
        if p.state == "ready":
            return {**p.row(), "routed": "local_default", "needs_approval": False}
        reasons.append({"id": pid, "name": p.name, "detail": p.detail or PV.STATES.get(p.state, p.state),
                        "fix": FIX_HINT.get(pid)})
    sugg = [p.row() for p in provs if p.where == "cloud" and task in p.tasks]
    raise LocalUnavailable(task, reasons, sugg)


def plan_table(provs: list | None = None) -> list[dict]:
    """Bảng tác vụ -> provider local mặc định + lựa chọn cloud (cho giao diện / báo cáo)."""
    provs = provs if provs is not None else PV.all_providers()
    out = []
    for t, label in PV.TASKS.items():
        try:
            r = route(t, provs=provs)
            local, why = r["name"], ""
        except LocalUnavailable as e:
            local, why = None, str(e)
        out.append({"task": t, "label": label, "local": local, "local_problem": why,
                    "cloud": [p.name for p in provs if p.where == "cloud" and t in p.tasks]})
    return out


# ------------------------------------------------------------------ nguồn mặc định do NGƯỜI DÙNG chọn (tab 2)
def default_for(task: str) -> str | None:
    """Nguồn mặc định người dùng đã chọn cho tác vụ (None = Local theo thứ tự ưu tiên)."""
    from ..util import load_config
    return ((load_config().get("ai_routing") or {}).get(task) or {}).get("provider") or None


def set_default(task: str, pid: str | None) -> dict:
    """Lưu nguồn mặc định. Chỉ nhận provider THẬT SỰ hỗ trợ tác vụ. Cloud mặc định vẫn hỏi duyệt từng lần."""
    from ..util import load_config, save_config
    if task not in PV.TASKS:
        raise Unsupported(f"Tác vụ không có: {task}")
    if pid:
        p = PV.get(pid)
        if task not in p.tasks:
            raise Unsupported(f"{p.name} không hỗ trợ '{PV.TASKS[task]}'")
    cfg = load_config()
    r = cfg.setdefault("ai_routing", {})
    if pid:
        r[task] = {"provider": pid}
    else:
        r.pop(task, None)
    if task == "script" and pid in ("gemini", "anthropic", "openai"):
        cfg["provider"] = pid                    # cùng một thiết lập với "Nhà cung cấp AI (agent)" trong Cài đặt
    if task == "caption_cards" and pid in ("gemini", "anthropic", "openai"):
        cfg.setdefault("caption_ai", {})["provider"] = pid
    save_config(cfg)
    return {"task": task, "provider": pid}
