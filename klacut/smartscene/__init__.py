"""Smart Scene (Phase 1): kịch bản + giọng đọc + thư viện media -> kế hoạch cảnh (JSON sửa được) -> timeline -> Auto QC.

Chỉ dùng lại khối có sẵn của KLACUT: transcribe/align (mốc từng chữ), Voice V2 (giọng từng câu), _add_clip /
mg / text (timeline), export (FFmpeg). Không sinh hình, không bịa giá/thông số: chữ trên hình chỉ lấy từ dữ liệu đã duyệt.
"""
