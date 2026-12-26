---
name: explainer-graphics
description: Video tham chiếu kiểu EXPLAINER / motion graphics (nền tối, icon nét mảnh phát sáng, sơ đồ nối nhau, so sánh 2 cột, checklist, khung màn hình xoay) → dựng bằng theme_set + mg_add diagram / icon + pip_frame, chèn theo từng ý trong lời nói.
---
# Dựng đồ họa kiểu explainer theo video tham chiếu

Nhận ra kiểu này khi khung hình chính của video mẫu là: nền tối có quầng sáng màu, icon nét mảnh phát sáng, nhãn bo tròn
(pill), đường kẻ vẽ dần nối các icon, trục thời gian, 2 cột so sánh có ✓/✗, danh sách tick lần lượt, lưới ô có 1 ô được
nhấn, ảnh màn hình trong khung / vòng tròn xoay. Video mẫu thường cứ 1–3 giây đổi 1 cảnh sơ đồ.

1. **Màu chủ đạo trước tiên**: `theme_set accent="xanh da trời"` (hoặc #RRGGBB người dùng nói). Mọi mẫu không tự đặt màu
   sẽ theo màu này — KHÔNG truyền color từng lần (trừ khi cần màu khác: ✗ đỏ đã tự có).
2. **Lấy mốc lời nói**: `timeline_show` (có phụ đề chưa?). Chưa có thì `captions_generate language=vi` MỘT lần — đã có
   (caption_count > 0) thì KHÔNG tạo lại, KHÔNG thêm text_add trùng nội dung phụ đề (tránh 2 lớp chữ chồng nhau).
3. **Chia ý**: mỗi câu / ý chính trong phụ đề → 1 cảnh đồ họa 1.5–4 s đặt ĐÚNG lúc người nói ý đó. Chọn bố cục:
   - quy trình / các bước → `mg_add template=diagram layout=flow items=["idea:Ý tưởng","wrench:Lắp","check:Chạy thử"] text="Quy trình"`
   - trước → sau, tiến độ → `layout=timeline text="BẮT ĐẦU" text2="CUỐI" items=["bearing:Thay bạc đạn","check:Xong"]`
   - đúng / sai, cũ / mới, A vs B → `layout=compare text="Thất bại" text2="Thành công" items=["- Tốn bạc đạn|+ Đúng kỹ thuật","- Làm lại|+ Tiết kiệm"]`
     (`+ ` = ✓ màu chủ đạo, `- ` = ✗ đỏ; mỗi dòng 'cột A|cột B')
   - cần chuẩn bị / lưu ý → `layout=checklist text="Cần chuẩn bị" items=["...","..."]`
   - chọn 1 trong nhiều → `layout=grid value=12 pick=6 icon=question text="..."`
   - nói về ai / cho ai → `layout=icons items=["person:Người làm","people:Khách"] text="DÀNH CHO BẠN"`
   - 1 khái niệm nhấn mạnh → `template=icon icon=bearing x=0.5 y=0.3 size=260 text="Bạc đạn"` (đè lên cảnh quay)
   Icon: `icon_list` (person, people, calendar, camera, eye, scissors, check, cross, play, idea, clock, gear, phone, monitor,
   prompt, chat, question, star, heart, flag, target, arrow, trend, film, mic, music, home, shop, truck, box, tag, percent,
   wrench, hammer, shirt, racket, shuttle, bearing, lock, bolt, search, warning, factory, rocket, money2, like…).
4. **Toàn khung hay đè lên cảnh quay**: mặc định diagram có nền tối toàn khung (cảnh chèn như video mẫu). Muốn vẫn thấy
   cảnh quay phía sau: `bg="none"`. Xen kẽ: cảnh quay thật (người nói, sản phẩm) ↔ cảnh sơ đồ, đừng phủ sơ đồ cả video.
5. **Khung màn hình / cảnh minh họa**: `pip_frame media=m2 start=… src_in=… duration=3 shape=ring|card|phone text="Thực tế"`
   — đoạn video/ảnh thu nhỏ trong khung phát sáng (ring = vòng tròn có cung xoay như video mẫu).
6. Chữ trên màn lấy từ nội dung NGƯỜI DÙNG (lời nói, sản phẩm), không chép chữ / logo của video mẫu.
7. Kiểm tra: `timeline_show` — các cảnh không chồng nhau vô lý, phụ đề chỉ 1 lớp; tóm tắt cho người dùng danh sách
   cảnh đã thêm (giây, bố cục, nội dung). Mọi thứ Undo được; sửa bằng `mg_set clip=g… items=[…] text=…`.
