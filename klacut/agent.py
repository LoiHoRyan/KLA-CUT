"""Agent dung video chay bang API key rieng: vong lap goi cong cu (tool-calling) tren cung bo lenh voi CLI/MCP."""
from __future__ import annotations

import json
from typing import Callable

from .commands import REGISTRY, normalize_name
from .llm import LLM
from .session import Session
from .skills import system_prompt

APPROVAL_TOOL = {
    "name": "request_approval",
    "description": "Gui ke hoach dung cho nguoi dung duyet TRUOC KHI cat. Tra ve 'approved' hoac loi nhan/chinh sua cua nguoi dung.",
    "parameters": {"type": "object", "properties": {"plan": {"type": "string", "description": "ke hoach chi tiet"}},
                   "required": ["plan"]},
}


def tool_specs(include_approval: bool = True) -> list[dict]:
    specs = [{"name": c.name, "description": f"[{c.kind}] {c.desc}", "parameters": c.schema()}
             for c in REGISTRY.values() if c.name not in ("undo", "redo", "doctor", "style_apply", "style_reset",
                                                           "reference_add", "reference_analyze", "reference_set")
             and not c.name.startswith("remake_")]           # AI Remake: chỉ người dùng điều khiển (đồng ý, chi phí)
    if include_approval:
        specs.append(APPROVAL_TOOL)
    return specs


class Agent:
    def __init__(self, session: Session, llm: LLM | None = None, *,
                 on_event: Callable[[str, dict], None] | None = None,
                 approve: Callable[[str], str] | None = None, max_steps: int = 40, actor: str = "agent"):
        self.sess = session
        self.llm = llm or LLM.from_config()
        self.on_event = on_event or (lambda kind, data: None)
        self.approve = approve
        self.max_steps = max_steps
        self.actor = actor
        self.messages: list[dict] = []
        self.cancelled = False

    def _summary(self) -> str:
        try:
            return json.dumps(self.sess.execute("project_show", {}), ensure_ascii=False)
        except Exception as e:
            return f"(không đọc được dự án: {e})"

    def run(self, user_text: str) -> str:
        """Mốc 5: mỗi lần chạy trợ lý = 1 tác vụ cloud có thể tính phí -> hỏi duyệt riêng (số lượt tối đa = max_steps)."""
        from .ai_hub import cost
        tools = tool_specs(include_approval=self.approve is not None)
        hist = sum(len(m.get("text") or "") + len(json.dumps(m.get("results") or m.get("tool_calls") or [],
                                                             ensure_ascii=False, default=str)) for m in self.messages)
        chars = len(system_prompt(self._summary())) + len(json.dumps(tools, ensure_ascii=False)) + hist + len(user_text)
        task = cost.llm_task(getattr(self.llm, "provider", "?"), getattr(self.llm, "model", "?"),
                             "Trợ lý dựng: " + " ".join(user_text.split())[:90],
                             "yêu cầu của bạn + tóm tắt dự án (không gửi file video) + lịch sử trò chuyện + danh sách "
                             "công cụ", chars=chars, max_requests=self.max_steps, out_tokens=4096)
        with cost.ensure(task):
            return self._run(user_text, tools)

    def _run(self, user_text: str, tools: list) -> str:
        self.messages.append({"role": "user", "text": user_text})
        final = ""
        if hasattr(self.llm, 'on_switch'):
            self.llm.on_switch = lambda old, new: self.on_event('text', {
                'text': f'API {old} gặp lỗi. Đã chuyển sang {new} để tiếp tục.'})
        for step in range(self.max_steps):
            if self.cancelled:
                self.on_event("text", {"text": "(da dung)"})
                break
            reply = self.llm.chat(system_prompt(self._summary()), self.messages, tools)
            self.messages.append({"role": "assistant", "text": reply["text"], "tool_calls": reply["tool_calls"],
                                  'provider': getattr(self.llm, 'provider', None),
                                  **({"raw": reply["raw"]} if reply.get("raw") else {})})
            if reply["text"]:
                self.on_event("text", {"text": reply["text"]})
                final = reply["text"]
            if not reply["tool_calls"]:
                break
            results = []
            for c in reply["tool_calls"]:
                self.on_event("tool", {"name": c["name"], "args": c["args"]})
                try:
                    if c["name"] == "request_approval":
                        out = self.approve(c["args"].get("plan", "")) if self.approve else "approved"
                    else:
                        res = self.sess.execute(normalize_name(c["name"]), c["args"], actor=self.actor)
                        out = json.dumps(res, ensure_ascii=False, default=str)
                    err = False
                except Exception as e:
                    out, err = f"LOI: {e}", True
                if len(out) > 14000:
                    out = out[:14000] + "\n...(cat bot)"
                self.on_event("result", {"name": c["name"], "ok": not err, "content": out[:400]})
                results.append({"id": c["id"], "name": c["name"], "content": out, "is_error": err})
            self.messages.append({"role": "tool", "results": results})
        else:
            final += "\n(da dat gioi han so buoc; nhac lai neu muon tiep tuc)"
        return final
