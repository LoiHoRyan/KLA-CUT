---
name: remotion
description: Tạo video đồ họa bằng React/Remotion (tiêu đề, thẻ giá, giải thích) với remotion_render; kiểm tra remotion_status trước.
---
# Remotion

Tạo video đồ họa React với `remotion_render`. Kiểm tra `remotion_status` trước.
Mẫu: `title` (tiêu đề), `price` (thẻ giá), `explainer` (giải thích).
Tham số: title, subtitle, duration (0.5-60 giây), start, accent, background, add.
Kích thước và fps lấy từ dự án. Mọi chữ phải có dấu tiếng Việt.
Đây là video MP4 nền đặc phủ lên hình gốc, không phải overlay trong suốt.
Mặc định add=true: chèn vào track VR; một mục History cho việc chèn, Undo được.
add=false: chỉ render file, không thay timeline. Render không xóa file khi Undo.
Tuân thủ cổng duyệt kế hoạch dựng; xem timeline_show và bản nháp sau khi chèn.
