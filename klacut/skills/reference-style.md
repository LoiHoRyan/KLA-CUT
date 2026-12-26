---
name: reference-style
description: Dựng video theo VIDEO THAM CHIẾU (file hoặc link TikTok/YouTube/Facebook): AI rút ý tưởng + thiết kế thành bảng prompt theo mục, người dùng sửa bảng, rồi dựng lại nhiều lần.
---
# Video tham chiếu → bảng prompt → dựng

1. `reference_add source=<file hoặc link>` — tải (yt-dlp), tạo proxy, đo: thời lượng, số cảnh, độ dài cảnh TB, cắt/phút, BPM, % cắt trúng beat, ảnh tổng quan.
2. `reference_analyze notes="video của tôi nói về… / muốn học…"` — Gemini xem cả hình lẫn tiếng, điền BẢNG PROMPT
   (tổng quan, nhịp cắt, chữ & đồ họa, phụ đề, hiệu ứng, âm thanh, cấu trúc cảnh, ghi chú). `offline=true`: chỉ số đo.
3. Xem/sửa: `style_show`, `style_set patch={"chu": {"mau_nhan": "#FF3B3B"}, "phu_de": {"preset": "editorial"}}`.
   Ghi chú thêm của người dùng (`ghi_chu_them`) là yêu cầu ưu tiên cao nhất.
4. Dựng: `style_apply mode=base` (cắt + phụ đề + nhạc + chuyển cảnh + SFX, không cần AI) rồi TỰ thêm chữ/đồ họa theo
   mục "Chữ & motion graphics", "Hiệu ứng", "Cấu trúc cảnh" — ánh xạ vai trò cảnh (hook, ý chính, CTA…) sang đúng lúc
   người dùng nói ý tương ứng (lấy mốc từ phụ đề). Chữ trên màn lấy từ nội dung NGƯỜI DÙNG, không chép video mẫu.
   Trong app: `style_apply mode=full` làm cả 2 bước bằng agent nội bộ.
5. Mỗi lần `style_apply` dựng lại từ video gốc (không chồng lên bản cũ) → sửa bảng rồi chạy lại cho nhanh.
   Phụ đề Whisper được cache nên lần sau không phải nghe lại.
6. Mẫu dùng lại: `style_save name=...`, `style_list`, `style_load name=...`. Đoạn lệnh cho Codex: `style_prompt`.
