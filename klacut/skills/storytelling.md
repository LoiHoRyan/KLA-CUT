---
name: storytelling
description: Dựng video tự sự / kể chuyện / tâm sự / phóng sự ngắn: lời kể, ảnh chuyển động chậm, chương, gõ chữ, ánh sáng hạt, nhạc nhẹ.
---
# Video tự sự / kể chuyện

Nhịp chậm, cảm xúc, chữ ít nhưng đắt. Lời kể là xương sống.

1. Lời kể:
   - Đã quay sẵn: `auto_vlog_cut` với `min_silence=0.7 pad=0.15` (giữ khoảng thở, không cắt dồn).
   - Chưa có lời: viết kịch bản rồi `tts_add` từng đoạn (skill `voiceover`).
   - Có kịch bản chuẩn: sau `captions_generate` chạy `captions_align_script text=...` để phụ đề đúng từng chữ.
2. Hình:
   - Ảnh tĩnh / cảnh tĩnh: `clip_motion mode=in|out|panL|panR strength=0.1-0.18`, xen kẽ hướng, không lặp một kiểu.
   - Mỗi cảnh 3-6 giây; đổi cảnh trước câu kể 0.2-0.5 giây.
3. Chữ:
   - Mở đầu: `typewriter` một câu hỏi/câu dẫn ("Năm ấy, mình 17 tuổi…").
   - Chia phần: `chapter text="Ngày đầu" text2="01"`.
   - Kết: `logo_reveal` (tên kênh + câu chốt).
4. Phụ đề: `captions_preset name=clean` hoặc `typewriter`; không dùng pop/neon cho nội dung buồn.
5. Không khí: `fx_add kind=dust` (hoài niệm), `rays` (hy vọng), `rain` (buồn), `bokeh` (đêm, lãng mạn), intensity 0.6-1.
6. Nhạc: piano/ambient không lời, `music_add volume=0.12-0.18`. SFX tiết chế: chỉ `swoosh_up` lúc đổi chương, `shutter` khi hiện ảnh cũ.
