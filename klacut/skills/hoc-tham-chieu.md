---
name: hoc-tham-chieu
description: Dùng khi người dùng đính kèm ẢNH / VIDEO THAM CHIẾU (thư mục agent_refs) hoặc nói "giống video này", "theo mẫu". Xem khung hình bằng ref_view, rút bảng thông số bằng số đo thật (nhịp cắt, chữ, màu, vị trí, chuyển cảnh, phụ đề, âm thanh), ánh xạ sang công cụ KLACUT, rồi lặp ref_compare (chấm điểm bằng số đo) đến khi đạt.
---
# Học tham chiếu → bảng thông số → dựng giống → so lại

## 1. Xem tham chiếu (không đoán)
- `ref_view` (không tham số = lần đính kèm mới nhất; `video=1` chỉ xem video 1) → ảnh lưới khung hình có ghi giây
  + `facts`: thời lượng, số cảnh, `shot_avg` (độ dài cảnh trung bình), `cuts` (mốc cắt), `bpm`, `cuts_on_beat`, khổ hình.
- Dù đã nhận ảnh đính kèm hay chưa, vẫn gọi `ref_view` để có số đo + mốc giây.
- Video mẫu dài / nhiều cảnh hoặc cần bảng prompt chi tiết: `reference_add source=<file gốc>` (skill `reference-style`).

## 2. Bảng thông số T1…Tn (mỗi dòng phải có số hoặc mô tả đo được)
| Hạng mục | Ghi gì |
|---|---|
| Nhịp cắt | cảnh TB = `shot_avg` giây; `cuts_on_beat` ≥ 0,5 → cắt theo beat; tổng thời lượng |
| Khổ hình | 9:16 / 16:9 / 1:1; chủ thể giữa hay lệch |
| Chữ trên hình | vị trí (trên / giữa / dưới, % chiều cao), chữ cao ≈ ? % khung, kiểu (đậm, viền, nền khối, xếp tầng), màu chữ + màu nhấn (HEX ước lượng), cách hiện (pop, gõ chữ, trượt), giữ bao lâu |
| Phụ đề | có / không, tô màu từng từ, vị trí, số chữ mỗi dòng |
| Đồ họa | khung, icon, mũi tên, thẻ giá, sơ đồ… (skill `motion-graphics`, `explainer-graphics`) |
| Chuyển cảnh / hiệu ứng | LIỆT KÊ từng loại thấy trong khung mẫu (thẻ hiện ra, icon, nút, khung viền phát sáng, chữ gõ, checklist, mũi tên, zoom giật, flash, trượt…) + mốc giây; `ref_compare.hieu_ung.mau` = số lần thay đổi hình / 10 s |
| Màu | ấm / lạnh, tương phản, bộ lọc gần nhất |
| Âm thanh | nhạc (BPM), SFX ở điểm nhấn, hạ nhạc khi nói |
| Cấu trúc | hook (0–3 s) → thân → CTA; mốc giây từng phần |

## 3. Ánh xạ sang video của người dùng
- CHỈ học phong cách: KHÔNG chép logo, tên thương hiệu, chữ, người, nhạc có bản quyền của mẫu. Chữ trên hình lấy từ
  nội dung / lời nói của người dùng.
- "Không chép chữ của mẫu" KHÔNG có nghĩa là "không thêm chữ". Mẫu có tiêu đề / thẻ / chữ nhấn thì video của bạn
  cũng PHẢI có lớp chữ / đồ họa CÙNG KIỂU (vị trí, cỡ, màu nhấn, nền khối, cách hiện) với NỘI DUNG CỦA NGƯỜI DÙNG
  (vd mẫu "BƯỚC 1 – ĐỌC WIKIPEDIA" → của bạn "BƯỚC 1 – DỰNG KHUNG SẮT" theo lời nói / phụ đề). Đã có phụ đề sẵn trong
  footage thì đặt chữ mới ở vùng khác để không chồng.
- Mẫu là video ĐỒ HỌA / SLIDE (nền phẳng tối, chữ, thẻ) còn của bạn là CẢNH QUAY: KHÔNG kéo màu cả khung cho tối như
  nền mẫu (làm xấu cảnh quay). Giữ màu cảnh quay tự nhiên, thêm lớp đồ họa kiểu mẫu (skill `explainer-graphics`,
  `motion-graphics`), màu nhấn = `mau_nhan` của `ref_compare`.
- MỌI thẻ chữ / tiêu đề cũng mang màu nhấn của mẫu (viền, nền khối, chữ nhấn hoặc vạch màu), không để chữ trắng nền
  đen trơn khi mẫu dùng màu nhấn; icon / đồ họa đủ lớn để đọc trên điện thoại (chữ cao ≥ 3 % khung).
- Đặt vai trò cảnh (hook, ý chính, CTA) đúng lúc người dùng nói ý tương ứng (mốc từ phụ đề).
- Thời lượng khác mẫu → giữ TỈ LỆ (vd. hook = 10 % đầu) và giữ độ dài cảnh trung bình.
- Không có công cụ làm giống 1 hạng mục → làm cách gần nhất và ghi rõ trong báo cáo, không bỏ qua im lặng.

## 4. So lại với mẫu BẰNG SỐ ĐO — vòng lặp dựng → chụp → so → sửa
- Video tham chiếu: gọi `ref_compare` (bỏ trống = tự ghép khung theo tỉ lệ thời lượng; muốn so đúng khoảnh khắc thì
  truyền `pairs=[[giây mẫu, giây timeline], …]`, vd hook của mẫu ↔ hook của bạn). Kết quả: `diem` 0–100,
  `tong_hop` (mỗi mục ĐẠT x/y + `goi_y` lệnh sửa: exposure / contrast / saturation / temperature, dời chữ, số điểm cắt),
  ảnh ghép MẪU | BẠN để nhìn.
- ĐỌC `huong_dan` TRƯỚC (nếu có) — nó cho biết loại mẫu và việc chính phải làm.
- HIỆU ỨNG là thứ người xem thấy rõ nhất: mục "Mật độ hiệu ứng" LỆCH thì PHẢI thêm đủ số và đủ LOẠI (≥ 3 loại:
  đồ họa `mg_add` callout / bullets / icon / highlight_box / typewriter / kinetic, `transition_add`, `sfx_auto` /
  `sfx_add`, `fx_add`…) theo danh sách hiệu ứng đã liệt kê ở bảng T — chỉ thêm chữ `pop` là CHƯA đủ.
  `dat_nguong` chỉ true khi điểm ≥ 80 VÀ đủ hiệu ứng.
- `goi_y` là lệnh với giá trị ĐÍCH cho đúng clip (vd `clip_color clip=c2 exposure=-0.40`): đặt thẳng giá trị đó, KHÔNG
  cộng dồn. Mục "không áp dụng" không tính điểm, đừng sửa.
- Sửa ĐÚNG các mục LỆCH (không sửa mục đã ĐẠT) → gọi lại `ref_compare`. Dừng khi `diem` ≥ 80 hoặc sau 3 vòng; điểm
  giảm so với vòng trước → Hoàn tác (`undo`) thay đổi vừa làm rồi thử cách khác.
- Mục bố cục / bảng màu lệch vì NỘI DUNG video khác mẫu (khác cảnh, khác sản phẩm) thì không cố ép — ghi rõ trong báo cáo.
- Ảnh tham chiếu (không có video): dùng `timeline_frames` + `ref_view` để so bằng mắt như trước.
- Báo cáo thêm cột "So với mẫu" và dòng điểm các vòng (`diem_cac_lan`).
