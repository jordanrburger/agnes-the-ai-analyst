from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

FONT_CHOICES = ("default", "serif", "sans")
WIDTH_CHOICES = ("normal", "wide", "full")

_TYPOGRAPHY_PATH = Path(__file__).resolve().parent / "typography.json"
_FONTS_ROOT = Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "artifacts" / "fonts"


@dataclass(frozen=True)
class PageSettings:
    heading: str = "default"
    body: str = "default"
    width: str = "normal"


@lru_cache(maxsize=1)
def typography() -> dict[str, Any]:
    return json.loads(_TYPOGRAPHY_PATH.read_text(encoding="utf-8"))


def _choice(value: Any, allowed: tuple[str, ...], fallback: str) -> str:
    return value if isinstance(value, str) and value in allowed else fallback


def from_agnes(agnes: Any) -> PageSettings:
    if not isinstance(agnes, dict):
        return PageSettings()
    font = agnes.get("font")
    if not isinstance(font, dict):
        font = {}
    return PageSettings(
        heading=_choice(font.get("heading"), FONT_CHOICES, "default"),
        body=_choice(font.get("body"), FONT_CHOICES, "default"),
        width=_choice(agnes.get("width"), WIDTH_CHOICES, "normal"),
    )


@lru_cache(maxsize=16)
def _encoded(directory: str, file: str) -> str:
    raw = (_FONTS_ROOT / directory / file).read_bytes()
    return base64.b64encode(raw).decode("ascii")


def _family_key(choice: str) -> str:
    return typography()["fonts"][choice]


def _font_faces(family_key: str) -> str:
    family = typography()["families"][family_key]
    blocks = []
    for face in family["faces"]:
        data = _encoded(family["directory"], face["file"])
        blocks.append(
            "@font-face{"
            f"font-family:'{family['name']}';"
            f"font-style:{face['style']};"
            f"font-weight:{face['weight']};"
            "font-display:swap;"
            f"src:url(data:font/woff2;base64,{data}) format('woff2');"
            f"unicode-range:{face['unicode_range']}"
            "}"
        )
    return "\n".join(blocks)


def _number(value: float) -> str:
    return f"{value:g}"


def _typography_rules(settings: PageSettings) -> str:
    spec = typography()
    heading_stack = spec["families"][_family_key(settings.heading)]["stack"]
    body_stack = spec["families"][_family_key(settings.body)]["stack"]
    width = spec["widths"][settings.width]
    rules = [
        f":root{{--agnes-heading-font:{heading_stack};--agnes-body-font:{body_stack}}}",
        (
            "body{font-family:var(--agnes-body-font);"
            f"font-size:{_number(spec['body']['size_px'])}px;"
            f"line-height:{_number(spec['body']['line_height'])}}}"
        ),
        f"main{{max-width:{width}}}",
        f"p{{margin:0 0 {_number(spec['paragraph']['margin_bottom_rem'])}rem}}",
    ]
    for level in sorted(spec["headings"]):
        h = spec["headings"][level]
        spacing = f";letter-spacing:{_number(h['letter_spacing_em'])}em" if "letter_spacing_em" in h else ""
        rules.append(
            f"h{level}{{font-family:var(--agnes-heading-font);"
            f"font-size:{_number(h['size_rem'])}rem;"
            f"line-height:{_number(h['line_height'])};"
            f"font-weight:{h['weight']};"
            f"margin:{_number(h['margin_top_rem'])}rem 0 {_number(h['margin_bottom_rem'])}rem"
            f"{spacing}}}"
        )
    rules.append("h1:first-child,h2:first-child,h3:first-child{margin-top:0}")
    return "\n".join(rules)


def page_css(settings: PageSettings) -> str:
    families: list[str] = []
    for choice in (settings.body, settings.heading):
        key = _family_key(choice)
        if key not in families:
            families.append(key)
    faces = "\n".join(_font_faces(key) for key in families)
    return f'<style id="agnes-page">\n{faces}\n{_typography_rules(settings)}\n</style>'
