"""KIỂM SOÁT CHI PHÍ (Mốc 5, Phase 3): MỌI request cloud có thể tính phí phải đi qua cổng này.

- Mỗi tác vụ trả phí là một PaidTask (nhà cung cấp, model, mục đích, dữ liệu gửi, đơn vị tính, ước tính, cảnh báo)
  -> người dùng duyệt RIÊNG (Đồng ý / Hủy). Không có ngân sách cố định, nhưng KHÔNG BAO GIỜ tự phát sinh phí.
- Duyệt xong được một "vé" (Ticket) giới hạn số request; hết vé / không có vé -> PaidNotApproved, không gửi gì.
- Không tự gửi lại khi không chắc request trước đã được xử lý (timeout sau khi gửi) -> tránh trả phí 2 lần.
- Sổ ghi (ledger) ~/.klacut/ai_usage/ledger.jsonl: thời điểm, nhà cung cấp, model, mục đích, đơn vị, quyết định,
  số request đã gửi, kết quả. KHÔNG ghi API key, KHÔNG ghi nội dung gửi đi.
"""
from __future__ import annotations

import contextvars
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..util import home_dir

PAID_HOSTS = {"api.anthropic.com": "anthropic", "api.openai.com": "openai",
              "generativelanguage.googleapis.com": "gemini", "api.elevenlabs.io": "elevenlabs"}
PROVIDER_NAME = {"anthropic": "Anthropic (Claude)", "openai": "OpenAI", "gemini": "Google Gemini",
                 "elevenlabs": "ElevenLabs"}


class PaidNotApproved(RuntimeError):
    """Request trả phí bị chặn: chưa duyệt / bị từ chối / vé đã dùng hết. KHÔNG có dữ liệu nào được gửi."""


@dataclass
class PaidTask:
    provider: str                       # anthropic | openai | gemini | elevenlabs
    model: str
    purpose: str                        # mục đích, tiếng Việt
    data: str                           # dữ liệu dự kiến gửi (mô tả, không chứa nội dung riêng tư đầy đủ)
    units: str                          # số ký tự / token / thời lượng / đơn vị tính phí
    estimate: str | None = None         # chi phí ước tính (chỉ khi có dữ liệu đáng tin cậy)
    warning: str | None = None          # cảnh báo khi không tính chính xác được
    max_requests: int = 1               # số request tối đa vé này cho phép
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def summary(self) -> str:
        lines = [f"Nhà cung cấp: {PROVIDER_NAME.get(self.provider, self.provider)}", f"Model: {self.model}",
                 f"Mục đích: {self.purpose}", f"Dữ liệu gửi đi: {self.data}", f"Đơn vị tính: {self.units}",
                 f"Chi phí ước tính: {self.estimate or 'không xác định chính xác'}",
                 f"Số request tối đa: {self.max_requests}"]
        if self.warning:
            lines.append(f"Lưu ý: {self.warning}")
        return "\n".join(lines)


class Ticket:
    def __init__(self, task: PaidTask):
        self.task = task
        self.used = 0
        self.lock = threading.Lock()
        self.sent: list[dict] = []
        self.actual: dict = {}               # chi phí THỰC TẾ do nhà cung cấp trả về (token / ký tự), không quy ra tiền
        self.outcome = "ok"                  # ok | error | unknown (đã gửi nhưng không biết có bị tính phí không)

    def take(self, provider: str, url: str, model: str | None = None) -> int:
        with self.lock:
            if provider != self.task.provider:
                _log("blocked", self.task, reason=f"request tới {provider} khác nhà cung cấp đã duyệt")
                raise PaidNotApproved(f"Đã duyệt {PROVIDER_NAME.get(self.task.provider)} nhưng request đi tới "
                                      f"{PROVIDER_NAME.get(provider, provider)} — chặn, không gửi")
            if model and self.task.model and model != self.task.model:
                _log("blocked", self.task, reason=f"model {model} khác model đã duyệt")
                raise PaidNotApproved(f"Đã duyệt model {self.task.model} nhưng request dùng {model} — chặn, không gửi")
            if self.used >= self.task.max_requests:
                _log("blocked", self.task, reason="hết số request đã duyệt")
                raise PaidNotApproved(f"Đã dùng hết {self.task.max_requests} request được duyệt cho "
                                      f"'{self.task.purpose}' — cần duyệt lại, không gửi thêm")
            self.used += 1
            self.sent.append({"n": self.used, "endpoint": _endpoint(url), "t": time.strftime("%H:%M:%S")})
            _log("processing", self.task, request=self.used, endpoint=_endpoint(url))
            return self.used

    def add_actual(self, **units) -> None:
        with self.lock:
            for k, v in units.items():
                if isinstance(v, (int, float)):
                    self.actual[k] = self.actual.get(k, 0) + v


_ACTIVE: contextvars.ContextVar[Ticket | None] = contextvars.ContextVar("klacut_paid_ticket", default=None)
_APPROVER = {"fn": None}
_LOCK = threading.Lock()


def _endpoint(url: str) -> str:
    """Đường dẫn API không kèm query (key Gemini nằm trong query -> bỏ hết)."""
    u = url.split("?", 1)[0]
    return re.sub(r"^https?://", "", u)[:160]


def provider_of(url: str) -> str | None:
    host = re.sub(r"^https?://", "", url).split("/", 1)[0].split(":", 1)[0].lower()
    return PAID_HOSTS.get(host)


def ledger_path() -> Path:
    d = home_dir() / "ai_usage"
    d.mkdir(parents=True, exist_ok=True)
    return d / "ledger.jsonl"


def _log(event: str, task: PaidTask, **extra) -> None:
    row = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event,
           **{k: v for k, v in asdict(task).items() if k not in ("data",)}, **extra}
    with _LOCK, ledger_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def set_approver(fn) -> None:
    """Giao diện đăng ký hộp thoại duyệt: fn(PaidTask) -> bool. Không đăng ký = mọi tác vụ trả phí bị từ chối."""
    _APPROVER["fn"] = fn


def _unknown_before(task: PaidTask) -> str | None:
    """Lần trước cùng nhà cung cấp + mục đích kết thúc 'không rõ trạng thái' -> phải báo trước khi gửi lại."""
    try:
        lines = ledger_path().read_text(encoding="utf-8").splitlines()[-400:]
    except OSError:
        return None
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("event") in ("completed", "error", "unknown") and r.get("provider") == task.provider \
                and r.get("purpose") == task.purpose:
            return r.get("t") if r.get("event") == "unknown" else None
    return None


def request_approval(task: PaidTask, approver=None) -> Ticket:
    """Hỏi duyệt RIÊNG tác vụ này qua hộp thoại của giao diện (hoặc terminal CLI). Không có ai duyệt / đóng hộp thoại /
    không trả lời -> HỦY. Lệnh chạy nền, agent, MCP KHÔNG tự đồng ý được (không có tham số nào bỏ qua bước này)."""
    t_prev = _unknown_before(task)
    if t_prev:
        task.warning = (f"LẦN TRƯỚC ({t_prev}) yêu cầu cùng loại đã gửi đi nhưng KHÔNG RÕ có hoàn tất / bị tính phí "
                        "hay chưa (hết thời gian chờ / mất kết nối). Gửi lại có thể bị tính phí lần nữa. "
                        + (task.warning or ""))
    fn = approver or _APPROVER["fn"]
    if fn is None:
        _log("blocked", task, reason="không có giao diện duyệt")
        raise PaidNotApproved(f"'{task.purpose}' cần gọi {PROVIDER_NAME.get(task.provider, task.provider)} "
                              "(có thể tính phí) nhưng không có ai duyệt — không gửi. Hãy chạy từ giao diện KLACUT.")
    try:
        ok = fn(task) is True
    except Exception as e:                      # hộp thoại lỗi -> coi như HỦY
        ok = False
        _log("denied", task, how="dialog_error", reason=type(e).__name__)
        raise PaidNotApproved(f"Hộp thoại duyệt lỗi ({type(e).__name__}) — coi như Hủy, không gửi") from e
    _log("approved" if ok else "denied", task, how="dialog")
    if not ok:
        raise PaidNotApproved(f"Bạn đã từ chối: {task.purpose} — không gửi request nào")
    return Ticket(task)


def _redact(msg: str) -> str:
    from ..llm import safe_api_diagnostic
    return safe_api_diagnostic(RuntimeError(msg))[:300]


@contextmanager
def use(ticket: Ticket):
    """Trong khối này các request trả phí dùng vé đã duyệt. Kết thúc ghi: completed / error / unknown."""
    tok = _ACTIVE.set(ticket)
    t0 = time.time()
    reason = None
    try:
        yield ticket
    except BaseException as e:
        if ticket.outcome == "ok":
            ticket.outcome = "error"
        reason = f"{type(e).__name__}: {_redact(str(e))}"
        raise
    finally:
        _ACTIVE.reset(tok)
        ev = {"ok": "completed"}.get(ticket.outcome, ticket.outcome)
        _log(ev, ticket.task, requests_sent=ticket.used, seconds=round(time.time() - t0, 1),
             actual=ticket.actual or None, reason=reason, endpoints=ticket.sent[:20])


def mark_unknown() -> None:
    """Request đã gửi đi nhưng không nhận được trả lời (hết giờ / mất kết nối giữa chừng)."""
    t = _ACTIVE.get()
    if t is not None:
        t.outcome = "unknown"


def record_actual(**units) -> None:
    """Số liệu THỰC TẾ nhà cung cấp trả về (token vào/ra, ký tự bị trừ...). Không tự tính ra tiền."""
    t = _ACTIVE.get()
    if t is not None:
        t.add_actual(**units)


def usage_from_response(provider: str, r: dict) -> dict:
    """Đọc số token thực tế trong phản hồi (nếu nhà cung cấp có trả)."""
    if not isinstance(r, dict):
        return {}
    if provider == "gemini":
        u = r.get("usageMetadata") or {}
        return {"input_tokens": u.get("promptTokenCount"), "output_tokens": u.get("candidatesTokenCount")}
    if provider == "anthropic":
        u = r.get("usage") or {}
        return {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")}
    if provider == "openai":
        u = r.get("usage") or {}
        return {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens")}
    return {}


@contextmanager
def paid(task: PaidTask, approver=None):
    """Duyệt + dùng vé trong một khối: with paid(PaidTask(...)): ... gọi API ..."""
    t = request_approval(task, approver)
    with use(t):
        yield t


def guard(url: str, method: str = "POST", model: str | None = None) -> None:
    """Gọi NGAY TRƯỚC mỗi request ra mạng. Request tới nhà cung cấp trả phí mà không có vé -> chặn."""
    prov = provider_of(url)
    if prov is None or free_ok(url, method):              # liệt kê model / hạn mức / giọng / lịch sử: không tính phí
        return
    t = _ACTIVE.get()
    if t is None:
        _log("blocked", PaidTask(prov, model or "?", "request không có phê duyệt", _endpoint(url), "?"),
             reason="không có vé duyệt")
        raise PaidNotApproved(f"Chặn request tới {PROVIDER_NAME.get(prov, prov)} ({_endpoint(url)}): chưa được duyệt "
                              "chi phí — không gửi")
    t.take(prov, url, model)


def free_ok(url: str, method: str = "GET") -> bool:
    """Request KHÔNG tính phí theo tài liệu nhà cung cấp: liệt kê model, hạn mức tài khoản, danh sách giọng, lịch sử
    (chỉ GET). Chỉ chạy khi người dùng bấm kiểm tra / mở danh sách."""
    e = _endpoint(url)
    return method == "GET" and bool(re.search(r"(/v1beta/models|/v1/models|/v1/user/subscription|/v1/user$|/v[12]/voices"
                                              r"|/v1/history)(/[^/:]*){0,2}$", e))


def estimate_tokens(text_chars: int, images: int = 0, video_s: float = 0.0, audio_s: float = 0.0) -> int:
    """Ước lượng token THÔ (≈ 4 ký tự / token; ảnh ≈ 1.300 token; video ≈ 290 token/giây) — chỉ để hình dung
    khối lượng, không phải hóa đơn."""
    return int(text_chars / 4 + images * 1300 + video_s * 290 + audio_s * 32)


def llm_task(provider: str, model: str, purpose: str, data: str, chars: int = 0, images: int = 0,
             video_s: float = 0.0, max_requests: int = 1, out_tokens: int = 0) -> PaidTask:
    """PaidTask cho gọi mô hình ngôn ngữ / thị giác: đơn vị = token (ước lượng thô, ghi rõ là ước lượng)."""
    tok = estimate_tokens(chars, images, video_s)
    units = f"≈ {tok:,} token gửi vào" + (f" (mỗi lượt), tối đa {max_requests} lượt" if max_requests > 1 else "") \
        + (f" + tới {out_tokens:,} token trả lời" if out_tokens else "")
    return PaidTask(provider, model, purpose, data, units, estimate=None,
                    warning="Số token là ước lượng thô; KLACUT không có bảng giá chính thức đã xác minh nên KHÔNG "
                            "quy ra tiền — xem bảng giá hiện hành của nhà cung cấp.", max_requests=max_requests)


def ensure(task: PaidTask):
    """Dùng vé đang có nếu đúng nhà cung cấp + model (tác vụ con trong một tác vụ đã duyệt), nếu không thì hỏi duyệt."""
    t = _ACTIVE.get()
    if t is not None and t.task.provider == task.provider and t.task.model == task.model:
        @contextmanager
        def _same():
            yield t
        return _same()
    return paid(task)


DEFAULT_TIMEOUTS = {"gemini": 600, "anthropic": 300, "openai": 300, "elevenlabs": 120}


def timeout_for(provider: str) -> int:
    """Thời gian chờ (giây) cho request cloud — chỉnh được ở AI & Chi phí (config 'ai_timeouts')."""
    from ..util import load_config
    v = (load_config().get("ai_timeouts") or {}).get(provider)
    try:
        return max(10, min(1800, int(v))) if v else DEFAULT_TIMEOUTS.get(provider, 300)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUTS.get(provider, 300)
