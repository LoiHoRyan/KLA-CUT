"""Mốc 6 – AUTO QC dùng chung cho Preview, Storyboard, Timeline và Export.

findings.py : cấu trúc một phát hiện + báo cáo (không bao giờ báo ĐẠT khi một phép kiểm lỗi / không chạy)
static.py   : kiểm trên dữ liệu dự án (timeline, media, phụ đề, thương hiệu) — QC04/05/06/07/08
measure.py  : đo thật trên file video đã dựng (FFmpeg / numpy / YuNet) — QC01/02/03/04/05
engine.py   : chạy các phép kiểm, lưu báo cáo JSON + bản dễ đọc
autofix.py  : đề xuất / áp dụng sửa an toàn (snapshot, Undo, diff, QC lại phần đã sửa)
"""
