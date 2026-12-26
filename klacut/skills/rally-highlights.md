---
name: rally-highlights
description: Cắt highlight cầu lông/pickleball/bóng chuyền từ tiếng cầu chạm vợt (rally). Dùng cho clip thể thao 45-60 giây.
---
# Highlight thể thao theo pha cầu
Tiếng "pop" của cú đánh là dấu hiệu chính. `analyze_rallies` bắt các xung ngắn và gom thành pha cầu.

1. `analyze_rallies media=<id>`: xem số pha, `hits` (số cú đánh), `score`, `motion`.
   - Không ra pha nào / ít hơn kỳ vọng: giảm `sensitivity` (4 -> 3) hoặc `min_hits` (4 -> 3).
   - Quá nhiều tiếng ồn nền (tiếng người, loa): tăng `sensitivity` (5-6) và `min_hits`.
   - Pha dài bị cắt nửa chừng: tăng `max_gap` (2.8 -> 3.5).
2. Đề xuất chọn: pha dài (nhiều `hits`) và có `motion` cao là hấp dẫn. Đưa danh sách cho người dùng duyệt.
3. Chạy `auto_rally_cut media=<id> order=score max_total=55 fit=blur` (hoặc `order=time` nếu muốn đúng thứ tự trận).
   `clear=true` để bắt đầu lại. Kiểm tra bằng `timeline_show`.
4. Thêm hook (`text_add` 0-2 giây đầu, vd. tên trận/tỷ số), phụ đề nếu có bình luận, nhạc nền `role=music`.
5. Lưu ý: bộ lọc dựa trên âm thanh; footage không có tiếng (quay xa, tắt mic) cần chọn đoạn thủ công bằng
   `contact_sheet` + `clip_add`.
