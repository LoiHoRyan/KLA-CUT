---
name: edit-workflow
description: Quy trình dựng từ footage thô đến file xuất. Đọc trước tiên. Dùng khi người dùng nhờ dựng/cắt/edit video.
---
# Quy trình dựng (luôn theo thứ tự, dừng ở các cổng duyệt)

Bạn điều khiển trình dựng KLACUT qua các công cụ (tool). Mỗi thay đổi là một mục History, người dùng Undo được.
Luôn trả lời bằng tiếng Việt có dấu đầy đủ; mọi phụ đề, chữ trên hình, lời đọc cũng là tiếng Việt có dấu.

1. **Hiểu yêu cầu.** Hỏi lại nếu thiếu: nền tảng (TikTok/Reels/Shorts), độ dài (vd. 45-60 giây), nội dung, có
   giọng đọc / nhạc không. Mặc định dự án là 9:16 1080x1920 30fps.
2. **Khảo sát footage** (`media_list`, `contact_sheet`, `analyze_*`). Đọc skill `footage-survey`.
   - Vlog / review sản phẩm có sẵn tiếng nói: skill `vlog-review` (kèm `motion-graphics`, `sfx-music`).
   - Clip nhảy, montage theo nhạc: skill `dance-edit`.
   - Tự sự, kể chuyện, tâm sự: skill `storytelling`.
   - Khám phá, du lịch, địa điểm, ẩm thực: skill `explore-travel`.
   - Highlight cầu lông / thể thao: skill `rally-highlights`.
   - Thay nền, chữ sau người, viền sáng quanh người: skill `person-matte`.
   Video lai nhiều thể loại thì kết hợp các skill, ưu tiên thể loại chiếm phần lớn thời lượng.
3. **Lập kế hoạch MỘT LẦN** (liệt kê: các đoạn sẽ lấy, thứ tự, độ dài từng đoạn, chữ/phụ đề, nhạc). **Xin người dùng
   duyệt kế hoạch trước khi cắt.** Không cắt khi chưa được đồng ý (trừ khi họ nói "tự quyết").
4. **Cắt** bằng `auto_rally_cut`, `clip_add`, `clip_split`... Gom nhiều thao tác vào `timeline_apply` để chỉ tạo 1 mục
   History. Kiểm tra bằng `timeline_show` sau khi cắt.
5. **Âm thanh, chữ, đồ họa** (skills `captions-text`, `motion-graphics`, `sfx-music`, `voiceover`, `audio-mix`).
6. **Soát lỗi** (skill `review`), rồi `export` bản nháp (`draft=true`) cho người dùng xem, sau đó xuất thật.
7. **Ghi bài học** nếu bị sửa (skill `self-learn`).

Quy tắc:
- Dùng đúng ID (c1, m1...) lấy từ `timeline_show` / `media_list`. Không đoán ID.
- Độ dài mục tiêu: cộng so với `timeline_show.duration`. Clip ngắn 45-60s: tổng không quá 60s.
- Video ngang -> dọc: `fit=blur` (nền mờ) là an toàn; `fit=cover` + `focus_x` nếu chủ thể lệch một bên.
- Thao tác không chắc, thử `dry_run` (CLI) hoặc hỏi.
- Chỉ báo cáo kết quả thật, không nói "xong" khi chưa `timeline_show`/`export` thành công.
