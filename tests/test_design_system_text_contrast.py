from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css"
TOKENS = CSS / "design-tokens.css"
LOOK_NEXT = CSS / "look-next.css"
LIVE = ':root[data-look="next"][data-palette="next"]'
LIVE_DARK = f'{LIVE}[data-theme="dark"]'
SCALES = CSS / "colour-scales.css"
ROLES = CSS / "colour-roles.css"

THEME_SELECTORS = {
    "navy": (),
    "blue": (':root[data-theme="blue"]',),
    "paper": (':root[data-theme="paper"]',),
    "dark": (':root[data-theme="dark"]',),
    "dark-blue": (':root[data-theme="dark"]', ':root[data-theme="dark"][data-theme-variant="blue"]'),
    "dark-paper": (':root[data-theme="dark"]', ':root[data-theme="dark"][data-theme-variant="paper"]'),
}

LIVE_THEMES = {
    "live-paper": ((TOKENS, ":root"), (TOKENS, ':root[data-theme="paper"]'), (LOOK_NEXT, LIVE)),
    "live-dark-paper": (
        (TOKENS, ":root"),
        (TOKENS, ':root[data-theme="dark"]'),
        (TOKENS, ':root[data-theme="dark"][data-theme-variant="paper"]'),
        (LOOK_NEXT, LIVE),
        (LOOK_NEXT, LIVE_DARK),
    ),
}
LIVE_THEMES["colours-paper"] = (
    *LIVE_THEMES["live-paper"],
    (SCALES, ":root"),
    (ROLES, ":root"),
)
LIVE_THEMES["colours-dark-paper"] = (
    *LIVE_THEMES["live-dark-paper"],
    (SCALES, ":root"),
    (SCALES, ':root[data-theme="dark"]'),
    (ROLES, ":root"),
)
COLOUR_THEMES = ("colours-paper",)
KNOWN_GAPS = {
    ("--ds-family-knows-ink", "--ds-family-knows-soft"),
    ("--ds-family-made-ink", "--ds-family-made-soft"),
    ("--ds-status-warn-icon", "--ds-surface"),
}
ROLE_TEXT_PAIRS = (
    ("--ds-action-ink", "--ds-action"),
    ("--ds-accent-text", "--ds-surface"),
    ("--ds-accent-text", "--ds-accent-soft"),
    ("--ds-ai-text", "--ds-ai-soft"),
    ("--ds-status-success-ink", "--ds-status-success-bg"),
    ("--ds-status-warn-ink", "--ds-status-warn-bg"),
    ("--ds-status-danger-ink", "--ds-status-danger-bg"),
    ("--ds-status-info-ink", "--ds-status-info-bg"),
    ("--ds-family-knows-ink", "--ds-family-knows-soft"),
    ("--ds-family-cando-ink", "--ds-family-cando-soft"),
    ("--ds-family-made-ink", "--ds-family-made-soft"),
    ("--ds-kind-skill", "--ds-kind-skill-soft"),
    ("--ds-kind-page", "--ds-surface"),
)
ROLE_MARK_PAIRS = (
    ("--ds-accent", "--ds-surface"),
    ("--ds-status-warn-icon", "--ds-surface"),
    ("--ds-family-knows", "--ds-surface"),
    ("--ds-family-cando", "--ds-surface"),
    ("--ds-family-made", "--ds-surface"),
    ("--ds-family-knows", "--ds-family-knows-soft"),
    ("--ds-family-cando", "--ds-family-cando-soft"),
    ("--ds-family-made", "--ds-family-made-soft"),
)
AA_NON_TEXT = 3.0

GROUNDS = ("--ds-bg", "--ds-surface", "--ds-surface-dim", "--ds-surface-sunken")
TEXT_TOKENS = ("--ds-text-muted", "--ds-text-secondary", "--ds-text-primary")
PAIRS = (
    ("--ds-text-inverse", "--ds-assistant-ink"),
    ("--ds-accent-danger-ink", "--ds-accent-danger-bg"),
    ("--ds-accent-success-ink", "--ds-accent-success-bg"),
)
AA_NORMAL_TEXT = 4.5


def _declarations(selector: str, source: Path = TOKENS) -> dict[str, str]:
    css = source.read_text(encoding="utf-8")
    merged: dict[str, str] = {}
    for match in re.finditer(rf"^{re.escape(selector)}\s*\{{", css, re.MULTILINE):
        body = css[match.end() : css.index("\n}", match.end())]
        merged.update({name: value.strip() for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body)})
    return merged


def _theme_tokens(theme: str) -> dict[str, str]:
    if theme in LIVE_THEMES:
        tokens: dict[str, str] = {}
        for source, selector in LIVE_THEMES[theme]:
            tokens.update(_declarations(selector, source))
        return tokens
    tokens = _declarations(":root")
    for selector in THEME_SELECTORS[theme]:
        tokens.update(_declarations(selector))
    return tokens


def _resolve(tokens: dict[str, str], name: str) -> str:
    value = tokens.get(name, "")
    reference = re.fullmatch(r"var\((--[\w-]+)\)", value)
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


def _assert_aa(theme: str, text: str, ground: str, floor: float = AA_NORMAL_TEXT) -> None:
    tokens = _theme_tokens(theme)
    foreground = _flatten(tokens, _resolve(tokens, text))
    background = _flatten(tokens, _resolve(tokens, ground))
    for name, value in ((text, foreground), (ground, background)):
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value), f"{theme}: {name} does not resolve to a hex value"
    ratio = _contrast(foreground, background)
    assert ratio >= floor, (
        f"{theme}: {text} {foreground} on {ground} {background} measures {ratio:.2f}:1, below the {floor}:1 floor"
    )


@pytest.mark.parametrize("theme", [*THEME_SELECTORS, *LIVE_THEMES])
@pytest.mark.parametrize("ground", GROUNDS)
@pytest.mark.parametrize("text", TEXT_TOKENS)
def test_text_tokens_meet_aa_on_every_ground(theme: str, ground: str, text: str) -> None:
    _assert_aa(theme, text, ground)


@pytest.mark.parametrize("theme", [*THEME_SELECTORS, *LIVE_THEMES])
@pytest.mark.parametrize(("text", "ground"), PAIRS)
def test_paired_tokens_meet_aa(theme: str, text: str, ground: str) -> None:
    _assert_aa(theme, text, ground)


@pytest.mark.parametrize("theme", COLOUR_THEMES)
@pytest.mark.parametrize(("text", "ground"), ROLE_TEXT_PAIRS)
def test_colour_roles_text_meets_aa(theme: str, text: str, ground: str) -> None:
    _assert_role_pair(theme, text, ground, AA_NORMAL_TEXT)


@pytest.mark.parametrize("theme", COLOUR_THEMES)
@pytest.mark.parametrize(("mark", "ground"), ROLE_MARK_PAIRS)
def test_colour_roles_marks_meet_non_text_contrast(theme: str, mark: str, ground: str) -> None:
    _assert_role_pair(theme, mark, ground, AA_NON_TEXT)


def _assert_role_pair(theme: str, fore: str, ground: str, floor: float) -> None:
    if (fore, ground) not in KNOWN_GAPS:
        _assert_aa(theme, fore, ground, floor)
        return
    with pytest.raises(AssertionError):
        _assert_aa(theme, fore, ground, floor)
