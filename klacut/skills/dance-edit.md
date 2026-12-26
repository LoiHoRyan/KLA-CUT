---
name: dance-edit
description: Dựng clip nhảy, montage, highlight theo nhạc: bắt beat, cắt đúng nhịp, chớp sáng/zoom giật theo beat, chữ động.
---
# Clip nhảy / montage theo nhạc

1. Import nhạc + các video/ảnh. `analyze_beats media=<nhạc>`: xem BPM và độ tin cậy.
   - Bắt nhầm gấp đôi hoặc gấp nửa (vd. nhạc 174 nhưng ra 87): chạy lại với `bpm_hint=174`.
   - confidence < 2: nhạc ít trống, beat có thể lệch, nên nghe lại bản nháp.
2. Dựng tự động: `beat_montage media=["m1","m2","m3"] music=<nhạc> pattern=[4,2,2] max_total=30`.
   - pattern là số beat của từng đoạn, lặp vòng. Nhịp chậm: [4]. Nhịp dồn: [2,2,1,1]. Cao trào: [1,1,0.5,0.5].
   - `start_beat` để bỏ intro, bắt đầu đúng đoạn sôi động. `order=shuffle` để xáo trộn.
   - Ảnh tĩnh tự phóng/lia nhẹ (Ken Burns).
3. Hiệu ứng theo nhịp:
   - `beat_fx kind=flash every=4` (chớp ở phách mạnh mỗi 4 beat, amount 0.4-0.8).
   - `beat_fx kind=zoom every=2 amount=0.06` (giật phóng nhẹ). Đừng dùng zoom mỗi beat suốt video, gây mệt mắt.
4. Chữ: `mg_add template=kinetic` cho hook đầu, `glitch` cho đoạn drop, `flash` lẻ khi cần.
5. Nếu dựng tay: `beat_markers every=1` để thấy mốc ♪ trên timeline, cắt xong chạy `beat_snap` để kéo điểm cắt,
   chữ, SFX về đúng beat (chỉ kéo khi lệch ≤ 0.15 giây).
6. Clip nhảy gốc có nhạc sẵn: đã có nhạc trong video thì `analyze_beats media=<video>`; muốn bỏ nhạc gốc để thay bài
   khác thì `audio_separate` lấy riêng giọng/nhạc.
7. Xuất bản nháp, nghe kiểm tra: điểm cắt phải rơi đúng tiếng trống.
