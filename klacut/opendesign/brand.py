"""Bộ nhận diện thương hiệu (design system) dùng chung cho KLACUT và Open Design.
Lưu tại ~/.klacut/brands/<id>/brand.json. Xuất thành gói design system của Open Design
(manifest.json + DESIGN.md + tokens.css + logo) để agent Open Design dùng đúng màu/font/logo,
và áp vào KLACUT (kiểu phụ đề) để chữ trong video khớp với đồ họa từ Open Design."""
from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

from ..util import home_dir

COLOR_KEYS = ("primary", "secondary", "accent", "text", "background")
DEFAULT = {"name": "", "logo": "", "colors": {"primary": "#E30613", "secondary": "#111111", "accent": "#FFD400",
                                              "text": "#FFFFFF", "background": "#0B0B0C"},
           "fonts": {"heading": "Montserrat", "body": "Arial"}, "tone": "", "notes": ""}
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def brands_dir() -> Path:
    return home_dir() / "brands"


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:48] or "brand"


def validate(b: dict) -> dict:
    out = {**DEFAULT, **{k: v for k, v in b.items() if k in DEFAULT or k == "id"}}
    out["name"] = str(out["name"] or "").strip()
    if not out["name"]:
        raise ValueError("Chưa đặt tên thương hiệu")
    out["colors"] = {**DEFAULT["colors"], **(b.get("colors") or {})}
    for k in COLOR_KEYS:
        v = str(out["colors"][k]).strip()
        if not _HEX.match(v):
            raise ValueError(f"Màu '{k}' phải dạng #RRGGBB (đang là {v!r})")
        out["colors"][k] = v.upper()
    out["fonts"] = {**DEFAULT["fonts"], **(b.get("fonts") or {})}
    if out["logo"] and not Path(out["logo"]).is_file():
        raise ValueError(f"Không thấy file logo: {out['logo']}")
    out["id"] = b.get("id") or slug(out["name"])
    return out


def save(b: dict) -> dict:
    b = validate(b)
    d = brands_dir() / b["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "brand.json").write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
    return b


def load(bid: str) -> dict:
    p = brands_dir() / bid / "brand.json"
    if not p.is_file():
        raise KeyError(f"Không có bộ nhận diện '{bid}'")
    return json.loads(p.read_text(encoding="utf-8"))


def list_brands() -> list[dict]:
    d = brands_dir()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*/brand.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            continue                                  # file hỏng: bỏ qua trong danh sách, không xóa
    return out


def od_package(b: dict, out_dir: Path | None = None) -> Path:
    """Ghi gói design system theo chuẩn Open Design (od-design-system-project/v1)."""
    b = validate(b)
    pid = "klacut-" + b["id"]
    d = Path(out_dir) if out_dir else brands_dir() / b["id"] / "opendesign" / pid
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    files = {"design": "DESIGN.md", "tokens": "tokens.css"}
    logo_rel = None
    if b["logo"]:
        logo_rel = "assets/logo" + Path(b["logo"]).suffix.lower()
        (d / "assets").mkdir()
        shutil.copy2(b["logo"], d / logo_rel)
    manifest = {"schemaVersion": "od-design-system-project/v1", "id": pid, "name": b["name"],
                "category": "Brand", "description": f"Bộ nhận diện {b['name']} (từ KLACUT)",
                "source": {"type": "local", "origin": "KLACUT"}, "files": files}
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    c, f = b["colors"], b["fonts"]
    tokens = (":root {\n"
              + "".join(f"  --color-{k}: {c[k]};\n" for k in COLOR_KEYS)
              + f"  --font-heading: '{f['heading']}', sans-serif;\n  --font-body: '{f['body']}', sans-serif;\n}}\n")
    (d / "tokens.css").write_text(tokens, encoding="utf-8")
    md = [f"# {b['name']} — Design System", "", f"> Category: Brand", "> Bộ nhận diện dùng cho video ngắn dọc "
          "(TikTok/Reels/Shorts) dựng bằng KLACUT.", "", "## Colors",
          *[f"- **{k}**: `{c[k]}`" for k in COLOR_KEYS], "", "## Typography",
          f"- Heading: {f['heading']} (bold, chữ tiếng Việt có dấu phải hiển thị đúng)", f"- Body: {f['body']}", ""]
    if logo_rel:
        md += ["## Logo", f"- File: `{logo_rel}` — giữ nguyên tỉ lệ, không đổi màu, có khoảng trống quanh logo.", ""]
    if b["tone"]:
        md += ["## Tone", b["tone"], ""]
    if b["notes"]:
        md += ["## Notes", b["notes"], ""]
    md += ["## Rules", "- Vùng an toàn khung 1080×1920: tránh đặt chữ trên y<155 và dưới y>1560.",
           "- Không thêm thông tin sản phẩm, giá, khuyến mãi không có trong yêu cầu."]
    (d / "DESIGN.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return d


def caption_style(b: dict, style: dict) -> dict:
    """Áp màu/font thương hiệu vào kiểu phụ đề KLACUT (giữ các thiết lập khác)."""
    c, f = b["colors"], b["fonts"]
    return {**style, "font": f["body"], "color": c["text"], "highlight": c["accent"], "emphasis_color": c["primary"],
            "box_color": c["secondary"]}
