"""Bước 1 — nhận diện sản phẩm từ ảnh mẫu bằng Gemini (key có sẵn trong KLACUT) -> đặc điểm + từ khóa vi/en/zh.
Chỉ gọi Gemini (không tự chuyển sang nhà cung cấp khác: người dùng chọn Gemini). 1 lần gọi / bộ ảnh; kết quả lưu vào
metadata.json, cùng bộ ảnh thì dùng lại (không tốn token)."""
from __future__ import annotations

import hashlib
import re
import time

from .library import TOPICS, Product

PROMPT = """Bạn là chuyên gia nhận diện sản phẩm bán hàng online. Xem {n} ảnh của CÙNG MỘT sản phẩm.
Thông tin người bán cung cấp (có thể trống): tên="{name}", mã="{code}", chủ đề="{topic}".
Trả về DUY NHẤT một JSON (không giải thích), đúng khóa:
{{"loai": "loại sản phẩm (tiếng Việt)", "mau_sac": ["..."], "kieu_dang": "...", "hoa_tiet": "...",
 "logo": "logo/thương hiệu nhìn thấy, hoặc rỗng", "chu_tren_sp": "chữ đọc được trên sản phẩm, hoặc rỗng",
 "dac_diem": ["đặc điểm phân biệt 1", "..."], "chu_de": "thoi_trang|gia_dung|the_thao|khac",
 "tu_khoa": {{"vi": ["3-6 cụm tìm kiếm tiếng Việt"], "en": ["3-6 cụm tiếng Anh"], "zh": ["2-4 cụm tiếng Trung giản thể, chỉ khi hợp (vd. hàng Trung Quốc), không thì []"]}},
 "thuong_hieu_de_nham": ["2-5 thương hiệu KHÁC cùng loại sản phẩm, bao bì/kiểu dáng dễ nhầm với sản phẩm này"],
 "dong_sp": ["CHỈ tên dòng / phiên bản in nổi bật trên bao bì, MỖI TÊN 1 phần tử, không gồm tên thương hiệu (vd. ["Pure", "Tinh Khôi"] hoặc ["Một Lần Xả", "Hương Gió Xuân"]); KHÔNG đưa công dụng / đối tượng / lời quảng cáo (vd. 'cho da nhạy cảm', 'đậm đặc', 'cho bé', 'thơm lâu'); không rõ thì []"],
 "khung_sp": [[ymin, xmin, ymax, xmax], ...] (MỖI ẢNH 1 khung, theo thứ tự ảnh, tọa độ 0-1000, ôm sát sản phẩm chính; nhiều sản phẩm giống nhau thì ôm 1 cái rõ nhất),
 "do_chac": 0.0}}
Không bịa logo/chữ nếu không đọc được. Từ khóa ngắn (2-6 từ), hợp để tìm video review / quay sản phẩm."""


class _GeminiFlash:
    """Gemini, ưu tiên bản flash (rẻ, nhanh — đủ cho nhận diện ảnh). Model bị ngừng (404), quá tải (429/5xx) hay quá
    90 s không trả lời -> thử model sau; ghi lại từng lần thử để báo rõ."""
    provider = "gemini"
    TIMEOUT = 90

    def __init__(self, key: str, models: list[str]):
        self.key, self.models, self.model, self.attempts = key, models, models[0], []

    def vision(self, prompt, images):
        import base64
        import mimetypes
        import re
        from pathlib import Path

        from ..llm import URLS, APIError, _post
        parts = [{"inlineData": {"mimeType": mimetypes.guess_type(f)[0] or "image/jpeg",
                                 "data": base64.b64encode(Path(f).read_bytes()).decode()}} for f in images]
        body = {"contents": [{"role": "user", "parts": parts + [{"text": prompt}]}]}
        queue = list(self.models)
        while queue:
            m = queue.pop(0)
            t0 = time.time()
            try:
                r = _post(f"{URLS['gemini']}/models/{m}:generateContent?key={self.key}", {}, body, timeout=self.TIMEOUT)
                cand = (r.get("candidates") or [{}])[0].get("content") or {}
                txt = "".join(p.get("text", "") for p in cand.get("parts", []))
                self.attempts.append({"model": m, "ok": True, "seconds": round(time.time() - t0, 1)})
                self.model = m
                _remember_model(m)
                return txt
            except APIError as e:
                self.attempts.append({"model": m, "ok": False, "status": e.status, "seconds": round(time.time() - t0, 1)})
                if e.status == 404:
                    succ = re.search(r"use models/(gemini-[a-zA-Z0-9.-]+)", str(e))
                    raise RuntimeError(f"Gemini không còn model {m}" + (f" — Google đề xuất {succ.group(1).rstrip('.')}; "
                                       "đổi trong Cài đặt (KLACUT không tự đổi model)" if succ else "")) from e
                raise
            except (TimeoutError, OSError) as e:      # không tự thử lại (có thể đã bị tính phí)
                self.attempts.append({"model": m, "ok": False, "error": type(e).__name__, "seconds": round(time.time() - t0, 1)})
                raise
        raise RuntimeError("Gemini không trả lời được (đã thử: " + ", ".join(
            f"{a['model']} {a.get('status') or a.get('error')}" for a in self.attempts) + ")")


def _state_file():
    from .library import root
    return root() / ".hunter_state.json"


def _remember_model(m: str) -> None:
    """Nhớ model vừa chạy được -> lần sau thử trước (bỏ qua model đang quá tải / chậm)."""
    import json
    try:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"gemini_model": m}), encoding="utf-8")
    except OSError:
        pass                                             # chỉ là gợi ý thứ tự, ghi lỗi không ảnh hưởng kết quả


def _last_model() -> str | None:
    import json
    try:
        return json.loads(_state_file().read_text(encoding="utf-8")).get("gemini_model")
    except (OSError, ValueError):
        return None


def _llm():
    from ..llm import GEMINI_VIDEO_MODELS, api_key, load_config
    cfg = load_config()
    key = api_key("gemini", cfg)
    if not key:
        raise RuntimeError("Chưa có API key Gemini (Cài đặt -> AI). Bước nhận diện cần Gemini.")
    # Mốc 5: đúng 1 model (cấu hình hunter_model, nếu không thì model Gemini chung) — không tự thử model khác
    model = cfg.get("hunter_model") or (cfg.get("models") or {}).get("gemini") or GEMINI_VIDEO_MODELS[0]
    return _GeminiFlash(key, [model])


def analyze(p: Product, force: bool = False, llm=None) -> dict:
    from ..reference import _parse_json
    d = p.load()
    refs = p.reference_paths()
    if not refs:
        raise RuntimeError("Chưa có ảnh sản phẩm — thêm ít nhất 1 ảnh")
    sig = hashlib.sha1("|".join(sorted(r["sha256"] for r in d["references"])).encode()).hexdigest()[:16]
    a = d.get("analysis")
    if a and a.get("sig") == sig and not force and "thuong_hieu_de_nham" in a and "khung_sp" in a \
            and isinstance(a.get("dong_sp"), list):
        return {**a, "cached": True}
    llm = llm or _llm()
    t0 = time.time()
    from ..ai_hub import cost
    prompt = PROMPT.format(n=len(refs[:4]), name=d.get("name") or "", code=d.get("code") or "",
                           topic=TOPICS.get(d.get("topic"), "Tự nhận diện"))
    task = cost.llm_task(getattr(llm, "provider", "gemini"), getattr(llm, "model", "?"),
                         "Media Hunter: nhận diện sản phẩm từ ảnh để tạo từ khóa tìm tư liệu",
                         f"{len(refs[:4])} ảnh sản phẩm + tên / mã sản phẩm", chars=len(prompt), images=len(refs[:4]))
    with cost.ensure(task):
        txt = llm.vision(prompt, refs[:4])
    j = _parse_json(txt)
    kw = j.get("tu_khoa") or {}
    for lang in ("vi", "en", "zh"):
        kw[lang] = [str(x).strip() for x in (kw.get(lang) or []) if str(x).strip()][:6]
    j["tu_khoa"] = kw
    j["thuong_hieu_de_nham"] = [str(x).strip() for x in (j.get("thuong_hieu_de_nham") or []) if str(x).strip()][:6]
    boxes = []
    for b in (j.get("khung_sp") or [])[:len(refs[:4])]:
        try:
            y0, x0, y1, x1 = (max(0.0, min(1000.0, float(v))) for v in b)
            boxes.append([y0, x0, y1, x1] if y1 - y0 > 20 and x1 - x0 > 20 else None)
        except (TypeError, ValueError):
            boxes.append(None)
    j["khung_sp"] = boxes
    ds = j.get("dong_sp") or []
    ds = re.split(r"[,;/|]| - ", ds) if isinstance(ds, str) else ds
    j["dong_sp"] = [str(x).strip() for x in ds if str(x).strip()][:6]
    res = {**j, "sig": sig, "model": f"{getattr(llm, 'provider', 'gemini')}:{getattr(llm, 'model', '')}",
           "attempts": getattr(llm, "attempts", None),
           "seconds": round(time.time() - t0, 1), "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "images": len(refs[:4])}
    p.edit(lambda dd: dd.update(analysis=res))
    return res


def queries(analysis: dict, name: str = "", code: str = "", limit: int = 6) -> list[str]:
    """Cụm tìm kiếm: tên/mã người bán nhập trước, rồi từ khóa AI (vi, en, zh), bỏ trùng."""
    out = []
    for q in ([name] if name else []) + [*(analysis.get("tu_khoa") or {}).get("vi", []),
                                         *(analysis.get("tu_khoa") or {}).get("en", []),
                                         *(analysis.get("tu_khoa") or {}).get("zh", [])]:
        q = " ".join(str(q).split())
        if q and q.lower() not in {x.lower() for x in out}:
            out.append(q)
    if code and name:
        out.insert(1, f"{name} {code}")
    return out[:limit]


def brand_queries(analysis: dict, name: str = "", code: str = "", limit: int = 4) -> list[str]:
    """Cụm tìm cho nền tảng video ngắn (TikTok…): tên người bán nhập, thương hiệu + từng tên dòng, rồi từ khóa AI tiếng Việt.
    Ngắn, cụ thể — trang tìm kiếm trả kết quả theo độ khớp chữ."""
    logo = " ".join(str(analysis.get("logo") or "").split())
    out = []
    if name:
        out.append(name)
    # mã nội bộ của shop (vd. ZT036) không có trên nền tảng -> không dùng làm cụm tìm; mã in trên bao bì nằm trong chu_tren_sp
    from .match import DESCRIPTOR, norm
    for d in analysis.get("dong_sp") or []:
        if not DESCRIPTOR.search(norm(str(d))):                 # 'cho da nhạy cảm' là dòng khác -> không tìm theo nó
            out.append(f"{logo} {d}".strip())
    out += list((analysis.get("tu_khoa") or {}).get("vi", []))
    res = []
    for q in out:
        q = " ".join(str(q).split())
        if q and q.lower() not in {x.lower() for x in res}:
            res.append(q)
    return res[:limit]
