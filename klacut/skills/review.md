---
name: review
description: Soát lỗi trước khi xuất: độ dài, chồng clip, khoảng trống, phụ đề, âm thanh, bản nháp.
---
# Soát trước khi xuất
1. `timeline_show`: độ dài tổng đúng mục tiêu? khoảng trống ngoài ý muốn? clip bị trùng nhau?
2. Mỗi clip có `src_in/src_out` hợp lý; không có đoạn quá ngắn (< 0.5s) trừ khi có chủ ý.
3. Phụ đề: có từ sai chính tả tiếng Việt, thiếu dấu không (đọc `timeline_show.captions`)? Cụm quá dài?
4. `export draft=true`, xem lại; sửa, rồi `export preset=tiktok` (xuất thật, NVENC tự động).
5. Báo cáo cho người dùng: file ở đâu, dài bao lâu, dùng bộ mã hóa nào, những gì chưa làm được.
Chỉ sửa những lỗi bạn chứng minh được; còn lại liệt kê để người dùng quyết.
