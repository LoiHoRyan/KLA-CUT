"""Edit Decision List (EDL) nội bộ của Quick Edit.

Mỗi mục: asset (nguồn), đường dẫn nguồn, đoạn nguồn in/out, vị trí timeline in/out, track, lý do chọn, điểm chất
lượng, liên kết lời thoại, preset, hiệu ứng, trạng thái duyệt. EDL lưu được, sửa được; Mốc 2 chuyển EDL thành
sequence thật trên Timeline V3.

Storyboard = các mục track V1 theo thứ tự thời gian. Mọi thao tác Storyboard (thêm, xóa, đổi chỗ, đổi thời lượng)
sửa thẳng EDL rồi xếp lại V1 liền nhau từ 0 — không có bản dữ liệu thứ hai nên Storyboard và EDL không thể lệch.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

APPROVAL = ("pending", "approved", "rejected")
APPROVAL_LABEL = {"pending": "Chờ duyệt", "approved": "Đã duyệt", "rejected": "Loại"}
TRACKS = ("V1", "V2", "V3", "A1", "A2", "A3", "A4", "T1")
IMAGE_DEFAULT = 3.0
VIDEO_DEFAULT = 5.0
MIN_LEN = 0.1
EPS = 1e-6


class EDLError(ValueError):
    pass


@dataclass
class EDLEntry:
    id: str
    asset_id: str
    source_path: str
    kind: str                       # video | image | audio
    src_in: float
    src_out: float
    tl_in: float = 0.0
    tl_out: float = 0.0
    track: str = "V1"
    reason: str = ""                # lý do chọn cảnh (người dùng / AI ghi)
    quality: float | None = None    # điểm chất lượng 0..1 (Mốc 2 – phân tích thật; None = chưa phân tích)
    script_link: str | None = None  # id câu / ý lời thoại
    preset: str | None = None
    effects: list = field(default_factory=list)
    approval: str = "pending"
    note: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.tl_out - self.tl_in)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "EDLEntry":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class EDL:
    entries: list = field(default_factory=list)
    counter: int = 0

    # ---------------------------------------------------------------- lưu / đọc
    def to_dict(self) -> dict:
        return {"counter": self.counter, "entries": [e.to_dict() for e in self.entries]}

    @classmethod
    def from_dict(cls, d: dict | None) -> "EDL":
        d = d or {}
        return cls([EDLEntry.from_dict(x) for x in d.get("entries", [])], int(d.get("counter", 0)))

    # ---------------------------------------------------------------- truy vấn
    def get(self, eid: str) -> EDLEntry:
        for e in self.entries:
            if e.id == eid:
                return e
        raise EDLError(f"Không có cảnh '{eid}' trong EDL")

    def track(self, tid: str) -> list:
        return sorted((e for e in self.entries if e.track == tid), key=lambda e: (e.tl_in, e.id))

    def storyboard(self) -> list:
        return self.track("V1")

    def total_duration(self) -> float:
        return max((e.tl_out for e in self.entries), default=0.0)

    # ---------------------------------------------------------------- kiểm tra
    def validate(self, sources: dict | None = None) -> list:
        """Danh sách lỗi (rỗng = hợp lệ). sources: {asset_id: entry nguồn} để đối chiếu thời lượng / trạng thái."""
        errs = []
        ids = [e.id for e in self.entries]
        if len(set(ids)) != len(ids):
            errs.append("Trùng id cảnh trong EDL")
        for e in self.entries:
            if e.track not in TRACKS:
                errs.append(f"{e.id}: track không hợp lệ '{e.track}'")
            if e.approval not in APPROVAL:
                errs.append(f"{e.id}: trạng thái duyệt không hợp lệ '{e.approval}'")
            if e.src_out - e.src_in < MIN_LEN - EPS:
                errs.append(f"{e.id}: đoạn nguồn quá ngắn / ngược (in {e.src_in}, out {e.src_out})")
            if e.tl_out - e.tl_in < MIN_LEN - EPS or e.tl_in < -EPS:
                errs.append(f"{e.id}: vị trí timeline không hợp lệ ({e.tl_in}–{e.tl_out})")
            if e.kind != "image" and abs((e.tl_out - e.tl_in) - (e.src_out - e.src_in)) > 1e-3:
                errs.append(f"{e.id}: độ dài timeline khác độ dài đoạn nguồn")
            if e.quality is not None and not 0.0 <= float(e.quality) <= 1.0:
                errs.append(f"{e.id}: điểm chất lượng phải trong 0..1")
            if sources is not None:
                s = sources.get(e.asset_id)
                if s is None:
                    errs.append(f"{e.id}: nguồn '{e.asset_id}' không còn trong danh sách")
                else:
                    if s.get("status") != "ok":
                        errs.append(f"{e.id}: nguồn '{s.get('name')}' đang lỗi / thiếu file")
                    if e.kind != "image" and e.src_out > float(s.get("duration") or 0) + 1e-3:
                        errs.append(f"{e.id}: điểm out vượt quá thời lượng nguồn")
        for tid in {e.track for e in self.entries}:
            tr = self.track(tid)
            for a, b in zip(tr, tr[1:]):
                if a.tl_out > b.tl_in + 1e-3:
                    errs.append(f"{tid}: cảnh {a.id} chồng lên {b.id}")
        return errs

    # ---------------------------------------------------------------- storyboard (track V1)
    def _new_id(self) -> str:
        self.counter += 1
        return f"e{self.counter:04d}"

    def relayout(self, order: list | None = None) -> None:
        """Xếp V1 liền nhau từ 0 theo thứ tự (mặc định thứ tự thời gian hiện tại)."""
        sb = order if order is not None else self.storyboard()
        t = 0.0
        for e in sb:
            d = e.duration if e.duration > EPS else (e.src_out - e.src_in)
            e.tl_in = round(t, 3)
            e.tl_out = round(t + d, 3)
            t = e.tl_out

    def add(self, source: dict, index: int | None = None, duration: float | None = None,
            src_in: float | None = None, reason: str = "") -> EDLEntry:
        kind = source.get("kind")
        if kind not in ("video", "image"):
            raise EDLError("Storyboard chỉ nhận video hoặc hình ảnh (âm thanh dùng làm nhạc / giọng ở bước Cấu hình)")
        if source.get("status") != "ok":
            raise EDLError(f"Không thêm được '{source.get('name')}': file lỗi hoặc không còn trên máy")
        if kind == "image":
            d = float(duration) if duration else IMAGE_DEFAULT
            if d < MIN_LEN:
                raise EDLError("Thời lượng ảnh quá ngắn")
            a, b = 0.0, d
        else:
            sd = float(source.get("duration") or 0)
            a = float(src_in or 0.0)
            d = float(duration) if duration else min(VIDEO_DEFAULT, max(sd - a, 0.0))
            if a < 0 or a + d > sd + 1e-3 or d < MIN_LEN:
                raise EDLError(f"Đoạn nguồn {a:.2f}–{a + d:.2f}s nằm ngoài video ({sd:.2f}s)")
            b = a + d
        e = EDLEntry(self._new_id(), source["id"], source["path"], kind, round(a, 3), round(b, 3),
                     0.0, round(b - a, 3), "V1", reason=reason)
        sb = self.storyboard()
        i = len(sb) if index is None else max(0, min(int(index), len(sb)))
        sb.insert(i, e)
        self.entries.append(e)
        self.relayout(sb)
        return e

    def move(self, eid: str, index: int) -> None:
        sb = self.storyboard()
        e = self.get(eid)
        if e not in sb:
            raise EDLError("Chỉ đổi chỗ được cảnh trên storyboard (V1)")
        sb.remove(e)
        sb.insert(max(0, min(int(index), len(sb))), e)
        self.relayout(sb)

    def reorder(self, ids: list) -> None:
        sb = self.storyboard()
        if sorted(ids) != sorted(e.id for e in sb):
            raise EDLError("Danh sách thứ tự không khớp các cảnh trên storyboard")
        self.relayout([self.get(i) for i in ids])

    def remove(self, eid: str) -> None:
        e = self.get(eid)
        self.entries.remove(e)
        if e.track == "V1":
            self.relayout()

    def remove_asset(self, asset_id: str) -> int:
        n = len(self.entries)
        self.entries = [e for e in self.entries if e.asset_id != asset_id]
        self.relayout()
        return n - len(self.entries)

    def set_range(self, eid: str, source: dict, src_in: float | None = None, src_out: float | None = None,
                  duration: float | None = None) -> None:
        e = self.get(eid)
        if e.kind == "image":
            d = float(duration if duration is not None else (src_out if src_out is not None else e.src_out))
            if d < MIN_LEN:
                raise EDLError("Thời lượng ảnh quá ngắn")
            e.src_in, e.src_out = 0.0, round(d, 3)
        else:
            sd = float(source.get("duration") or 0)
            a = float(e.src_in if src_in is None else src_in)
            b = float(a + duration) if duration is not None else float(e.src_out if src_out is None else src_out)
            if a < 0 or b > sd + 1e-3 or b - a < MIN_LEN:
                raise EDLError(f"Đoạn {a:.2f}–{b:.2f}s không hợp lệ với video {sd:.2f}s")
            e.src_in, e.src_out = round(a, 3), round(b, 3)
        e.tl_out = round(e.tl_in + (e.src_out - e.src_in), 3)
        if e.track == "V1":
            self.relayout()

    def replace(self, eid: str, source: dict, src_in: float = 0.0, duration: float | None = None,
                reason: str = "", quality: float | None = None) -> EDLEntry:
        """Thay cảnh bằng đoạn khác (giữ vị trí; giữ thời lượng nếu nguồn đủ dài)."""
        e = self.get(eid)
        kind = source.get("kind")
        if kind not in ("video", "image") or source.get("status") != "ok":
            raise EDLError(f"Không thay được bằng '{source.get('name')}' (chỉ video / ảnh dùng được)")
        d = float(duration if duration is not None else e.duration)
        if kind == "image":
            a, b = 0.0, d
        else:
            sd = float(source.get("duration") or 0)
            a = max(0.0, min(float(src_in), sd - MIN_LEN))
            b = min(a + d, sd)
            if b - a < MIN_LEN:
                raise EDLError("Đoạn thay thế quá ngắn")
        e.asset_id, e.source_path, e.kind = source["id"], source["path"], kind
        e.src_in, e.src_out = round(a, 3), round(b, 3)
        e.tl_out = round(e.tl_in + (e.src_out - e.src_in), 3)
        e.reason = reason or f"Thay bằng {source.get('name')} ({a:.2f}–{b:.2f}s)"
        e.quality = quality
        e.approval = "pending"
        if e.track == "V1":
            self.relayout()
        return e

    def set_fields(self, eid: str, **kw) -> None:
        e = self.get(eid)
        for k, v in kw.items():
            if k == "approval" and v not in APPROVAL:
                raise EDLError(f"Trạng thái duyệt không hợp lệ: {v}")
            if k not in ("reason", "note", "approval", "preset", "script_link", "effects"):
                raise EDLError(f"Không sửa trực tiếp trường '{k}'")
            setattr(e, k, v)
