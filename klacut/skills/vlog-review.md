---
name: vlog-review
description: Dựng vlog / video review sản phẩm đã có sẵn tiếng nói: cắt khoảng lặng, phụ đề hiệu ứng, motion graphics, SFX, nhạc nền.
---
# Vlog / review sản phẩm (có sẵn tiếng nói)

Thứ tự LUÔN là: cắt → phụ đề → đồ họa → SFX → nhạc → soát → xuất. Cắt trước, vì phụ đề và đồ họa bám theo thời gian sau khi cắt.

1. **Đặt clip chính**: `media_import`, `clip_add media=m1` (video ngang mà xuất 9:16 thì `fit=cover` + `focus_x` để giữ người nói, hoặc `fit=blur`).
2. **Cắt tự động**: `auto_vlog_cut clip=c1 zoom_alt=1.1`.
   - Cắt hụt (còn khoảng lặng): tăng `noise_db` về -38/-40. Cắt lẹm chữ: tăng `pad` lên 0.12-0.15.
   - Nhịp nhanh kiểu TikTok: `min_silence=0.3 pad=0.06`. Thong thả: `min_silence=0.7 pad=0.15`.
   - Bỏ "ừm, à, ờ": `fillers=true` (cần Whisper).
   - `zoom_alt` chỉ có tác dụng với `fit=cover`; nó phóng nhẹ xen kẽ để che chỗ nhảy hình.
   - Muốn làm hết một lần: `vlog_auto clip=c1 music=<file nhạc> caption_preset=tiktok_pop`.
3. **Phụ đề**: `captions_generate language=vi` rồi `captions_preset name=...` (skill `captions-text`).
   Có kịch bản: `captions_align_script text=...` để đúng chính tả tên sản phẩm. Ảnh sản phẩm: `clip_motion mode=in`,
   sản phẩm mới: `fx_add kind=sparkle`, sale: `fx_add kind=confetti` + `textart_add`.
   Nhấn tên sản phẩm/giá: `captions_preset name=review_bold emphasis=["KLACUT","299k"]`.
4. **Motion graphics** (skill `motion-graphics`): mở đầu `lower_third` (tên người/kênh), mỗi phần `title_pop`
   ("MỞ HỘP", "ƯU ĐIỂM", "NHƯỢC ĐIỂM", "KẾT LUẬN"), nhắc giá `price_tag`, chấm điểm `rating`, tóm tắt `bullets`.
   Đặt đồ họa ĐÚNG lúc người nói nhắc tới (đọc `timeline_show.captions` để lấy giây).
5. **B-roll / ảnh sản phẩm**: `broll_add media=m3 at=<giây> duration=2.5` (tiếng gốc vẫn chạy bên dưới).
6. **SFX** (skill `sfx-music`): `sfx_auto on=["broll","text","mg"]`. Thêm lẻ bằng `sfx_add`.
7. **Nhạc nền**: `music_add path=<file> volume=0.15-0.22` (tự lặp, tự fade, tự hạ khi có tiếng nói).
8. **Soát** (skill `review`) + `export draft=true` cho người dùng xem; xong mới `export preset=tiktok`.

Quy tắc nội dung review:
- Hook 0-3 giây đầu: `title_pop` câu hỏi/kết quả ("Áo 299k có đáng mua?"), không chào hỏi dài.
- Không quá 1 đồ họa lớn cùng lúc; đồ họa không che mặt người nói và không đè vùng phụ đề (dưới 0.78 chiều cao).
- Khung 9:16: chừa trên 8% và dưới 18% cho giao diện TikTok/Reels.
