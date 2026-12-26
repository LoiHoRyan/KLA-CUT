---
name: lam-dung-yeu-cau
description: BẮT BUỘC cho MỌI yêu cầu dựng / sửa video trong KLACUT. Tách lời người dùng thành checklist có thông số, làm từng mục, tự chụp hình kết quả timeline để kiểm, báo cáo bảng ĐẠT / CHƯA ĐẠT.
---
# Làm đúng yêu cầu: checklist → làm → tự kiểm bằng hình → báo cáo

## 1. Tách yêu cầu thành checklist (trước khi gọi công cụ sửa)
- Đọc lại NGUYÊN VĂN yêu cầu. Mỗi ý cụ thể là 1 dòng Y1, Y2…: *làm gì*, *ở đâu / lúc nào*, *thông số*
  (giây, màu HEX, cỡ chữ, vị trí, số lượng, tổng thời lượng).
- Chữ người dùng gõ (nhất là trong ngoặc kép) → dùng NGUYÊN VĂN: không sửa chính tả, không dịch, không thêm/bớt dấu câu,
  không đổi hoa/thường trừ khi được nhờ.
- Không nói rõ thì dùng mặc định của skill thể loại và ghi "(mặc định)". KHÔNG tự thêm việc không được nhờ
  (nhạc, SFX, chuyển cảnh, chữ, lọc màu…) trừ khi tham chiếu có hạng mục đó — mà tham chiếu CÓ thì PHẢI làm (vd mẫu
  có tiêu đề / thẻ chữ thì video của bạn cũng phải có, bằng nội dung của người dùng).
- Mâu thuẫn thì ưu tiên: lời người dùng > ghi chú kèm tham chiếu > tham chiếu > mặc định của skill.
- Chỉ hỏi lại khi thật sự mơ hồ VÀ làm sai sẽ tốn công (vd. không biết dùng clip nào): hỏi 1 câu ngắn rồi dừng.
  Còn lại tự quyết và ghi giả định vào checklist.
- Có ảnh / video tham chiếu → làm skill `hoc-tham-chieu` trước, gộp bảng thông số T1, T2… vào checklist.

## 2. Lấy dữ liệu thật trước khi làm
- `timeline_show`, `media_list`: lấy đúng ID (c1, m1…), độ dài, khổ hình. Không đoán ID / thời lượng.
- Cần mốc lời nói → lấy từ phụ đề / transcript (công cụ `captions_*`), không ước lượng.

## 3. Làm
- Video có lời nói: TẠO PHỤ ĐỀ TRƯỚC (`captions_generate`) rồi mới đặt chữ / đồ họa: mỗi thẻ bắt đầu ĐÚNG đầu câu nói
  có nội dung khớp chữ (± 0,5 s) và kết thúc khi ý đó nói xong — không rải theo khoảng đều, không đoán theo hình.
- Mỗi lúc chỉ 1 thẻ chữ / đồ họa chính (không tính phụ đề); đồ họa hiện thì tiêu đề tạm ẩn hoặc rút ngắn.
- Footage ĐÃ CÓ phụ đề in sẵn trong hình (thấy ở `timeline_frames` / `contact_sheet`) mà người dùng không nhờ thêm phụ
  đề: vẫn `captions_generate` để lấy mốc lời nói, rồi ẨN phụ đề mới bằng `track_set track=CAP hidden=true` — tránh
  2 lớp phụ đề trùng nhau. Báo rõ trong báo cáo.
- Mỗi mục checklist ứng với công cụ cụ thể của KLACUT. Gom thao tác cùng loại.
- Sau mỗi nhóm thay đổi lớn: `timeline_show` xác nhận vị trí, thời lượng, track.

## 4. Tự kiểm bằng HÌNH (bắt buộc trước khi báo xong)
- `timeline_frames times=[…]` tại các mốc có chữ / đồ họa / chuyển cảnh vừa làm (tối đa 12 mốc) → NHÌN ảnh và đối chiếu
  từng mục: chữ đúng nguyên văn, đủ dấu tiếng Việt, không tràn khung, không che mặt / sản phẩm, nằm trong vùng an toàn
  9:16 (cách mép trên ~12 %, mép dưới ~20 %), màu / cỡ / vị trí đúng thông số.
- Có video tham chiếu: chạy vòng `ref_compare` (chấm điểm bằng số đo, gợi ý lệnh sửa) theo skill `hoc-tham-chieu`
  đến khi điểm ≥ 80 hoặc hết 3 vòng; ảnh tham chiếu: so với ảnh `ref_view` cùng loại khung.
- Mục CHƯA ĐẠT → sửa → chụp lại. Tối đa 2 vòng; vẫn chưa được thì nói rõ lý do và cách khắc phục.

## 5. Báo cáo (tiếng Việt có dấu, ngắn)
| Mục | Yêu cầu | Đã làm (công cụ, mốc giây) | Kết quả |
|---|---|---|---|
Sau bảng: 1–2 dòng giả định đã tự quyết + 1 gợi ý bước tiếp. Không nói "xong" khi còn mục CHƯA ĐẠT mà không nêu.
