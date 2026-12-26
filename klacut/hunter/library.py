"""Thư viện tư liệu theo sản phẩm: Documents\\KLACUT_MEDIA\\<mã>\\{reference,videos,images,thumbnails}\\metadata.json.

metadata.json = {schema, code, name, topic, created, references[{file, sha256}], analysis, searches[], items{key: item}}
item = {key, platform, source_id, url, title, author, author_url, duration, width, height, vertical, thumbnail,
        license, rights{status, by, note, time}, query, found_at, file, sha256, downloaded_at, similarity}
Quyền (rights.status):
  chua_ro      — chưa rõ (mặc định): KHÔNG tải
  cc_by        — nguồn ghi Creative Commons (ghi công tác giả bắt buộc)
  cua_toi      — người dùng xác nhận là nội dung của mình
  da_xin_phep  — người dùng xác nhận đã được chủ sở hữu cho phép (ghi chú bắt buộc)
  khong_dung   — người dùng loại
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

SCHEMA = 1
RIGHTS = {"chua_ro": "Chưa rõ quyền — không tải", "cc_by": "Creative Commons (phải ghi công tác giả)",
          "cua_toi": "Nội dung của tôi", "da_xin_phep": "Đã được chủ sở hữu cho phép", "khong_dung": "Không dùng"}
DOWNLOADABLE = {"cc_by", "cua_toi", "da_xin_phep"}
TOPICS = {"auto": "Tự nhận diện", "thoi_trang": "Thời trang", "gia_dung": "Gia dụng", "the_thao": "Thể thao"}


def root() -> Path:
    env = os.environ.get("KLACUT_MEDIA_DIR")
    return Path(env) if env else Path.home() / "Documents" / "KLACUT_MEDIA"


def slug(code: str) -> str:
    s = unicodedata.normalize("NFKD", code or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")
    return s[:60] or time.strftime("SP_%Y%m%d_%H%M%S")


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic(path: Path, data: dict, attempts: int = 40) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.1)


class Product:
    def __init__(self, d: Path):
        self.dir = Path(d)
        self.file = self.dir / "metadata.json"

    # ------------------------------------------------------------ tạo / mở
    @classmethod
    def create(cls, code: str, name: str = "", topic: str = "auto", images: list[str] | None = None) -> "Product":
        if topic not in TOPICS:
            raise ValueError(f"Chủ đề phải là một trong: {', '.join(TOPICS)}")
        p = cls(root() / slug(code or name))
        for sub in ("reference", "videos", "images", "thumbnails"):
            (p.dir / sub).mkdir(parents=True, exist_ok=True)
        if not p.file.exists():
            _atomic(p.file, {"schema": SCHEMA, "code": code or p.dir.name, "name": name, "topic": topic,
                             "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "references": [], "analysis": None,
                             "searches": [], "items": {}})
        else:
            p.edit(lambda d: d.update({k: v for k, v in (("name", name), ("topic", topic)) if v}))
        for img in images or []:
            p.add_reference(img)
        return p

    @classmethod
    def open(cls, code_or_dir: str) -> "Product":
        d = Path(code_or_dir)
        p = cls(d if d.is_dir() and (d / "metadata.json").exists() else root() / slug(code_or_dir))
        if not p.file.exists():
            raise FileNotFoundError(f"Chưa có sản phẩm '{code_or_dir}' trong {root()}")
        return p

    @staticmethod
    def list_all() -> list[dict]:
        out = []
        if root().exists():
            for d in sorted(root().iterdir()):
                f = d / "metadata.json"
                if f.exists():
                    m = json.loads(f.read_text(encoding="utf-8"))
                    out.append({"code": m["code"], "name": m.get("name"), "dir": str(d), "items": len(m["items"]),
                                "downloaded": sum(1 for i in m["items"].values() if i.get("file"))})
        return out

    # ------------------------------------------------------------ dữ liệu
    def load(self) -> dict:
        for i in range(40):
            try:
                return json.loads(self.file.read_text(encoding="utf-8"))
            except PermissionError:
                if i == 39:
                    raise
                time.sleep(0.05)

    def edit(self, fn):
        from ..util import file_lock
        with file_lock(self.file):
            d = self.load()
            r = fn(d)
            _atomic(self.file, d)
            return r

    def add_reference(self, img: str) -> dict:
        src = Path(img)
        if not src.is_file():
            raise FileNotFoundError(f"Không thấy ảnh: {img}")
        from PIL import Image
        try:
            with Image.open(src) as im:
                im.verify()
        except Exception as e:
            raise ValueError(f"File không phải ảnh hợp lệ: {src.name} ({e})")
        h = sha256(src)
        d = self.load()
        ex = next((r for r in d["references"] if r["sha256"] == h), None)
        if ex:
            return ex                                        # đã có ảnh này -> không chép lại
        dst = self.dir / "reference" / f"{h[:12]}{src.suffix.lower()}"
        shutil.copy2(src, dst)
        rec = {"file": dst.name, "sha256": h, "original": src.name, "added": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.edit(lambda dd: dd["references"].append(rec))
        return rec

    def reference_paths(self) -> list[str]:
        return [str(self.dir / "reference" / r["file"]) for r in self.load()["references"]]

    def add_results(self, results: list[dict], query: str, source: str) -> dict:
        """Gộp kết quả tìm kiếm (loại trùng theo nền tảng + id). Không ghi đè quyền / file đã có."""
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        new = []

        def fn(d):
            for r in results:
                key = f"{r['platform']}:{r['source_id']}"
                if key in d["items"]:
                    it = d["items"][key]
                    it.setdefault("queries", [])
                    if query not in it["queries"]:
                        it["queries"].append(query)
                    for k, v in r.items():                  # bổ sung thông tin mới, giữ quyền / file
                        if v not in (None, "") and k not in ("rights", "file", "sha256", "downloaded_at"):
                            it[k] = v
                    continue
                it = {**r, "key": key, "queries": [query], "found_at": now,
                      "rights": r.get("rights") or {"status": "chua_ro", "by": "hệ thống", "time": now, "note": ""}}
                d["items"][key] = it
                new.append(key)
            d["searches"].append({"time": now, "source": source, "query": query, "found": len(results), "new": len(new)})
        self.edit(fn)
        return {"found": len(results), "new": new}

    def set_rights(self, key: str, status: str, note: str = "", by: str = "người dùng") -> dict:
        if status not in RIGHTS:
            raise ValueError(f"Trạng thái quyền phải là: {', '.join(RIGHTS)}")
        if status == "da_xin_phep" and not (note or "").strip():
            raise ValueError("Ghi rõ ai cho phép, khi nào, phạm vi (vd. 'NCC A đồng ý qua Zalo 03/11, dùng cho quảng cáo')")
        if status == "cc_by" and by != "nguồn":
            raise ValueError("Creative Commons chỉ được gán theo thông tin giấy phép của nguồn (bấm 'Kiểm tra quyền')")

        def fn(d):
            it = d["items"][key]
            it["rights"] = {"status": status, "by": by, "note": note.strip(), "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                            "previous": (it.get("rights") or {}).get("status")}
            return it
        return self.edit(fn)

    def set_item(self, key: str, **fields) -> dict:
        def fn(d):
            d["items"][key].update(fields)
            return d["items"][key]
        return self.edit(fn)

    def find_by_hash(self, h: str) -> dict | None:
        return next((i for i in self.load()["items"].values() if i.get("sha256") == h), None)
