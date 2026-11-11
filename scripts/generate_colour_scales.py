from __future__ import annotations

import argparse
import math
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CSS_OUT = REPO / "app" / "web" / "static" / "css" / "colour-scales.css"

LIGHT_L = (0.993, 0.982, 0.962, 0.938, 0.912, 0.882, 0.842, 0.782, None, None, 0.5, 0.24)
DARK_L = (0.175, 0.205, 0.25, 0.28, 0.31, 0.35, 0.405, 0.48, None, None, 0.8, 0.93)
LIGHT_C = (0.06, 0.12, 0.24, 0.34, 0.44, 0.54, 0.66, 0.82, 1.0, 1.0, 0.92, 0.6)
DARK_C = (0.16, 0.22, 0.34, 0.42, 0.5, 0.58, 0.66, 0.8, 1.0, 1.0, 0.7, 0.32)

SCALES = {
    "neutral": {"hue": 280, "chroma": 0.014, "key": "#8b8d98", "neutral": True},
    "ink": {"hue": 280, "chroma": 0.02, "key": "#111218", "dark_key_l": 0.94, "dark_chroma": 0.01},
    "blue": {"hue": 256, "chroma": 0.2, "key": "#097cf7"},
    "violet": {"hue": 287, "chroma": 0.21, "key": "#7a5cf0"},
    "teal": {"hue": 192, "chroma": 0.12, "key_l": 0.66},
    "purple": {"hue": 298, "chroma": 0.19, "key_l": 0.58},
    "green": {"hue": 150, "chroma": 0.14, "key": "#46a758"},
    "amber": {"hue": 84, "chroma": 0.16, "key": "#ffc53d", "text_hue": 62},
    "red": {"hue": 25, "chroma": 0.19, "key": "#e5484d"},
}

CHART = ("#1b9cf0", "#f59e0b", "#7247f0", "#08b6af", "#e356a2", "#2eba7a", "#b25df0", "#f3a677")


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def oklch_to_rgb(l: float, c: float, h: float) -> tuple[float, float, float]:
    a = c * math.cos(math.radians(h))
    b = c * math.sin(math.radians(h))
    l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    r = 4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
    g = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
    bl = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_
    return (_linear_to_srgb(r), _linear_to_srgb(g), _linear_to_srgb(bl))


def hex_to_oklch(value: str) -> tuple[float, float, float]:
    digits = value.lstrip("#")
    r, g, b = (_srgb_to_linear(int(digits[i : i + 2], 16) / 255) for i in (0, 2, 4))
    l_ = (0.4122214708 * r + 0.5363015470 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    lightness = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return (lightness, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360)


def in_gamut(rgb: tuple[float, float, float]) -> bool:
    return all(-0.0005 <= c <= 1.0005 for c in rgb)


def to_hex(l: float, c: float, h: float) -> str:
    while c > 0 and not in_gamut(oklch_to_rgb(l, c, h)):
        c -= 0.002
    rgb = oklch_to_rgb(l, max(c, 0), h)
    return "#" + "".join(f"{round(min(max(ch, 0), 1) * 255):02x}" for ch in rgb)


def luminance(value: str) -> float:
    digits = value.lstrip("#")
    r, g, b = (_srgb_to_linear(int(digits[i : i + 2], 16) / 255) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _text_step(l: float, c: float, h: float, grounds: list[str], dark: bool, floor: float = 4.6) -> str:
    for _ in range(80):
        value = to_hex(l, c, h)
        if all(contrast(value, g) >= floor for g in grounds):
            return value
        l += 0.008 if dark else -0.008
    return value


def scale(spec: dict, dark: bool) -> list[str]:
    if dark and "dark" in spec:
        spec = {k: v for k, v in spec.items() if k not in ("key", "key_l", "dark")} | spec["dark"]
    hue, chroma = spec["hue"], spec["chroma"]
    key = spec.get("key")
    if key and not dark:
        key_l, chroma, hue = hex_to_oklch(key)
    elif dark:
        key_l = spec.get("dark_key_l", spec.get("key_l", hex_to_oklch(key)[0] if key else 0.6))
        if key and "dark_key_l" not in spec:
            _, chroma, hue = hex_to_oklch(key)
        chroma = spec.get("dark_chroma", chroma)
    else:
        key_l = spec["key_l"]
    lightness, factors = (DARK_L, DARK_C) if dark else (LIGHT_L, LIGHT_C)
    steps: list[str] = []
    for index in range(12):
        l = lightness[index]
        if index == 8:
            l = key_l
        elif index == 9:
            l = key_l + (0.05 if dark or key_l < 0.4 else -0.045)
        c = chroma * factors[index]
        if spec.get("neutral"):
            c = min(c, spec.get("text_cap", 0.035) if index >= 10 else 0.02)
        if index >= 10:
            hue = spec.get("text_hue", hue)
            grounds = [steps[0], steps[1], steps[2]] + ([] if dark else ["#ffffff"])
            steps.append(_text_step(l, c, hue, grounds, dark))
        elif index == 8 and key and not dark:
            steps.append(key.lower())
        else:
            steps.append(to_hex(l, c, hue))
    return steps


def chart() -> list[str]:
    return list(CHART)


def palette() -> dict:
    out: dict = {"light": {}, "dark": {}}
    for mode, dark in (("light", False), ("dark", True)):
        out[mode]["scales"] = {name: scale(spec, dark) for name, spec in SCALES.items()}
        out[mode]["chart"] = chart()
    return out


def mix(a: str, b: str, weight: float) -> str:
    la, ca, ha = hex_to_oklch(a)
    lb, cb, _ = hex_to_oklch(b)
    return to_hex(la * weight + lb * (1 - weight), ca * weight + cb * (1 - weight), ha)


def css(data: dict) -> str:
    def block(selector: str, mode: str) -> str:
        lines = [f"{selector} {{"]
        for name, steps in data[mode]["scales"].items():
            for i, v in enumerate(steps):
                lines += [f"    --ds-scale-{name}-{i + 1}: {v};"]
        for name, steps in data[mode]["scales"].items():
            l, c, h = hex_to_oklch(steps[8])
            h = SCALES[name].get("text_hue", h)
            grounds = steps[:3] + ([] if mode == "dark" else ["#ffffff"])
            lines += [f"    --ds-scale-{name}-mark: {_text_step(l, c, h, grounds, mode == 'dark', 3.1)};"]
        neutral = data[mode]["scales"]["neutral"]
        strong = mix(neutral[10], neutral[11], 0.55)
        lines += [f"    --ds-scale-neutral-11-strong: {strong};"]
        for i, v in enumerate(data[mode]["chart"]):
            lines += [f"    --ds-scale-chart-{i + 1}: {v};"]
        return "\n".join(lines) + "\n}\n"

    return block(":root", "light") + "\n" + block(':root[data-theme="dark"]', "dark")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = palette()
    rendered_css = css(data)
    if args.check:
        stale = [p for p, body in ((CSS_OUT, rendered_css),) if p.read_text() != body]
        raise SystemExit(f"stale: {stale}" if stale else 0)
    CSS_OUT.write_text(rendered_css)


if __name__ == "__main__":
    main()
