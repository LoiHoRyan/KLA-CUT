---
name: captions-text
description: Phụ đề tô màu từng từ (Whisper), phụ đề từ SRT, chữ trên hình, font tiếng Việt, vùng an toàn 9:16.
---
# Phụ đề & chữ
- Mọi phụ đề, chữ trên hình, lời đọc phải là tiếng Việt CÓ DẤU đầy đủ (vd. "Pha cầu đỉnh cao", không viết "Pha cau dinh cao").
- `captions_generate language=vi`: nhận diện giọng (Whisper, GPU nếu có) cho clip trên track nền, có mốc từng từ.
  Có SRT sẵn thì `captions_import_srt`. Xem kết quả trong `timeline_show` (caption_count) và sửa bằng `captions_set`.
- Có kịch bản/lời chuẩn: sau `captions_generate`, chạy `captions_align_script text="..."` (mỗi câu một dòng) để
  phụ đề dùng đúng chữ kịch bản (đúng tên thương hiệu), thời gian theo giọng. Xem `check_lines` để soát câu khớp kém.
- Video có nhạc nền to làm Whisper nghe sai: `audio_separate media=m1` trước, captions_generate tự dùng giọng đã tách.
- Kiểu "AI captions" của creator: `captions_preset name=scatter` (từ khóa to phát sáng đổi màu, chữ phụ nhỏ xếp lệch,
  nét vẽ tay gạch chân/khoanh tròn). Bản nhẹ: `scatter_clean`. Từ khóa tự chọn (bỏ hư từ), hoặc chỉ định `emphasis`.
  Phụ đề nằm sau người: `set_behind clip=captions` (cần matte).
- Preset có hiệu ứng: `captions_preset name=...`
  tiktok_pop (từ đang đọc nảy to, vàng) · karaoke (đổi màu) · boxed (nền hộp mờ, dễ đọc trên nền rối) ·
  review_bold (CHỮ HOA đậm, nhấn số/giá) · typewriter (hiện dần như gõ) · clean (gọn, cả dòng) ·
  slide_up (cụm chữ trượt lên) · neon (viền màu). Review sản phẩm: tiktok_pop hoặc review_bold.
- Tinh chỉnh: `captions_style effect=highlight|pop|reveal|fade|slide box=true emphasis=["299k","KLACUT"]
  emphasis_numbers=true emphasis_color=#FF4D4D max_words=3-4 size=60-76`.
  Giữ `margin_v>=300` để không bị nút TikTok/Reels che (vùng an toàn phía dưới).
- Tiêu đề/hook: `text_add text="..." start=0 duration=2.5 position=top anim=pop size=80`. Tối đa 6-8 từ.
- Font tiếng Việt: Arial / Segoe UI (Windows) đều có đủ dấu. Nếu thấy ô vuông, đổi font bằng `captions_style font=...`.
- Kiểm tra: tạo `export draft=true`, xem 1-2 khung để chắc chữ không tràn, không che chủ thể.
