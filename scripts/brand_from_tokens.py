#!/usr/bin/env python3
"""Generate the bundled default brand from the paper theme tokens.

Project: Agnes — self-hosted AI harness.
Module: scripts/brand_from_tokens.py
Deps:   stdlib only (json, re, argparse)
Tested: tests/test_brand_from_tokens.py, tests/test_branding.py (identity check)

Key responsibilities:
- Parse the ``:root[data-theme="paper"]`` block of design-tokens.css, resolve
  each ``--ds-*`` token to its LAST declaration the way CSS does, and keep
  every one whose winning value is a plain 6- or 3-digit hex colour.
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
  keeps reading them from the stylesheet. A token the REGISTRY maps is the
  exception: if its winning declaration is not a plain hex, generation fails
  loudly rather than falling back to an earlier hex the browser ignores,
  which would let ``--check`` pass against a colour nothing renders.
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
#: One custom-property declaration. The leading anchor is load-bearing: without
#: it ``--old--ds-primary`` matches as ``--ds-primary``, and the brand then
#: claims a colour the stylesheet never assigns to that name.
_DECL_RE = re.compile(r"(?:^|[;{])\s*(--ds-[a-z0-9-]+)\s*:\s*([^;]+?)\s*(?=;|$)", re.MULTILINE)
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


def _normalized_hex(value: str) -> str | None:
    """``#ABC`` → ``#aabbcc``; anything that is not a plain hex colour → None."""
    if not _HEX_RE.match(value):
        return None
    digits = value[1:].lower()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


def paper_declarations(css_text: str) -> dict[str, str]:
    """``{--ds-token: winning value}`` for every ``--ds-*`` in the paper block.

    Last declaration wins, as CSS resolves it. Scanning for hex alone kept the
    obsolete colour when a later declaration overrode it with ``rgba()`` or a
    ``var()`` alias, so the generator emitted — and ``--check`` compared
    against — a value no browser ever paints.
    """
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    match = _PAPER_BLOCK_RE.search(stripped)
    if match is None:
        raise SystemExit(f'no :root[data-theme="paper"] block in {TOKENS_CSS_PATH}')
    return {name: value for name, value in _DECL_RE.findall(match.group(1))}


def paper_hex_tokens(css_text: str) -> dict[str, str]:
    """``{--ds-token: #rrggbb}`` for every paper token that RESOLVES to hex."""
    resolved = ((name, _normalized_hex(value)) for name, value in paper_declarations(css_text).items())
    return {name: hex_value for name, hex_value in resolved if hex_value is not None}


def build_default_brand(css_text: str) -> dict:
    declarations = paper_declarations(css_text)
    tokens = paper_hex_tokens(css_text)
    colors: dict[str, str] = {}
    for registry_name, source in PAPER_TO_REGISTRY.items():
        if source.startswith("#"):
            hex_value = source
        elif source in tokens:
            hex_value = tokens[source]
        elif source in declarations:
            raise SystemExit(
                f"{source} backs the brand colour {registry_name!r} but resolves to "
                f"{declarations[source]!r}, which is not a plain hex colour — give it a hex "
                f"value in the paper block or remap {registry_name!r} in PAPER_TO_REGISTRY"
            )
        else:
            raise SystemExit(
                f"{source} backs the brand colour {registry_name!r} but the paper block "
                f"declares no such token"
            )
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
