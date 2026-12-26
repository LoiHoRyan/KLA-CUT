"""Lệnh AI HUB (Mốc 5): trạng thái provider, kiểm tra kết nối miễn phí, điều phối Local/Cloud, sổ chi phí.
Không lệnh nào ở đây tạo nội dung bằng cloud (không tính phí)."""
from __future__ import annotations

import json

from .commands import B, I, S, command


@command("ai_providers", "Danh sách nguồn AI thật có trong KLACUT (Local / máy AI / Cloud): trạng thái, chức năng, model, "
         "xác thực, giới hạn, chi phí, timeout. Không gọi API tính phí.", {}, [], "query")
def ai_providers(ctx):
    from .ai_hub import providers as PV
    from .ai_hub import router as RT
    provs = PV.all_providers()
    return {"providers": [p.row() for p in provs], "routing": RT.plan_table(provs), "tasks": PV.TASKS}


@command("ai_provider_check", "Kiểm tra kết nối 1 provider. Cloud: CHỈ gọi endpoint miễn phí (liệt kê model / hạn mức), "
         "không tạo nội dung. Cần network=true (người dùng đồng ý gửi API key tới nhà cung cấp để kiểm tra).",
         {"id": S("mã provider"), "network": B("đồng ý kết nối mạng tới nhà cung cấp để kiểm tra")}, ["id"], "query")
def ai_provider_check(ctx, id: str, network: bool = False):
    from .ai_hub import providers as PV
    p = PV.get(id)
    if p.where == "cloud" and p.paid and not network:
        return {**p.row(), "skipped": "Chưa kiểm tra: cần bạn đồng ý gửi API key tới nhà cung cấp (network=true). "
                                      "Chỉ liệt kê model / hạn mức, không tính phí."}
    return PV.check(id)


@command("ai_route", "Chọn nguồn AI cho 1 tác vụ: mặc định LOCAL; choice = provider người dùng chọn (kiểm tra có hỗ trợ "
         "thật). Local lỗi -> báo nguyên nhân + đề xuất, KHÔNG tự gọi cloud.",
         {"task": S("video_understanding | script | tts | captions | caption_cards | media_search | image_gen | "
                    "video_gen"), "choice": S("provider người dùng chọn (tùy chọn)")}, ["task"], "query")
def ai_route(ctx, task: str, choice: str | None = None):
    from .ai_hub import router as RT
    try:
        return {"ok": True, **RT.route(task, choice)}
    except RT.LocalUnavailable as e:
        return {"ok": False, "reason": str(e), "reasons": e.reasons, "suggestions": e.suggestions,
                "auto_cloud": False}
    except RT.Unsupported as e:
        return {"ok": False, "reason": str(e), "auto_cloud": False}


@command("ai_usage", "Sổ chi phí AI cloud: các tác vụ đã duyệt / từ chối / bị chặn, số request đã gửi (không có API key, "
         "không có nội dung).", {"limit": I("số dòng gần nhất (mặc định 50)")}, [], "query")
def ai_usage(ctx, limit: int = 50):
    from .ai_hub import cost
    f = cost.ledger_path()
    rows = []
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines()[-max(1, int(limit)):]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"event": "dòng hỏng", "raw": line[:120]})
    return {"file": str(f), "rows": rows}
