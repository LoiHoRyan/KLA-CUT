"""Shared clip color ranges and FFmpeg filters for preview and export."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    label: str
    lo: float
    hi: float
    default: float = 0.0
    scale: int = 1
    decimals: int = 0
    suffix: str = ""


FIELDS = {
    "temperature": Field("Nhiệt độ", -100, 100),
    "tint": Field("Sắc lục · tím", -100, 100),
    "saturation": Field("Bão hòa", 0, 3, 1, 100, decimals=1, suffix=" %"),
    "exposure": Field("Phơi sáng", -3, 3, decimals=2, suffix=" EV"),
    "brightness": Field("Độ sáng", -1, 1, scale=100, decimals=1, suffix=" %"),
    "contrast": Field("Tương phản", 0, 2, 1, 100, decimals=1, suffix=" %"),
    "highlights": Field("Vùng sáng", -100, 100),
    "shadows": Field("Vùng tối", -100, 100),
    "whites": Field("Điểm trắng", -100, 100),
    "blacks": Field("Điểm đen", -100, 100),
    "vignette": Field("Tối viền", 0, 100, suffix=" %"),
}


def has_adjustment(values: dict) -> bool:
    return any(abs(float(values.get(key, field.default)) - field.default) > 1e-3
               for key, field in FIELDS.items())


def tone_filter(values: dict) -> str | None:
    """Per-channel input gains and a smooth correction weighted by brightness."""
    temperature, tint, exposure, highlights, shadows, whites, blacks = (
        float(values.get(key, 0)) for key in ("temperature", "tint", "exposure", "highlights", "shadows", "whites", "blacks")
    )
    if not any((temperature, tint, exposure, highlights, shadows, whites, blacks)):
        return None
    gain = 2 ** exposure
    red = gain * (1 + 0.0028 * temperature + 0.0012 * tint)
    green = gain * (1 - 0.0021 * tint)
    blue = gain * (1 - 0.0028 * temperature + 0.0012 * tint)
    weights = ((highlights, "pow(val/maxval,3)*(1-val/maxval)", 0.016),
               (shadows, "(val/maxval)*pow(1-val/maxval,3)", 0.016),
               (whites, "pow(val/maxval,5)", 0.0035),
               (blacks, "pow(1-val/maxval,5)", 0.0035))
    lift = "".join(f"{value * strength:+.7f}*maxval*{weight}" for value, weight, strength in weights if value)
    return "lutrgb=" + ":".join(f"{channel}='clip(val*{amount:.7f}{lift},0,maxval)'"
                               for channel, amount in zip("rgb", (red, green, blue)))


def vignette_filter(values: dict) -> str | None:
    amount = float(values.get("vignette", 0))
    if amount > 0:
        return f"vignette=angle={amount * 0.0105:.6f}:dither=0"
    return None
