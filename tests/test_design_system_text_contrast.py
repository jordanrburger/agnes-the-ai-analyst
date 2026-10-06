from __future__ import annotations

import re
from pathlib import Path

import pytest

TOKENS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "design-tokens.css"

THEME_SELECTORS = {
    "navy": (),
    "blue": (':root[data-theme="blue"]',),
    "paper": (':root[data-theme="paper"]',),
    "dark": (':root[data-theme="dark"]',),
    "dark-blue": (':root[data-theme="dark"]', ':root[data-theme="dark"][data-theme-variant="blue"]'),
    "dark-paper": (':root[data-theme="dark"]', ':root[data-theme="dark"][data-theme-variant="paper"]'),
}

GROUNDS = ("--ds-bg", "--ds-surface", "--ds-surface-dim", "--ds-surface-sunken")
TEXT_TOKENS = ("--ds-text-muted", "--ds-text-secondary", "--ds-text-primary")
PAIRS = (
    ("--ds-text-inverse", "--ds-assistant-ink"),
    ("--ds-accent-danger-ink", "--ds-accent-danger-bg"),
    ("--ds-accent-success-ink", "--ds-accent-success-bg"),
)
DARK_THEMES = ("dark", "dark-blue", "dark-paper")
AA_NORMAL_TEXT = 4.5


def _declarations(selector: str) -> dict[str, str]:
    css = TOKENS.read_text(encoding="utf-8")
    merged: dict[str, str] = {}
    for match in re.finditer(rf"^{re.escape(selector)}\s*\{{", css, re.MULTILINE):
        body = css[match.end() : css.index("\n}", match.end())]
        merged.update({name: value.strip() for name, value in re.findall(r"(--ds-[\w-]+)\s*:\s*([^;]+);", body)})
    return merged


def _theme_tokens(theme: str) -> dict[str, str]:
    tokens = _declarations(":root")
    for selector in THEME_SELECTORS[theme]:
        tokens.update(_declarations(selector))
    return tokens


def _resolve(tokens: dict[str, str], name: str) -> str:
    value = tokens.get(name, "")
    reference = re.fullmatch(r"var\((--ds-[\w-]+)\)", value)
    return _resolve(tokens, reference.group(1)) if reference else value


def _luminance(hex_value: str) -> float:
    digits = hex_value.lstrip("#")
    channels = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(foreground: str, background: str) -> float:
    lighter, darker = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _flatten(tokens: dict[str, str], value: str) -> str:
    translucent = re.fullmatch(r"rgba\(\s*(\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\s*\)", value)
    if not translucent:
        return value
    *channels, alpha = translucent.groups()
    under = _resolve(tokens, "--ds-surface").lstrip("#")
    mixed = [
        round(float(over) * float(alpha) + int(under[i : i + 2], 16) * (1 - float(alpha)))
        for over, i in zip(channels, (0, 2, 4))
    ]
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def _assert_aa(theme: str, text: str, ground: str) -> None:
    tokens = _theme_tokens(theme)
    foreground = _flatten(tokens, _resolve(tokens, text))
    background = _flatten(tokens, _resolve(tokens, ground))
    for name, value in ((text, foreground), (ground, background)):
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value), f"{theme}: {name} does not resolve to a hex value"
    ratio = _contrast(foreground, background)
    assert ratio >= AA_NORMAL_TEXT, (
        f"{theme}: {text} {foreground} on {ground} {background} measures {ratio:.2f}:1, "
        f"below the {AA_NORMAL_TEXT}:1 WCAG 1.4.3 floor"
    )


@pytest.mark.parametrize("theme", list(THEME_SELECTORS))
@pytest.mark.parametrize("ground", GROUNDS)
@pytest.mark.parametrize("text", TEXT_TOKENS)
def test_text_tokens_meet_aa_on_every_ground(theme: str, ground: str, text: str) -> None:
    _assert_aa(theme, text, ground)


@pytest.mark.parametrize("theme", list(THEME_SELECTORS))
@pytest.mark.parametrize(("text", "ground"), PAIRS)
def test_paired_tokens_meet_aa(theme: str, text: str, ground: str) -> None:
    _assert_aa(theme, text, ground)


@pytest.mark.parametrize("theme", DARK_THEMES)
def test_dark_info_callout_meets_aa(theme: str) -> None:
    _assert_aa(theme, "--ds-accent-info-ink", "--ds-accent-info-bg")
