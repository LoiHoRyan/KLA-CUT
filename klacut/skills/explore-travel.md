---
name: explore-travel
description: Dựng video khám phá / du lịch / review địa điểm / ẩm thực: HUD máy quay, tên địa điểm, chương, montage B-roll theo nhạc, ánh nắng.
---
# Video khám phá / du lịch / địa điểm

1. Mở đầu 3 giây: montage cảnh đẹp nhất theo beat (`beat_montage pattern=[2,2,1,1] max_total=6`) rồi
   `kinetic text="3 ngày ở Đà Lạt chỉ 2 triệu"` với từ khóa nhấn (`text2="Đà Lạt|2 triệu"`).
2. Khung máy quay cho phần vlog: `mg_add template=hud_frame start=0 duration=<độ dài>` với text là tên chuyến đi,
   text2 là ngày/địa điểm.
3. Mỗi địa điểm mới: `lower_third text="Hồ Xuân Hương" text2="Đà Lạt · 6:00 sáng"` hoặc `chapter`.
4. Giá cả/điểm số: `textart_add text="45K" style=gold`, `rating value=4.5 text="Hương vị"`, `bullets` để tóm tắt.
5. Cảnh thiên nhiên: `clip_motion mode=panR` + `fx_add kind=rays` (nắng sớm) hoặc `snow`/`rain` theo thời tiết.
6. Lời nói tại chỗ: `auto_vlog_cut` (vlog) rồi `captions_generate`. Ồn gió, nhạc quán thì chạy `audio_separate` trước.
7. Nhạc: tươi, có trống; dùng `beat_snap` cho các đoạn B-roll để chuyển cảnh đúng nhịp. SFX: `whoosh` khi chuyển địa điểm.
