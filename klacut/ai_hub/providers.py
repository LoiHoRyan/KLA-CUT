"""AI PROVIDER MANAGER (Mốc 5, Phase 1): một danh sách duy nhất các nguồn AI THẬT SỰ có trong KLACUT.

Mỗi provider khai báo: tên, chạy ở đâu (local / máy AI / cloud), có tính phí không, các TÁC VỤ thật sự được code
KLACUT dùng (không liệt kê khả năng chưa tích hợp), model thực tế, giới hạn đầu vào, cách xác thực, chi phí (nếu biết
chắc), timeout, có hủy được không. status(): đọc trạng thái KHÔNG tốn phí. Không gọi cloud tính phí ở đây.
check(): kiểm tra kết nối chủ động (chỉ endpoint miễn phí: liệt kê model / hạn mức), chỉ chạy khi người dùng bấm.
"""
from __future__ import annotations

import json
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

TASKS = {
    "video_understanding": "Đọc hiểu video / khung hình",
    "script": "Viết / phân tích kịch bản, trợ lý dựng (chat)",
    "tts": "Tạo giọng đọc",
    "captions": "Phụ đề (chép lời từ tiếng)",
    "caption_cards": "Thẻ chữ / nhấn mạnh phụ đề bằng AI",
    "media_search": "Tìm tư liệu",
    "image_gen": "Tạo ảnh",
    "video_gen": "Tạo video",
}
STATES = {"ready": "Sẵn sàng", "not_connected": "Chưa kết nối", "no_key": "Chưa có API key", "error": "Lỗi",
          "unchecked": "Có key — chưa kiểm tra kết nối", "missing": "Chưa cài"}


@dataclass
class Provider:
    id: str
    name: str
    where: str                      # local | ai_server | cloud
    paid: bool
    tasks: dict                     # tác vụ -> mô tả đúng cách KLACUT dùng
    limits: str = ""
    auth: str = ""
    cost: str = ""
    timeout_s: float = 0
    cancellable: str = ""
    models: list = field(default_factory=list)
    state: str = "unchecked"
    detail: str = ""
    checked: str | None = None

    def row(self) -> dict:
        return {"id": self.id, "name": self.name, "where": self.where, "paid": self.paid, "tasks": self.tasks,
                "models": self.models, "state": self.state, "state_label": STATES.get(self.state, self.state),
                "detail": self.detail, "limits": self.limits, "auth": self.auth, "cost": self.cost,
                "timeout_s": self.timeout_s, "cancellable": self.cancellable, "checked": self.checked}


def _cfg():
    from ..util import load_config
    return load_config()


# ------------------------------------------------------------------ từng provider
def p_local() -> Provider:
    from ..util import find_binary
    p = Provider("local_signal", "AI LOCAL – đo tín hiệu (FFmpeg / OpenCV)", "local", False,
                 {"video_understanding": "nhịp cắt, chuyển cảnh, màu, chuyển động, BPM / beat (Mốc 4)"},
                 limits="video tới 600 s mỗi lần học phong cách", auth="không cần", cost="miễn phí",
                 timeout_s=0, cancellable="có (nút Hủy khi học phong cách)", models=["ffmpeg", "numpy", "opencv"])
    try:
        find_binary("ffmpeg")
        p.state, p.detail = "ready", "FFmpeg có sẵn"
    except Exception as e:                        # thiếu ffmpeg -> báo rõ
        p.state, p.detail = "missing", str(e)[:200]
    return p


def p_ollama() -> Provider:
    from ..quickedit import deep as DP
    st = DP.settings()
    p = Provider("ollama_vl", "Qwen3-VL qua Ollama (máy này)", "local", False,
                 {"video_understanding": "mô tả cảnh cho Dựng nhanh; đọc phụ đề / bố cục khi học phong cách"},
                 limits="ngữ cảnh 4096 token: tối đa 3 khung / lần (đo thật Mốc 4)", auth="không cần",
                 cost="miễn phí (GPU máy này, ~7 GB VRAM)", timeout_s=st["vl_timeout"],
                 cancellable="có, qua hàng đợi GPU", models=[st["vl_model"]])
    chk = DP.ollama_check(timeout=3)
    if not chk.get("ok"):
        p.state, p.detail = ("not_connected" if "kết nối" in str(chk.get("error")) else "missing"), str(chk.get("error"))
    else:
        p.state = "ready"
        p.detail = f"Ollama {chk['url']} · đã có {st['vl_model']}" + (" · đang nạp trong VRAM" if DP.ollama_loaded() else "")
    return p


def p_whisper() -> Provider:
    from ..transcribe import cuda_available
    name = _cfg().get("whisper_model", "large-v3-turbo")
    p = Provider("whisper", "Whisper (faster-whisper, máy này)", "local", False,
                 {"captions": "chép lời tiếng gốc / file giọng thành phụ đề", "script": "chia câu file lời đọc có sẵn"},
                 limits="đoạn tới 600 s mỗi lần học phong cách", auth="không cần", cost="miễn phí (~1,5 GB VRAM)",
                 timeout_s=900, cancellable="có, qua hàng đợi GPU", models=[name])
    try:
        from faster_whisper.utils import download_model
        path = download_model(name, local_files_only=True)        # chỉ tìm trong máy, không tải
        p.state, p.detail = "ready", f"model có sẵn trong máy · {'GPU' if cuda_available() else 'CPU'}"
        p.models = [f"{name} ({path.split('snapshots')[0][-60:] if 'snapshots' in path else 'local'})"]
    except ImportError:
        p.state, p.detail = "missing", "chưa cài faster-whisper"
    except Exception as e:                        # chưa có model trong máy (không tự tải)
        p.state, p.detail = "missing", f"chưa có model {name} trong máy ({type(e).__name__}) — KLACUT không tự tải"
    return p


def p_render() -> Provider:
    from .. import voice_v2 as V2
    st = V2.settings()
    p = Provider("render_server", "AI Render Server (" + st["mode_name"] + ")", "ai_server", False,
                 {"tts": "chạy KLACUT Voice V2 / V3 / V4 (máy này 127.0.0.1:8770 hoặc máy phụ)"},
                 limits="1 tác vụ GPU / lần, có nhường GPU (Mốc 3)", auth="token riêng trong ~/.klacut (không in ra)",
                 cost="miễn phí", timeout_s=900, cancellable="có (hàng đợi job)", models=[])
    s = V2.status()
    if s.get("ok"):
        p.state = "ready"
        p.models = (s.get("health") or {}).get("operations") or []
        p.detail = f"{st['url']} trả lời /health"
    else:
        p.state, p.detail = "not_connected", str(s.get("error") or "")[:200]
    return p


def p_voices() -> list[Provider]:
    from .. import tts_hub as H
    out = []
    for eid in ("voice_v2", "voice_v3", "voice_v4", "lora120"):
        e = H.ENGINES.get(eid)
        if e is None:
            continue
        p = Provider(eid, e.name, "ai_server" if eid != "lora120" else "local", False,
                     {"tts": "tạo giọng đọc tiếng Việt (Voice Studio, Dựng theo lời thoại)"},
                     limits="1 câu / request, nhiều câu chạy liền trong 1 lượt GPU", auth="không cần",
                     cost="miễn phí", timeout_s=900, cancellable="có", models=[eid])
        try:
            s = e.status()
            p.state, p.detail = s.get("state", "error"), str(s.get("detail") or "")[:200]
        except Exception as ex:                   # trạng thái lỗi -> hiện nguyên nhân
            p.state, p.detail = "error", f"{type(ex).__name__}: {ex}"[:200]
        out.append(p)
    return out


def p_edge() -> Provider:
    try:
        import edge_tts  # noqa: F401
        ok = True
    except ImportError:
        ok = False
    return Provider("edge_tts", "edge-tts (giọng Microsoft online)", "cloud", False,
                    {"tts": "giọng đọc cũ (tts.py) khi chọn tts_provider=edge"}, limits="cần Internet",
                    auth="không cần key", cost="miễn phí (dịch vụ online của Microsoft)", timeout_s=120,
                    cancellable="không", models=[_cfg().get("tts_voice") or "vi-VN-HoaiMyNeural"],
                    state="ready" if ok else "missing", detail="đã cài" if ok else "chưa cài edge-tts")


def p_hunter() -> Provider:
    try:
        import yt_dlp  # noqa: F401
        ok = True
    except ImportError:
        ok = False
    return Provider("media_hunter", "Media Hunter (YouTube / TikTok / Facebook / Instagram)", "cloud", False,
                    {"media_search": "tìm + tải tư liệu bằng yt-dlp / trình duyệt (không đăng nhập hộ)"},
                    limits="tùy nền tảng, không vượt DRM", auth="phiên trình duyệt của bạn (nếu có)",
                    cost="miễn phí", timeout_s=60, cancellable="có", models=["yt-dlp"],
                    state="ready" if ok else "missing", detail="đã có yt-dlp" if ok else "chưa có yt-dlp (không tự cài)")


CLOUD_META = {
    "gemini": ("Google Gemini (cloud)", {"video_understanding": "xem video tham chiếu (hình + tiếng)",
                                         "script": "trợ lý dựng / bước AI thêm chữ & đồ họa",
                                         "caption_cards": "thẻ chữ AI"},
               "video ≤ 14 MB gửi thẳng, lớn hơn tải lên Files API", "token vào / ra"),
    "anthropic": ("Anthropic Claude (cloud)", {"script": "trợ lý dựng (chat) / bước AI thêm chữ & đồ họa",
                                               "caption_cards": "thẻ chữ AI"},
                  "ảnh (không xem video)", "token vào / ra"),
    "openai": ("OpenAI (cloud)", {"script": "trợ lý dựng (chat) / bước AI thêm chữ & đồ họa",
                                  "caption_cards": "thẻ chữ AI"}, "ảnh (không xem video)", "token vào / ra"),
}


def p_cloud_llm(pid: str) -> Provider:
    from ..util import api_key
    cfg = _cfg()
    name, tasks, lim, unit = CLOUD_META[pid]
    model = (cfg.get("models") or {}).get(pid)
    if pid == "gemini" and cfg.get("ref_model"):
        model = f"{model} (xem video: {cfg['ref_model']})"
    p = Provider(pid, name, "cloud", True, tasks, limits=lim,
                 auth="API key trong ~/.klacut/config.json hoặc biến môi trường (không in ra)",
                 cost=f"tính theo {unit} — giá theo bảng giá hiện hành của nhà cung cấp (KLACUT không tự tính tiền)",
                 timeout_s=300 if pid != "gemini" else 600, cancellable="không hủy được khi đã gửi (chỉ hủy trước khi duyệt)",
                 models=[model] if model else [])
    if not api_key(pid, cfg):
        p.state, p.detail = "no_key", "chưa có API key"
    else:
        p.state, p.detail = "unchecked", "có key — chưa kiểm tra kết nối (bấm Kiểm tra: chỉ liệt kê model, không tính phí)"
    return p


def p_elevenlabs() -> Provider:
    from ..tts_hub import elevenlabs as EL
    p = Provider("elevenlabs", "ElevenLabs (cloud)", "cloud", True,
                 {"tts": "tạo giọng đọc (Voice Studio, Dựng theo lời thoại)"},
                 limits="eleven_v3 5.000 ký tự / request; flash_v2_5 40.000 (theo tài liệu ElevenLabs)",
                 auth="API key mã hóa Windows DPAPI ở ~/.klacut/secrets (không in ra)",
                 cost="trừ ký tự (credit) theo gói, hệ số theo model lấy từ API ElevenLabs",
                 timeout_s=EL.POST_TIMEOUT, cancellable="không hủy được khi đã gửi; không tự gửi lại", models=[])
    if not EL.has_key():
        p.state, p.detail = "no_key", "chưa nhập API key"
    else:
        p.state, p.detail = "unchecked", "có key — chưa kiểm tra kết nối (bấm Kiểm tra: chỉ đọc hạn mức, không tính phí)"
    return p


def all_providers() -> list[Provider]:
    out = [p_local(), p_ollama(), p_whisper(), p_render()] + p_voices() + [p_edge(), p_hunter()]
    out += [p_cloud_llm(x) for x in ("gemini", "anthropic", "openai")] + [p_elevenlabs()]
    return out


def get(pid: str) -> Provider:
    for p in all_providers():
        if p.id == pid:
            return p
    raise KeyError(f"Không có provider '{pid}'")


# ------------------------------------------------------------------ kiểm tra kết nối (endpoint MIỄN PHÍ)
def _get_json(url: str, headers: dict, timeout: float = 15) -> dict:
    from . import cost
    cost.guard(url, "GET")                      # chỉ cho qua endpoint liệt kê / hạn mức (không tính phí)
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def check(pid: str) -> dict:
    """Kiểm tra kết nối CHỦ ĐỘNG. Cloud: chỉ GET liệt kê model / hạn mức (không tạo nội dung, không tính phí)."""
    from ..util import api_key
    p = get(pid)
    t0 = time.time()
    try:
        if pid == "gemini":
            from ..llm import URLS
            k = api_key("gemini")
            if not k:
                raise RuntimeError("chưa có API key")
            d = _get_json(f"{URLS['gemini']}/models?pageSize=200&key={k}", {})
            names = [m["name"].split("/", 1)[-1] for m in d.get("models", [])
                     if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            p.models = [m for m in p.models] + [f"có quyền: {len(names)} model"]
            want = (_cfg().get("models") or {}).get("gemini")
            p.state = "ready" if want in names else "error"
            p.detail = (f"key hợp lệ · model {want} {'có' if want in names else 'KHÔNG có'} trong danh sách"
                        + ("" if want in names else f" (có: {', '.join(sorted(names)[:8])}…)"))
            p.available = sorted(names)
        elif pid in ("anthropic", "openai"):
            k = api_key(pid)
            if not k:
                raise RuntimeError("chưa có API key")
            if pid == "anthropic":
                d = _get_json("https://api.anthropic.com/v1/models?limit=100",
                              {"x-api-key": k, "anthropic-version": "2023-06-01"})
            else:
                d = _get_json("https://api.openai.com/v1/models", {"Authorization": f"Bearer {k}"})
            names = [m.get("id") for m in d.get("data", [])]
            want = (_cfg().get("models") or {}).get(pid)
            p.state = "ready" if want in names else "error"
            p.detail = f"key hợp lệ · model {want} {'có' if want in names else 'KHÔNG có'} trong danh sách ({len(names)} model)"
            p.available = sorted(n for n in names if n)
        elif pid == "elevenlabs":
            from .. import tts_hub as H
            s = H.engine("elevenlabs").check()
            p.state, p.detail = s.get("state", "error"), s.get("detail", "")
        else:
            return p.row()                       # local: status() đã là trạng thái thật
    except urllib.error.HTTPError as e:
        from ..llm import safe_api_diagnostic
        from ..util import api_key as ak
        body = e.read().decode("utf-8", "replace")[:300]
        p.state = "error"
        p.detail = ("API key sai / không có quyền" if e.code in (401, 403) else f"HTTP {e.code}") + ": " + \
            safe_api_diagnostic(RuntimeError(body), [ak(x) for x in ("gemini", "anthropic", "openai")])
    except Exception as e:                      # mạng / key: báo nguyên nhân, không thử provider khác
        from ..llm import safe_api_diagnostic
        p.state, p.detail = "not_connected", safe_api_diagnostic(e)
    p.checked = time.strftime("%Y-%m-%d %H:%M:%S")
    r = p.row()
    r["check_seconds"] = round(time.time() - t0, 1)
    if getattr(p, "available", None):
        r["available_models"] = p.available[:200]
    return r


def supports(pid: str, task: str) -> bool:
    return task in get(pid).tasks
