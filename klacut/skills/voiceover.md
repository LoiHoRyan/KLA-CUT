---
name: voiceover
description: Viết lời đọc vừa độ dài clip và tạo giọng đọc TTS tiếng Việt.
---
# Giọng đọc
1. Đo mục tiêu: tiếng Việt đọc ~ 3.5-4.5 từ/giây. Clip 40s ~ 140-170 từ tối đa.
2. Viết lời theo từng đoạn khớp với hình, có dấu đầy đủ; câu ngắn, không dùng số/viết tắt khó đọc (viết "ba mươi" thay vì "30" nếu đọc sai).
3. `tts_add text="..." voice=vi-VN-HoaiMyNeural start=<giây>` (role=voice tự động hạ nhạc nền). Giọng nam:
   `vi-VN-NamMinhNeural`. Chỉnh tốc độ bằng `rate="+10%"`.
4. Đọc `timeline_show` để kiểm tra đoạn TTS không dài hơn đoạn hình tương ứng; nếu dài, rút gọn lời rồi tạo lại.
5. TTS ngoài (VieNeu...): đặt `tts_command` trong ~/.klacut/config.json và gọi `tts_add provider=command`.
