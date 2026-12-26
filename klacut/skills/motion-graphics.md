---
name: motion-graphics
description: Thêm đồ họa chuyển động (thanh tên, tiêu đề, callout, thẻ giá, sao, ưu/nhược điểm, huy hiệu, khung nhấn, mũi tên, thanh tiến trình).
---
# Motion graphics

`mg_templates` liệt kê mẫu. Thêm bằng `mg_add template=... start=<giây> [duration] text text2 x y color...`, sửa bằng `mg_set clip=g1 ...`.
Tọa độ x, y theo tỷ lệ khung (0-1). Mặc định đã đặt ở vị trí an toàn cho 9:16.

| Mẫu | Dùng khi | Tham số chính |
|---|---|---|
| lower_third | giới thiệu người nói / kênh / sản phẩm | text=tên, text2=mô tả, y≈0.68-0.74 |
| title_pop | hook, tên phần ("ƯU ĐIỂM") | text, text2, bg (nền), y≈0.22-0.35 |
| callout | chỉ vào chi tiết (đường may, logo, chất vải) | text, x,y (hộp), tx,ty (điểm chỉ) |
| price_tag | nhắc giá / khuyến mãi | text=giá mới, text2=giá cũ (gạch) |
| rating | chấm điểm 0-5 | value=4.5, text=tiêu chí, text2="4.5/5" |
| bullets | tóm tắt ưu/nhược điểm | text=tiêu đề, items=[...] hoặc text2="a|b|c", icon=check/cross |
| badge | nhãn tròn "MỚI", "-30%", "HOT" | text, text2, x,y (góc trên phải mặc định) |
| highlight_box | khoanh vùng chi tiết | x,y (tâm), w,h, text=nhãn |
| arrow | mũi tên nảy | x,y, dir=down/up/left/right |
| progress_bar | thanh tiến trình suốt video | start=0, duration=độ dài video, position=bottom/top |
| kinetic | hook, câu chốt: từng chữ rơi vào | text, text2="từ khóa|từ khóa" (đổi màu), size, y |
| glitch | công nghệ, gaming, drop nhạc | text, y |
| typewriter | tự sự, trích dẫn, câu hỏi mở đầu | text, value=ký tự/giây |
| logo_reveal | kết video | text=tên thương hiệu, text2=slogan |
| hud_frame | vlog, khám phá kiểu máy quay | text=tiêu đề, text2=thông số/ngày, start=0, duration=độ dài video |
| chapter | chia phần | text=tên chương, text2="01" |
| flash | chớp sáng (thường dùng beat_fx) | value=độ mạnh, color |
| scribble | nét vẽ tay vẽ dần | shape=circle/underline/double/cross/arrow/box, x,y,w,h, color, value=thời gian vẽ |
| counter | số chạy (view, like, đơn hàng, giá) | text="2.3M" text2="5.7M", icon=eye/heart/star/up/none, value=thời gian chạy |

## Sticker
`sticker_add emoji=sốc|lửa|tiền|like|tiệc|mắt|sao|... (hoặc dán emoji 🤯) start anim=pop|wiggle|bounce|float`
hoặc `path=<ảnh PNG nền trong>` (nhân vật 3D, logo). Mỗi sticker kèm tiếng pop (sfx=none để tắt).
Light leak chuyển cảnh: `fx_add kind=lightleak duration=0.8-1.2 intensity=0.6`.

## Hiệu ứng hạt và chuyển động máy quay
- `fx_add kind=sparkle|dust|bokeh|rays|petals|snow|rain|confetti start duration intensity`: phủ lên toàn khung.
  Sparkle cho sản phẩm mới/mỹ phẩm, confetti cho sale/khai trương, dust/rays cho tự sự/khám phá.
- `clip_motion clip=c3 mode=in|out|panL|panR|up|down strength=0.15`: Ken Burns cho ảnh/cảnh tĩnh.

## Chữ nghệ thuật 3D (ảnh vẽ sẵn, đẹp hơn price_tag)
`textart_add text="200K" start=<giây> style=gold anim=pop` — chữ vàng 3D có khối, viền, vát sáng, bóng đổ, nảy ra + tiếng ka-ching.
- style: gold (vàng), silver (bạc), red (đỏ – hợp % giảm), neon (xanh dương), green.
- anim: pop (nảy), zoom (phóng chậm), slide (trượt lên), fade, none. width=0.5-0.8 khung; y≈0.55-0.68.
- Đổi nội dung/kiểu: `textart_set clip=<id> text="250K" style=red` (tự vẽ lại).
- Dùng cho số ngắn: giá, %, "SALE", "FREESHIP". Câu dài vẫn dùng title_pop/phụ đề.

Lưu ý:
- Chữ ngắn: tiêu đề ≤ 4-5 từ, mỗi dòng bullets ≤ 28 ký tự; tiếng Việt có dấu đầy đủ.
- Thời lượng đủ đọc: ~0.35 giây/từ, tối thiểu 1.5 giây.
- Bullets hiện từng dòng cách 0.5 giây: duration ≥ 1 + 0.5 × số dòng.
- Màu: dùng 1-2 màu nhấn cho cả video (vd. thương hiệu). `color=#RRGGBB`.
- Sau khi thêm đồ họa, chạy lại `sfx_auto` để có SFX khớp từng đồ họa.
- Kiểm tra bằng `export draft=true` + `frame_grab` tại giữa mỗi đồ họa để chắc không che mặt / chữ không tràn.
