"""KLACUT QUICK EDIT – Dựng nhanh AI.

Module độc lập, KHÔNG đổi cấu trúc project.json. Dữ liệu Quick Edit nằm riêng trong <dự án>/quickedit/qe.json
(ghi an toàn: file tạm + fsync + os.replace, giữ bản .bak). File nguồn chỉ được LIÊN KẾT theo đường dẫn,
không chép, không xóa, không sửa.

Mốc 1 (nền tảng): workspace 5 bước, nhập nguồn, chọn chế độ dựng, cấu hình cơ bản, lưu / mở lại,
EDL (Edit Decision List) và Storyboard cơ bản (Storyboard là một cách xem track V1 của EDL — cùng một dữ liệu).
"""
from __future__ import annotations

from .modes import ASPECTS, MODES, TEMPLATES  # noqa: F401
