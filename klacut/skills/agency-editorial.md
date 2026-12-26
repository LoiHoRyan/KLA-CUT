---
name: agency-editorial
description: Dựng kiểu agency/tạp chí (talking head giải thích, tư vấn, bán dịch vụ, review có số liệu): chữ xếp tầng hiện từng chữ, slide nền tối, số khổng lồ, bảng số liệu, icon nét, nền đen trắng sau người, chuyển cảnh mờ.
---
# Kiểu agency / editorial (như Lumie Agency)

Nhịp: người nói xen kẽ "slide giải thích" nền tối 2-4s, mỗi ý chính có 1 hình chữ. Ít sticker, ít màu: trắng + đen + 1 màu nhấn (mặc định xanh chanh #D4FF3A).

## Mẫu (mg_add template=...)
| Mẫu | Dùng khi | Ví dụ |
|---|---|---|
| editorial | tiêu đề/hook đè trên người nói (trên đầu) | text="Ngưng thu \| _thuế nhà thầu_ \| qua thẻ", y=0.06, layout=stagger; nền sáng → text_color=#141414 |
| explainer | slide toàn khung nền tối + lưới | text="Với doanh nghiệp \| _nếu có thể_ \| *tự kê khai*" |
| bignum | 1 con số chốt (đặt CÙNG LÚC explainer) | text="-7%", text2="ngân sách", y=0.5 |
| data_table | so sánh/chi phí (đặt cùng explainer) | text="Doanh nghiệp", text2="Khoản", items=["VAT ADS\|+11.76%\|không khấu trừ","Phí thẻ\|+1.5%"], y=0.32 |
| icon | minh họa nhanh cạnh người nói | icon=doc text=VAT / money / card / ban (vòng cấm đỏ) / chart / check / bell / cart; x=0.2 hoặc 0.8 |

Cú pháp chữ: `|` tách tầng, `_..._` = chú thích nhỏ nghiêng chen giữa 2 tầng, `*...*` = cụm nhấn serif nghiêng màu nhấn (to hơn). Mỗi tầng ≤ 3-4 chữ.

## Công thức 1 đoạn 30-60s
1. Hook 0-3s: `editorial` trên đầu người nói (câu hỏi/số tiền/vấn đề).
2. Mỗi ý chính: `explainer` 2.5-4s (+ `bignum` hoặc `data_table` cùng thời điểm) đúng lúc người nói nói ý đó (dùng mốc thời gian từ phụ đề).
3. Giữa các slide: người nói + `icon` nét bật cạnh (2s) hoặc `editorial` ngắn ở dưới ("gánh thêm | *chi phí*" + icon=ban đè lên).
4. Nhấn cảm xúc: `clip_background type=mono` (nền đen trắng, người giữ màu) cho 1-2 câu quan trọng.
5. Chuyển cảnh: `transition_add kind=blur all=true min_gap=1.5 sfx=true` (mờ + zoom + whoosh). Lia ngang: kind=whip.
6. Phụ đề: `captions_preset editorial` (chữ nhỏ trong hộp tối) — hoặc tắt phụ đề ở các đoạn có slide.
7. Kết: `logo_reveal` thương hiệu.
