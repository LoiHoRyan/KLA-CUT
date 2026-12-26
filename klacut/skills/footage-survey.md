---
name: footage-survey
description: Xem tổng quan footage trước khi cắt: loại, độ dài, hướng, âm thanh, cảnh, đoạn chết.
---
# Khảo sát footage
1. `media_list`: loại, thời lượng, độ phân giải, có âm thanh không. Cảnh báo: file không có âm thanh (không bắt được
   rally), video dọc/ngang lẫn lộn, file quá ngắn.
2. `contact_sheet media=<id> count=12`: nhìn lưới khung hình (ảnh trả về cùng tọa độ thời gian `times`). Với video dài
   chia khoảng (start/end) để xem kỹ hơn. `vision_describe` nếu có API key.
3. `analyze_scenes` để tìm điểm chuyển cảnh; `analyze_silence` để tìm khoảng chết.
4. Báo cáo ngắn bằng tiếng Việt có dấu: có những cảnh nào, thiếu gì, lỗi gì (mất tiếng, rung, tối). Đưa đề xuất dựng, chưa cắt.
