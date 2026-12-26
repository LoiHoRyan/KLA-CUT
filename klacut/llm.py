"""Goi mo hinh AI bang API key rieng: Anthropic (Claude), OpenAI (GPT), Google (Gemini). Khong can SDK."""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

from .util import api_key, load_config


class APIError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def can_failover(error):
    return isinstance(error, APIError) or isinstance(error, (TimeoutError, ConnectionError))


def safe_api_diagnostic(error, secrets=()):
    message = str(error)
    for secret in secrets:
        if isinstance(secret, str) and secret:
            message = message.replace(secret, '[ẩn key]')
    message = re.sub(r'(?i)(key=|api_key[\s"\x27:=]+|bearer\s+)[^\s&"\x27<>]+', r'\1[ẩn key]', message)
    message = re.sub(r'\b(?:sk-[A-Za-z0-9_-]+|AIza[A-Za-z0-9_-]+)', '[ẩn key]', message)
    status = getattr(error, 'status', None)
    label = f'HTTP {status}: ' if status else ''
    return label + ' '.join(message.split())[:500]

URLS = {
    "anthropic": os.environ.get("KLACUT_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages"),
    "openai": os.environ.get("KLACUT_OPENAI_URL", "https://api.openai.com/v1/chat/completions"),
    "gemini": os.environ.get("KLACUT_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta"),
}


def api_error_message(url: str, code: int, body: str) -> str:
    if 'anthropic' in url and 'credit balance is too low' in body.lower():
        return ('Anthropic báo số dư API không đủ, nên chưa thể thêm chữ/đồ họa bằng AI. '
                'Vào Công cụ → Cài đặt → Nhà cung cấp AI (agent), chọn Gemini hoặc OpenAI '
                'nếu bạn có API key sử dụng được; hoặc bổ sung số dư tại tài khoản Anthropic. '
                'Bạn cũng có thể bỏ chọn “AI thêm chữ · đồ họa” để chỉ dựng phần cơ bản. '
                'Phân tích video tham chiếu bằng Gemini và agent thêm đồ họa dùng cấu hình riêng.')
    return f'API lỗi {code}: {body}'


def _post(url: str, headers: dict, body: dict, timeout: int | None = None) -> dict:
    """1 request API. Mốc 5: phải có vé duyệt chi phí (ai_hub.cost) đúng nhà cung cấp + model.
    KHÔNG tự gửi lại khi máy chủ đã nhận yêu cầu (timeout, mất kết nối giữa chừng, HTTP 429/500/503/529…) vì không
    xác minh được yêu cầu trước có bị tính phí không. Chỉ gửi lại khi CHẮC CHẮN chưa gửi được (từ chối kết nối / không
    phân giải được tên máy)."""
    from .license import require                # bản cài hết dùng thử: khóa AI
    require("ai")
    from .ai_hub import cost
    m = re.search(r"/models/([^/:?]+):", url)
    model = body.get("model") or (m.group(1) if m else None)
    cost.guard(url, "POST", model)
    prov = cost.provider_of(url)
    timeout = timeout or cost.timeout_for(prov or "")
    data = json.dumps(body).encode("utf-8")
    last = None
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read().decode("utf-8"))
            if prov:
                cost.record_actual(**{k: v for k, v in cost.usage_from_response(prov, out).items() if v is not None})
            return out
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:1500]
            raise APIError(api_error_message(url, e.code, msg) + (
                " KLACUT không tự gửi lại." if e.code in (429, 500, 502, 503, 529) else ""), e.code)
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            not_sent = isinstance(reason, (ConnectionRefusedError, socket.gaierror))
            if not_sent and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            if not not_sent:
                cost.mark_unknown()
            last = APIError('Không kết nối được API.' + ('' if not_sent else
                            ' Không tự gửi lại vì có thể yêu cầu đã tới máy chủ (chưa rõ đã bị tính phí chưa).'))
            raise last
        except (socket.timeout, TimeoutError) as e:
            cost.mark_unknown()
            raise APIError('API không trả lời trong thời gian chờ. Không tự gửi lại (chưa rõ đã bị tính phí chưa) — '
                           'kiểm tra lại rồi chạy lại nếu cần.') from e
    raise last or RuntimeError("API loi")


def _gemini_schema(s):
    """Gemini chi nhan tap con cua OpenAPI: kieu viet hoa, object phai co properties."""
    if isinstance(s, list):
        return [_gemini_schema(x) for x in s]
    if not isinstance(s, dict):
        return s
    out = {}
    typ = s.get("type")
    if typ == "object" and not s.get("properties"):
        return {"type": "STRING", "description": (s.get("description", "") + " (truyen duoi dang chuoi JSON)").strip()}
    for k, v in s.items():
        if k in ("additionalProperties", "default", "title"):
            continue
        if k == "type":
            out[k] = str(v).upper()
        elif k in ("properties",):
            out[k] = {kk: _gemini_schema(vv) for kk, vv in v.items()}
        elif k == "items":
            out[k] = _gemini_schema(v)
        else:
            out[k] = v
    if out.get("type") == "ARRAY" and "items" not in out:
        out["items"] = {"type": "STRING"}
    return out


class LLM:
    """Giao dien thong nhat. Tin nhan noi bo:
       {'role':'user','text'} | {'role':'assistant','text','tool_calls':[{id,name,args}],'raw'} |
       {'role':'tool','results':[{id,name,content,is_error}]}"""

    def __init__(self, provider: str, model: str, key: str):
        self.provider, self.model, self.key = provider, model, key
        self.allow_model_fallback = False

    def _with_model_fallback(self, call):
        try:
            return call()
        except APIError as error:
            # Chỉ dùng model kế nhiệm do chính API Gemini chỉ định khi model cũ bị gỡ.
            successor = re.search(r'use models/(gemini-[a-zA-Z0-9.-]+)', str(error))
            if not (self.allow_model_fallback and self.provider == 'gemini' and error.status == 404
                    and successor and successor.group(1) != self.model):
                raise
            self.model = successor.group(1).rstrip('.')
            return call()

    @classmethod
    def from_config(cls, provider: str | None = None, model: str | None = None) -> "LLM":
        """Nhà cung cấp người dùng đã chọn. Mốc 5: KHÔNG tự chuyển sang nhà cung cấp cloud khác khi thiếu key / lỗi
        (khóa cấu hình 'ai_fallback' cũ được giữ nguyên trong config nhưng không còn tự chuyển)."""
        cfg = load_config()
        provider = provider or cfg["provider"]
        key = api_key(provider, cfg)
        if not key:
            env = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}[provider]
            others = [p for p in ("anthropic", "openai", "gemini") if p != provider and api_key(p, cfg)]
            raise RuntimeError(f"Chưa có API key cho {provider}. Đặt biến môi trường {env} hoặc nhập trong Cài đặt "
                               f"(lưu ở ~/.klacut/config.json). Đừng dán key vào chat."
                               + (f" Đã có key: {', '.join(others)} — muốn dùng thì chọn trong Cài đặt (KLACUT không "
                                  "tự chuyển nhà cung cấp)." if others else ""))
        return cls(provider, model or cfg["models"][provider], key)

    # ------------------------------------------------------------ chat
    def chat(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int = 4096) -> dict:
        return self._with_model_fallback(lambda: getattr(self, f"_chat_{self.provider}")(system, messages, tools, max_tokens))

    def _chat_anthropic(self, system, messages, tools, max_tokens):
        msgs = []
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                blocks = ([{"type": "text", "text": m["text"]}] if m.get("text") else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in m.get("tool_calls", [])]
                msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "..."}]})
            else:
                msgs.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"],
                     **({"is_error": True} if r.get("is_error") else {})} for r in m["results"]]})
        body = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": msgs,
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]}
        r = _post(URLS["anthropic"], {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, body)
        text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "args": b.get("input") or {}}
                 for b in r.get("content", []) if b.get("type") == "tool_use"]
        return {"text": text, "tool_calls": calls}

    def _chat_openai(self, system, messages, tools, max_tokens):
        msgs = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                d = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    d["tool_calls"] = [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                                       for c in m["tool_calls"]]
                msgs.append(d)
            else:
                for r in m["results"]:
                    msgs.append({"role": "tool", "tool_call_id": r["id"], "content": r["content"]})
        body = {"model": self.model, "messages": msgs,
                "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                            "parameters": t["parameters"]}} for t in tools]}
        r = _post(URLS["openai"], {"Authorization": f"Bearer {self.key}"}, body)
        msg = r["choices"][0]["message"]
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except Exception:
                args = {}
            calls.append({"id": c["id"], "name": c["function"]["name"], "args": args})
        return {"text": msg.get("content") or "", "tool_calls": calls}

    def _chat_gemini(self, system, messages, tools, max_tokens):
        contents = []
        for m in messages:
            if m["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": m["text"]}]})
            elif m["role"] == "assistant":
                if m.get("raw") and m.get('provider', 'gemini') == 'gemini':
                    contents.append(m["raw"])
                else:
                    parts = ([{'text': m['text']}] if m.get('text') else [])
                    parts += [{'functionCall': {'name': c['name'], 'args': c['args']}}
                              for c in m.get('tool_calls', [])]
                    contents.append({"role": "model", "parts": parts or [{'text': '...'}]})
            else:
                contents.append({"role": "user", "parts": [
                    {"functionResponse": {"name": r["name"], "response": {"result": r["content"]}}} for r in m["results"]]})
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                "tools": [{"functionDeclarations": [
                    {"name": t["name"], "description": t["description"], "parameters": _gemini_schema(t["parameters"])}
                    for t in tools]}]}
        url = f"{URLS['gemini']}/models/{self.model}:generateContent?key={self.key}"
        r = _post(url, {}, body)
        cand = (r.get("candidates") or [{}])[0].get("content") or {"role": "model", "parts": []}
        text = "".join(p.get("text", "") for p in cand.get("parts", []) if "text" in p)
        calls = [{"id": f"g{i}", "name": p["functionCall"]["name"], "args": p["functionCall"].get("args") or {}}
                 for i, p in enumerate(cand.get("parts", [])) if "functionCall" in p]
        return {"text": text, "tool_calls": calls, "raw": cand}

    # ------------------------------------------------------------ vision
    def vision(self, prompt: str, images: list[str]) -> str:
        return self._with_model_fallback(lambda: self._vision(prompt, images))

    def _vision(self, prompt: str, images: list[str]) -> str:
        blobs = []
        for f in images:
            b = Path(f).read_bytes()
            blobs.append((mimetypes.guess_type(f)[0] or "image/jpeg", base64.b64encode(b).decode()))
        if self.provider == "anthropic":
            content = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": d}} for mt, d in blobs]
            content.append({"type": "text", "text": prompt})
            r = _post(URLS["anthropic"], {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                      {"model": self.model, "max_tokens": 1500, "messages": [{"role": "user", "content": content}]})
            return "".join(b.get("text", "") for b in r.get("content", []))
        if self.provider == "openai":
            content = [{"type": "image_url", "image_url": {"url": f"data:{mt};base64,{d}"}} for mt, d in blobs]
            content.append({"type": "text", "text": prompt})
            r = _post(URLS["openai"], {"Authorization": f"Bearer {self.key}"},
                      {"model": self.model, "messages": [{"role": "user", "content": content}]})
            return r["choices"][0]["message"].get("content") or ""
        parts = [{"inlineData": {"mimeType": mt, "data": d}} for mt, d in blobs] + [{"text": prompt}]
        r = _post(f"{URLS['gemini']}/models/{self.model}:generateContent?key={self.key}", {},
                  {"contents": [{"role": "user", "parts": parts}]})
        cand = (r.get("candidates") or [{}])[0].get("content") or {}
        return "".join(p.get("text", "") for p in cand.get("parts", []))


class FallbackLLM:
    """Thử từng provider có key; giữ provider chạy được cho các bước kế tiếp.

    Chỉ thử lại yêu cầu model, không chạy lại công cụ dựng video đã thực thi.
    """
    def __init__(self, clients):
        self.clients = clients
        for client in clients:
            client.allow_model_fallback = True
        self.current = 0
        self.on_switch = None

    @property
    def provider(self):
        return self.clients[self.current].provider

    @property
    def model(self):
        return self.clients[self.current].model

    def _call(self, method, *args, **kwargs):
        order = [self.current] + [i for i in range(len(self.clients)) if i != self.current]
        failed = []
        for index in order:
            client = self.clients[index]
            try:
                result = getattr(client, method)(*args, **kwargs)
            except Exception as error:
                if not can_failover(error):
                    raise
                details = safe_api_diagnostic(error, [getattr(c, 'key', None) for c in self.clients])
                failed.append(f'{client.provider} ({client.model}): {details}')
                continue
            previous = self.provider
            self.current = index
            if self.on_switch and previous != client.provider:
                self.on_switch(previous, client.provider)
            return result
        raise APIError('Chưa hoàn tất bước AI. Lỗi từng nhà cung cấp:\n\n' + '\n\n'.join(failed) +
                       '\n\nPhần dựng cơ bản vẫn được giữ. Kiểm tra tài khoản API/model theo lỗi ở trên.')

    def chat(self, *args, **kwargs):
        return self._call('chat', *args, **kwargs)

    def vision(self, *args, **kwargs):
        return self._call('vision', *args, **kwargs)


# ------------------------------------------------------------------ Gemini: xem VIDEO (cả hình lẫn tiếng)
GEMINI_VIDEO_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-2.5-flash"]


def _gemini_upload(key: str, path: str, mime: str = "video/mp4", timeout: int = 600) -> dict:
    """Files API (resumable): trả về {'name','uri','state'...}; chờ tới khi ACTIVE."""
    from .ai_hub import cost
    size = Path(path).stat().st_size
    base = URLS["gemini"].replace("/v1beta", "")
    cost.guard(f"{base}/upload/v1beta/files", "POST")       # tải lên là một phần của tác vụ trả phí đã duyệt
    req = urllib.request.Request(
        f"{base}/upload/v1beta/files?key={key}", method="POST",
        data=json.dumps({"file": {"display_name": Path(path).name}}).encode(),
        headers={"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                 "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            up_url = r.headers.get("X-Goog-Upload-URL") or r.headers.get("x-goog-upload-url")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini upload lỗi {e.code}: {e.read().decode('utf-8', 'replace')[:800]}")
    if not up_url:
        raise RuntimeError("Gemini không trả về link upload")
    req = urllib.request.Request(up_url, method="POST", data=Path(path).read_bytes(),
                                 headers={"Content-Length": str(size), "X-Goog-Upload-Offset": "0",
                                          "X-Goog-Upload-Command": "upload, finalize"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        f = json.loads(r.read().decode("utf-8")).get("file") or {}
    t0 = time.time()
    while f.get("state") == "PROCESSING" and time.time() - t0 < timeout:
        time.sleep(3)
        with urllib.request.urlopen(f"{URLS['gemini']}/{f['name']}?key={key}", timeout=60) as r:
            f = json.loads(r.read().decode("utf-8"))
    if f.get("state") not in (None, "ACTIVE"):
        raise RuntimeError(f"Gemini xử lý video lỗi: {f.get('state')} {f.get('error') or ''}")
    return f


def gemini_video(prompt: str, video: str, *, key: str | None = None, model: str | None = None,
                 fps: float | None = None, json_mode: bool = True, on_progress=None) -> tuple[str, str]:
    """Cho Gemini xem 1 video + đọc prompt. Trả về (văn bản trả lời, model đã dùng).
    Video < 14MB gửi thẳng; lớn hơn thì upload Files API."""
    cfg = load_config()
    key = key or api_key("gemini", cfg)
    if not key:
        raise APIError("Chưa có Gemini API key. Vào Cài đặt → API key, chọn Gemini và dán key "
                           "(tạo miễn phí tại aistudio.google.com/apikey).")
    size = Path(video).stat().st_size
    say = on_progress or (lambda s: None)
    if size < 14 * 1024 * 1024:             # base64 phình 33%, giới hạn yêu cầu ~20MB
        part = {"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(Path(video).read_bytes()).decode()}}
    else:
        say("Đang tải video lên Gemini…")
        f = _gemini_upload(key, video)
        part = {"fileData": {"mimeType": f.get("mimeType") or "video/mp4", "fileUri": f["uri"]}}
    if fps:
        part["videoMetadata"] = {"fps": fps}
    # Mốc 5: chỉ 1 model đã chọn (không tự thử model khác — mỗi lần thử có thể tính phí)
    models = [model or cfg.get("ref_model") or (cfg.get("models") or {}).get("gemini") or GEMINI_VIDEO_MODELS[0]]
    gen = {"temperature": 0.4, "maxOutputTokens": 8192}
    if json_mode:
        gen["responseMimeType"] = "application/json"
    last = None
    for m in [x for i, x in enumerate(models) if x and x not in models[:i]]:
        body = {"contents": [{"role": "user", "parts": [part, {"text": prompt}]}], "generationConfig": gen}
        say(f"Gemini ({m}) đang xem video…")
        try:
            r = _post(f"{URLS['gemini']}/models/{m}:generateContent?key={key}", {}, body)
        except RuntimeError as e:
            last = e
            s = str(e)
            if "videoMetadata" in s or "video_metadata" in s:
                part.pop("videoMetadata", None)
                try:
                    r = _post(f"{URLS['gemini']}/models/{m}:generateContent?key={key}", {}, body)
                except RuntimeError as e2:
                    last = e2
                    continue
            elif any(k in s for k in ("404", "not found", "NOT_FOUND", "not supported", "is not available")):
                raise APIError(f"Gemini không có / không cho dùng model {m}. Chọn model khác trong Cài đặt "
                               f"(không tự thử model khác). Chi tiết: {safe_api_diagnostic(e, [key])}") from e
            else:
                raise
        cand = (r.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        if text.strip():
            return text, m
        last = RuntimeError(f"Gemini không trả lời (finishReason={cand.get('finishReason')})")
    raise last or RuntimeError("Gemini lỗi")
