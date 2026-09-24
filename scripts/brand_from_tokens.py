#!/usr/bin/env python3
"""Generate the bundled default brand from the paper theme tokens.

Project: Agnes — self-hosted AI harness.
Module: scripts/brand_from_tokens.py
Deps:   stdlib only (json, re, argparse)
Tested: tests/test_brand_from_tokens.py, tests/test_branding.py (identity check)

Key responsibilities:
- Parse the ``:root[data-theme="paper"]`` block of design-tokens.css and keep
  every ``--ds-*`` token whose value is a plain 6- or 3-digit hex colour.
- Project those tokens onto the brand-registry colour vocabulary
  (``PAPER_TO_REGISTRY``) as "R G B" triplets and carry every hex token
  verbatim under ``extensions.agnes.tokens``.
- Write ``config/brands/agnes-paper.json`` deterministically, or verify it
  with ``--check`` (exit 1 when stale).

Design constraints:
- The output must be an identity over the paper theme: app/branding.py's
  ``brand_to_ds_overrides()`` on this file reproduces the paper values
  exactly (tests/test_branding.py::test_default_brand_is_identity_over_paper_tokens).
- Non-hex values (rgba shadows, the font stack, ``var()`` aliases) are
  deliberately left out — they have no registry counterpart and the chrome
  keeps reading them from the stylesheet.
- Never edit the generated file by hand; change the stylesheet or this
  mapping and regenerate.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKENS_CSS_PATH = REPO_ROOT / "app" / "web" / "static" / "css" / "design-tokens.css"
DEFAULT_BRAND_PATH = REPO_ROOT / "config" / "brands" / "agnes-paper.json"

_PAPER_BLOCK_RE = re.compile(r':root\[data-theme="paper"\]\s*\{(.*?)\}', re.DOTALL)
_HEX_TOKEN_RE = re.compile(r"(--ds-[a-z0-9-]+)\s*:\s*(#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3}))\s*;")
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Registry colour → the paper token it is derived from. A literal hex value
# (starts with "#") is a constant the paper theme has no token for.
PAPER_TO_REGISTRY: dict[str, str] = {
    "primary": "--ds-primary",
    "primaryForeground": "--ds-primary-ink",
    "background": "--ds-bg",
    "foreground": "--ds-text-primary",
    "card": "--ds-surface",
    "cardForeground": "--ds-text-primary",
    "popover": "--ds-surface",
    "popoverForeground": "--ds-text-primary",
    "muted": "--ds-surface-dim",
    "mutedForeground": "--ds-text-secondary",
    "secondary": "--ds-surface-sunken",
    "secondaryForeground": "--ds-text-primary",
    "accent": "--ds-primary-light",
    "accentForeground": "--ds-primary-dark",
    "border": "--ds-border",
    "input": "--ds-border",
    "ring": "--ds-primary",
    "destructive": "--ds-accent-danger-ink",
    "destructiveForeground": "#ffffff",
    "success": "--ds-accent-success-ink",
    "warning": "--ds-accent-warn-ink",
    "info": "--ds-info-ink",
}


def hex_to_rgb_triplet(value: str) -> str:
    """``#0284c7`` → ``"2 132 199"``; ``#abc`` expands to ``#aabbcc``."""
    if not _HEX_RE.match(value):
        raise ValueError(f"not a plain hex colour: {value!r}")
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    r, g, b = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return f"{r} {g} {b}"


def paper_hex_tokens(css_text: str) -> dict[str, str]:
    """``{--ds-token: #rrggbb}`` for every plain-hex token in the paper block."""
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    match = _PAPER_BLOCK_RE.search(stripped)
    if match is None:
        raise SystemExit(f'no :root[data-theme="paper"] block in {TOKENS_CSS_PATH}')
    tokens: dict[str, str] = {}
    for name, value in _HEX_TOKEN_RE.findall(match.group(1)):
        digits = value[1:].lower()
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        tokens[name] = f"#{digits}"
    return tokens


def build_default_brand(css_text: str) -> dict:
    tokens = paper_hex_tokens(css_text)
    colors: dict[str, str] = {}
    for registry_name, source in PAPER_TO_REGISTRY.items():
        hex_value = source if source.startswith("#") else tokens[source]
        colors[registry_name] = hex_to_rgb_triplet(hex_value)
    return {
        "$schema": "../schemas/brand.schema.json",
        "id": "agnes-paper",
        "name": "Agnes (paper)",
        "theme": {"colors": colors},
        "shell": "sidebar",
        "extensions": {"agnes": {"tokens": tokens}},
    }


def render(brand: dict) -> str:
    return json.dumps(brand, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed brand is stale")
    args = parser.parse_args(argv)
    rendered = render(build_default_brand(TOKENS_CSS_PATH.read_text(encoding="utf-8")))
    if args.check:
        current = DEFAULT_BRAND_PATH.read_text(encoding="utf-8") if DEFAULT_BRAND_PATH.exists() else ""
        if current != rendered:
            print(
                f"{DEFAULT_BRAND_PATH.relative_to(REPO_ROOT)} is stale; run: python scripts/brand_from_tokens.py",
                file=sys.stderr,
            )
            return 1
        return 0
    DEFAULT_BRAND_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_BRAND_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {DEFAULT_BRAND_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
