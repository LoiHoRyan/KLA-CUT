---
name: sfx-music
description: Chèn hiệu ứng âm thanh (SFX) và nhạc nền cho vlog/review: tự động theo điểm nhấn, căn đỉnh SFX, mức âm lượng.
---
# SFX & nhạc nền

SFX có sẵn (tự tạo, không bản quyền): `sfx_list`. Gồm whoosh, whoosh_fast, swoosh_up, swoosh_down, pop, bubble,
click, ding, notify, cash, hit, riser, shutter, typing. Người dùng có thể chép SFX riêng vào `<dự án>/sfx/` hoặc
`~/.klacut/sfx/` rồi gọi bằng tên file.

- `sfx_auto on=["broll","text","mg"]`: tự chèn theo B-roll, chữ, motion graphics (mỗi mẫu có SFX hợp: price_tag→cash,
  rating→ding, title_pop→swoosh_up, lower_third→whoosh_fast, bullets→click, badge→bubble). Chạy lại sẽ thay bộ cũ.
- `on` có thêm `cuts`: whoosh ở mỗi chỗ nhảy cảnh. KHÔNG dùng `cuts` sau `auto_vlog_cut` dày đặc (quá nhiều tiếng);
  chỉ dùng khi chuyển cảnh thật (khác video nguồn).
- `sfx_add name=riser at=<giây>`: SFX tự căn ĐỈNH vào đúng giây đó (riser kết thúc đúng lúc reveal).
- Âm lượng: SFX 0.4-0.8; giãn cách ≥ 0.6 giây; tối đa ~1 SFX / 2-3 giây cho video nói chuyện.

## Thư viện SFX / nhạc riêng của người dùng (vd. bộ "20GB SFX for Editor")
- Nối 1 lần: `audiolib_add path=<thư mục>`. Xem nhóm: `audiolib_categories`.
- Tìm: `sfx_search query="whoosh"` (không dấu cũng được), lọc `kind=sfx|music`, `category=...`, `mood=lãng mạn|hồi hộp|sôi nổi|u ám|vinh quang|tươi sáng|truyền cảm hứng|hài hước|chill`.
- Chèn: `sfx_add name=lib:xxxx at=<giây>` (tự căn đỉnh tiếng). Nhạc nền: `music_add library=lib:xxxx volume=0.15-0.22`.
- `sfx_auto` tự lấy tiếng trong thư viện riêng (whoosh, impact, ting, camera...) khi đã nối; `use_library=false` để dùng bộ tự tạo.
- Kết quả có `warning` = nhóm dễ dính bản quyền (nhạc phim/bài hát, Conan, Tom and Jerry, Sony, Kevin MacLeod cần ghi nguồn...).
  Video bán hàng/quảng cáo: tránh các mục này (dùng `safe_only=true`), hoặc hỏi người dùng trước.

Theo nhịp nhạc (skill `dance-edit`): `analyze_beats`, `beat_markers`, `beat_snap` (kéo điểm cắt/chữ/SFX về beat),
`beat_fx kind=flash|zoom`, `beat_montage`.

Nhạc nền:
- `music_add path=<file> volume=0.18` phủ đúng độ dài video, tự lặp/cắt, fade vào 1s, ra 2s, tự hạ khi có tiếng nói.
- Video nói nhiều: volume 0.12-0.2. Đoạn không lời (B-roll dài): có thể tăng clip nhạc đó lên 0.35 bằng `clip_set`.
- Nhạc có lời dễ tranh tiếng người nói: ưu tiên nhạc không lời. Chỉ dùng nhạc người dùng có quyền sử dụng.
