"""AI MEDIA HUNTER — tìm tư liệu (video/hình) cho sản phẩm từ ảnh mẫu, quản lý quyền sử dụng, đưa vào KLACUT.

Phase A: nhập ảnh sản phẩm -> AI (Gemini có sẵn) nhận diện + sinh từ khóa vi/en/zh -> tìm YouTube/Shorts (yt-dlp,
kết quả công khai) -> duyệt -> chỉ tải khi ĐỦ QUYỀN (Creative Commons hoặc người dùng xác nhận có quyền) -> thư viện
Documents\\KLACUT_MEDIA\\<mã>\\ + metadata.json -> 'Thêm vào dự án'.
Không vượt đăng nhập/CAPTCHA/DRM; nền tảng không có cách tìm hợp lệ hiển thị 'chưa hỗ trợ'.
"""
