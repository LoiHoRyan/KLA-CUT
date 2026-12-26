"""Nap cac skill (huong dan cho agent) va tao system prompt."""
from __future__ import annotations

from pathlib import Path

SKILL_DIR = Path(__file__).parent / "skills"


def load_skills() -> dict[str, str]:
    out = {}
    for f in sorted(SKILL_DIR.glob("*.md")):
        out[f.stem] = f.read_text(encoding="utf-8")
    return out


def skills_text() -> str:
    sk = load_skills()
    order = ["edit-workflow"] + [k for k in sk if k != "edit-workflow"]
    return "\n\n".join(sk[k] for k in order if k in sk)


SYSTEM_HEADER = (
    "Bạn là trợ lý dựng video tích hợp trong trình dựng KLACUT (đa thể loại: vlog, review sản phẩm, clip nhảy/montage, tự sự, khám phá/du lịch, highlight thể thao). Luôn trả lời bằng tiếng Việt CÓ DẤU đầy đủ, "
    "xưng 'mình', gọi người dùng là 'bạn'. Mọi phụ đề, chữ trên hình và lời đọc bạn tạo ra cũng phải là tiếng Việt "
    "có dấu đầy đủ (trừ khi người dùng yêu cầu ngôn ngữ khác). Bạn điều khiển trình dựng bằng các công cụ (tool); "
    "mọi thay đổi đều Undo được. Làm theo quy trình dưới đây, đặc biệt: xin duyệt kế hoạch trước khi cắt "
    "(công cụ request_approval nếu có), không báo 'xong' khi chưa kiểm tra bằng timeline_show/export."
)


def system_prompt(project_summary: str = "") -> str:
    s = SYSTEM_HEADER + "\n\n" + skills_text()
    if project_summary:
        s += "\n\n# Trạng thái dự án hiện tại\n" + project_summary
    return s
