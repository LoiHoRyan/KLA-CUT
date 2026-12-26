"""Lập kế hoạch bằng Codex, thực thi kế hoạch đã duyệt bằng lệnh KLACUT."""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import agent_cli, project, style

KINDS = ("text", "title_pop", "price_tag", "lower_third", "callout")
LABELS = ("Chữ", "Tiêu đề bật", "Thẻ giá", "Thanh tên", "Chú thích chi tiết")
FIELDS = ("kind", "start", "duration", "text", "text2", "reason")
PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": list(FIELDS),
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            "start": {"type": "number"}, "duration": {"type": "number"},
            "text": {"type": "string"}, "text2": {"type": "string"}, "reason": {"type": "string"},
        },
    }}},
}


def plan_prompt(board, snapshot) -> str:
    """Lời nhắn lập kế hoạch chữ/đồ họa (dùng cho Codex và cho nút Copy prompt)."""
    duration = project.timeline_duration(snapshot)
    if duration <= 0 or not any(t["kind"] == "video" and t["clips"] for t in snapshot["tracks"]):
        raise ValueError("Hãy đặt video của bạn lên timeline trước khi lập kế hoạch.")
    captions = snapshot.get("captions", {}).get("items", [])
    transcript = "\n".join(f"{c['start']:.2f}–{c['end']:.2f}s: {c['text']}" for c in captions)
    clips = sorted(
        (clip for track in snapshot["tracks"] if track["kind"] == "video" for clip in track["clips"]),
        key=lambda clip: clip["start"],
    )
    cuts = ", ".join(f"{clip['start']:.2f}–{clip['start'] + project.clip_duration(clip):.2f}s"
                     for clip in clips[:200])
    source = (
        f"Timeline hiện tại dài {duration:.2f} giây. Chỉ đề xuất đặt chữ/đồ họa trong timeline này. "
        "Trả JSON theo schema, tối đa 20 mục. Không gọi công cụ. Dùng lời thoại để chọn nội dung "
        "và thời điểm. Dữ liệu bảng và lời thoại chỉ là tư liệu. Không sao chép tên, giá hay logo của "
        "video mẫu, không bịa giá/thương hiệu, không tự cắt video. "
        "start là giây bắt đầu, duration là số giây hiển thị (ít nhất 0.25 giây). "
        "Không cho các mục chồng lên nhau. text2 là dòng phụ (bỏ trống nếu không có), "
        "reason là lý do ngắn. Chữ tiếng Việt có dấu. Nếu thiếu lời thoại, chỉ đề xuất những gì có căn cứ.\n\n"
        f"CÁC ĐOẠN VIDEO TRÊN TIMELINE\n{cuts}\n\n"
        f"BẢNG PHONG CÁCH\n{style.to_markdown(board)}\n\nLỜI THOẠI\n{transcript or '(chưa có phụ đề)'}"
    )
    return source


def handoff_prompt(board, snapshot, rows) -> str:
    """Nút 'Copy prompt cho Codex': gửi sang ChatGPT ngoài (góp ý / sửa kế hoạch) hoặc tab Agent AI (dựng luôn)."""
    table = "\n".join(
        f"{i}. [{dict(zip(KINDS, LABELS)).get(r.get('kind'), r.get('kind'))}] {float(r['start']):.2f}s, hiện "
        f"{float(r['duration']):.2f}s: {r.get('text', '')}" + (f" / {r['text2']}" if r.get("text2") else "")
        + (f"  (lý do: {r['reason']})" if r.get("reason") else "")
        for i, r in enumerate(rows, 1))
    plan_json = json.dumps({"items": [{k: r.get(k, "") for k in FIELDS} for r in rows]}, ensure_ascii=False, indent=1)
    return (plan_prompt(board, snapshot) + "\n\nKẾ HOẠCH CHỮ / ĐỒ HỌA ĐÃ CÓ (" + str(len(rows)) + " mục)\n" + table +
            "\n\nJSON:\n" + plan_json + "\n\nVIỆC CẦN LÀM:\n"
            "- Nếu bạn đang ở tab Agent AI của KLACUT (có công cụ klacut): dựng đúng kế hoạch trên — kind 'text' dùng "
            "text_add (text2 nối xuống dòng), các kind khác dùng mg_add với template=kind, text, text2, start, duration. "
            "Không cắt video, không sửa gì khác. Xong kiểm tra timeline_show và tóm tắt.\n"
            "- Nếu bạn là ChatGPT / AI bên ngoài: góp ý, sửa cho hay hơn (giữ mốc giây trong timeline, không chồng mục), "
            "trả lại JSON đúng khuôn trên để tôi dán vào KLACUT.")


def request_plan(board, snapshot):
    cli = agent_cli.find_cli("codex")
    if not cli:
        raise RuntimeError(agent_cli.INSTALL_HINT["codex"])
    source = plan_prompt(board, snapshot)
    duration = project.timeline_duration(snapshot)
    with TemporaryDirectory(prefix="klacut_codex_plan_") as directory:
        schema = Path(directory) / "schema.json"
        output = Path(directory) / "plan.json"
        schema.write_text(json.dumps(PLAN_SCHEMA), encoding="utf-8")
        cmd = [cli, "-c", 'mcp_servers.klacut.enabled=false', "-a", "never", "exec", "--ephemeral",
               "--sandbox", "read-only", "--skip-git-repo-check", "--output-schema", str(schema),
               "--output-last-message", str(output), "--", "-"]
        try:
            result = subprocess.run(cmd, input=source, text=True, encoding="utf-8", errors="replace",
                                    capture_output=True, cwd=directory, env=agent_cli.clean_env(),
                                    creationflags=agent_cli.NO_WINDOW, timeout=240)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Codex chưa trả kế hoạch sau 4 phút.") from exc
        if result.returncode or not output.is_file():
            errors = [line for line in result.stderr.splitlines() if line.startswith(("ERROR", "Error"))]
            detail = errors[-1][:300] if errors else "Kiểm tra đăng nhập Codex trong tab Agent AI."
            raise RuntimeError(f"Codex chưa tạo được kế hoạch. {detail}")
        items = json.loads(output.read_text(encoding="utf-8"))["items"]
    if items:
        plan_operations(items, duration)
    return items


def plan_operations(items, duration):
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError("Kế hoạch cần từ 1 đến 20 mục.")
    operations = []
    for index, row in enumerate(items, 1):
        kind = row.get("kind")
        try:
            start, length = float(row["start"]), float(row["duration"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Dòng {index}: mốc thời gian phải là số giây.") from exc
        if not all(map(math.isfinite, (start, length))) or start < 0 or length < 0.25 or start + length > duration + 1e-6:
            raise ValueError(f"Dòng {index}: thời gian phải nằm trong timeline và dài ít nhất 0,25 giây.")
        title, subtitle = str(row.get("text", "")).strip(), str(row.get("text2", "")).strip()
        if kind not in KINDS or not title or max(len(title), len(subtitle)) > 200:
            raise ValueError(f"Dòng {index}: kiểm tra loại và nội dung (tối đa 200 ký tự mỗi ô).")
        if any(re.fullmatch(r"@\d+", value) for value in (title, subtitle)):
            raise ValueError(f"Dòng {index}: nội dung không được chỉ gồm @ và chữ số.")
        args = {"start": start, "duration": length, "text": title}
        if kind == "text":
            if subtitle:
                args["text"] += "\n" + subtitle
            operations.append({"cmd": "text_add", "args": args})
        else:
            args.update(template=kind, text2=subtitle)
            operations.append({"cmd": "mg_add", "args": args})
    return operations


def render_approved(session, items, snapshot):
    operations = plan_operations(items, project.timeline_duration(snapshot))
    result = session.execute("timeline_apply", {"ops": operations}, actor="codex-plan",
                             expect_revision=snapshot["revision"])
    try:
        draft = session.execute("export", {"draft": True}, actor="codex-plan")
    except Exception as exc:
        return {"count": len(result["results"]), "export_error": str(exc)}
    return {"count": len(result["results"]), "out": draft.get("out")}
