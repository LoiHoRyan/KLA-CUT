---
name: audio-mix
description: Cân bằng âm thanh: nhạc nền, tiếng gốc, giọng đọc, hạ nhạc tự động, âm lượng đầu ra.
---
# Mix âm thanh
- Vai trò: video gốc `main`, giọng đọc `voice`, nhạc `music`, hiệu ứng `sfx` (`clip_set role=...`).
- Nhạc tự động hạ xuống khi có tiếng nói/giọng đọc (`settings_set duck=true`).
- Nhạc nền thường `volume=0.25-0.5` (`clip_set`), thêm `fade_out=1.5` ở cuối.
- Âm lượng đầu ra được chuẩn hóa về -14 LUFS (`settings_set loudness=-14`; TikTok/Reels ổn định quanh -14).
- Tiếng cầu chạm vợt: để `volume=1` cho clip gốc để giữ cảm giác thực; nếu dùng nhạc nhịp nhanh, hạ clip gốc còn 0.6-0.8.
