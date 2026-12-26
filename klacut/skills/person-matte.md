---
name: person-matte
description: Tách người khỏi nền bằng AI: thay nền màu/gradient/mờ/ảnh, chữ to nằm sau người, viền sáng quanh người (kiểu edit AI captions / creator).
---
# Tách người, thay nền, chữ sau người

1. `matte_create media=m1`: AI tách người (Robust Video Matting). GPU nếu đã cài onnxruntime-gpu, không thì CPU
   (CPU khoảng 5 khung/giây ở 768px, nên video dài mất nhiều phút). Kết quả lưu lại, chạy 1 lần cho mỗi video.
   Hợp video có 1-2 người rõ ràng; tóc xù, tay cầm đồ vật, nền rối thì mép có thể lem.
2. Thay nền: `clip_background clip=c1 type=gradient color=#6C3CF0 color2=#FF3CAC speed=0.004`
   - color: màu trơn kiểu studio. gradient: chuyển màu (speed>0 thì màu chạy chậm). blur: làm mờ nền gốc (xoá phông).
     image: ảnh nền (cửa hàng, logo thương hiệu, phong cảnh).
   - Mỗi đoạn có thể một nền khác (đổi màu theo nội dung, hoặc mỗi đoạn jump-cut một màu).
3. Chữ sau người: tạo chữ rồi `set_behind clip=<g1/t1>`; phụ đề thì `set_behind clip=captions`.
   - Đẹp nhất: `title_pop` hoặc `kinetic` cỡ rất to (size 180-260), đặt ở y 0.2-0.35 (ngang đầu), để đầu che một phần chữ.
4. Viền sáng: `clip_outline clip=c1 color=#FFFFFF size=10` (trắng kiểu sticker, hoặc màu thương hiệu).
5. Kết hợp với: phụ đề `captions_preset name=scatter`, `sticker_add`, `counter`, `scribble` để ra phong cách
   "AI captions" của creator.
6. Luôn `export draft=true` rồi xem vài khung (`frame_grab`) để kiểm tra mép tóc, tay.
