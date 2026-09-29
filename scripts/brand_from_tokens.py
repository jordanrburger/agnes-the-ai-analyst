#!/usr/bin/env python3
"""Generate the bundled brands from the paper, navy and blue theme tokens.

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
- Do the same for the two ``:root[data-theme="dark"]`` blocks (a small
  resource-kind-colour block and the shared dark palette) to build
  ``theme.colorsDark`` — partially: a registry colour whose dark source does
  not resolve to a clean hex (or is not redeclared at all, so the cascade
  would inherit the light value anyway) is simply left out, which
  ``colorSetPartial`` in brand.schema.json allows by design.
- Pull ``theme.typography``, ``theme.shadows`` (light-mode) straight out of
  the paper block's own declarations, and ``theme.typography.fontMono`` from
  the theme-independent base block (declared once, no per-theme override).
  ``theme.radii`` comes from style-custom.css's ``--radius-*`` — a different
  file because the radius scale predates ``design-tokens.css`` and still
  lives with the Jinja chrome's own stylesheet.
- Build ``agnes-navy.json`` and ``agnes-blue.json`` the same way from the
  cascade that paints each legacy theme (``LEGACY_THEMES``): navy is the bare
  ``:root`` blocks, blue adds its ``[data-theme="blue"]`` override, and each
  dark palette is the dark blocks over the bare ones (plus the blue variant).
  A ``var()`` is followed, legacy ``--primary`` family included, and an
  ``rgba()`` tint is flattened onto the theme's own canvas.
- Write the three files under ``app/brand_assets/`` deterministically, or
  verify them with ``--check`` (exit 1 when any is stale).

Design constraints:
- The output must be an identity over the paper theme: app/branding.py's
  ``brand_to_ds_overrides()`` on this file reproduces the paper values
  exactly (tests/test_branding.py::test_default_brand_is_identity_over_paper_tokens).
- Non-hex values (rgba shadows, the font stack, ``var()`` aliases) are
  deliberately left out of ``colors``/``colorsDark`` — they have no registry
  counterpart there and the chrome keeps reading them from the stylesheet. A
  token the REGISTRY maps is the exception for `colors` (light): if its
  winning declaration is not a plain hex, generation fails loudly rather than
  falling back to an earlier hex the browser ignores, which would let
  ``--check`` pass against a colour nothing renders. `colorsDark` is partial
  by contract, so the same situation there is a silent omission, not a
  failure — see ``build_colors_dark``.
- Never edit the generated file by hand; change the stylesheet(s) or this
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
STYLE_CUSTOM_CSS_PATH = REPO_ROOT / "app" / "web" / "static" / "style-custom.css"
DEFAULT_BRAND_PATH = REPO_ROOT / "app" / "brand_assets" / "agnes-paper.json"
NAVY_BRAND_PATH = REPO_ROOT / "app" / "brand_assets" / "agnes-navy.json"
BLUE_BRAND_PATH = REPO_ROOT / "app" / "brand_assets" / "agnes-blue.json"

_PAPER_BLOCK_RE = re.compile(r':root\[data-theme="paper"\]\s*\{(.*?)\}', re.DOTALL)
_DARK_BLOCK_RE = re.compile(r':root\[data-theme="dark"\]\s*\{(.*?)\}', re.DOTALL)
#: One custom-property declaration. The leading anchor is load-bearing: without
#: it ``--old--ds-primary`` matches as ``--ds-primary``, and the brand then
#: claims a colour the stylesheet never assigns to that name.
_DECL_RE = re.compile(r"(?:^|[;{])\s*(--ds-[a-z0-9-]+)\s*:\s*([^;]+?)\s*(?=;|$)", re.MULTILINE)
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_VAR_REF_RE = re.compile(r"^var\((--ds-[a-z0-9-]+)\)$")
_FONT_MONO_RE = re.compile(r"--ds-font-mono:\s*([^;]+);")
#: Any ``:root`` block, bare or attribute-qualified (``:root[data-theme="dark"]
#: [data-theme-variant="blue"]``). Group 1 is the selector, group 2 the body.
_ROOT_BLOCK_RE = re.compile(r"(:root(?:\[[^\]]+\])*)\s*\{(.*?)\}", re.DOTALL)
#: A custom property of any family — the blue theme repoints ``--ds-primary``
#: at style-custom.css's legacy ``--primary``, so that family must resolve too.
_ANY_DECL_RE = re.compile(r"(?:^|[;{])\s*(--[a-z0-9-]+)\s*:\s*([^;]+?)\s*(?=;|$)", re.MULTILINE)
_VAR_ANY_RE = re.compile(r"^var\(\s*(--[a-z0-9-]+)\s*(?:,[^)]*)?\)$")
_RGBA_RE = re.compile(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)$")
_RADIUS_RE = {key: re.compile(rf"--radius-{key}:\s*([^;]+);") for key in ("sm", "md", "lg")}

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


def dark_declarations(css_text: str) -> dict[str, str]:
    """``{--ds-token: winning value}`` across every ``:root[data-theme="dark"]``
    block (a small resource-kind-colour block, then the shared dark palette),
    in file order, last wins — the paper block does NOT apply here, since
    ``data-theme`` cannot be both ``"paper"`` and ``"dark"`` at once.
    """
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    merged: dict[str, str] = {}
    for match in _DARK_BLOCK_RE.finditer(stripped):
        merged.update(_DECL_RE.findall(match.group(1)))
    return merged


def _resolve_self_aliases(declarations: dict[str, str]) -> dict[str, str]:
    """Resolve one level of ``var(--ds-x)`` — a declaration that merely
    repoints to another ``--ds-*`` custom property resolves to THAT
    property's own winning value, the way the cascade actually does it.
    ``--ds-info-ink`` in the dark block is exactly this: ``var(--ds-accent-
    info-ink)``, not a literal hex.
    """
    resolved: dict[str, str] = {}
    for name, value in declarations.items():
        match = _VAR_REF_RE.match(value.strip())
        resolved[name] = declarations[match.group(1)] if match and match.group(1) in declarations else value
    return resolved


def dark_hex_tokens(css_text: str) -> dict[str, str]:
    """``{--ds-token: #rrggbb}`` for every dark-block token that resolves,
    directly or through one ``var()`` alias, to a plain hex colour."""
    resolved_decls = _resolve_self_aliases(dark_declarations(css_text))
    resolved = ((name, _normalized_hex(value)) for name, value in resolved_decls.items())
    return {name: hex_value for name, hex_value in resolved if hex_value is not None}


def build_colors_dark(css_text: str) -> dict[str, str]:
    """Registry colours whose dark-mode source cleanly resolves to hex,
    projected as "R G B" triplets. A registry colour whose dark source is
    not redeclared, or resolves to something other than a plain hex (e.g.
    ``accent``'s dark source is an rgba tint), is left out entirely rather
    than guessed at — ``colorSetPartial`` in brand.schema.json allows the
    omission by design, and the SPA falls back to the light value through
    the CSS cascade for anything colorsDark does not carry. A literal-hex
    registry source (``destructiveForeground``) is scheme-independent by
    definition, so it is skipped here too: it is already in `colors` and an
    identical override in `colorsDark` would just be redundant.
    """
    tokens = dark_hex_tokens(css_text)
    colors: dict[str, str] = {}
    for registry_name, source in PAPER_TO_REGISTRY.items():
        if source.startswith("#"):
            continue
        if source in tokens:
            colors[registry_name] = hex_to_rgb_triplet(tokens[source])
    return colors


# A fill in `colorsDark` whose label colour has no dark source of its own. The
# light label (white) inherits through the cascade and sits on a pale dark-mode
# fill at ~2:1, so the label is picked here: whichever of the light label and
# the dark background reads better on the dark fill.
_DARK_FILL_LABELS = (("primary", "primaryForeground"), ("destructive", "destructiveForeground"))


def _relative_luminance(triplet: str) -> float:
    def channel(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(int(p)) for p in triplet.split())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_relative_luminance(a), _relative_luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def add_dark_fill_labels(colors: dict[str, str], colors_dark: dict[str, str]) -> dict[str, str]:
    """``colors_dark`` plus a label colour for every dark fill that lacks one."""
    out = dict(colors_dark)
    background = colors_dark.get("background")
    for fill, label in _DARK_FILL_LABELS:
        if fill not in out or label in out or background is None or label not in colors:
            continue
        out[label] = max((colors[label], background), key=lambda c: _contrast(c, out[fill]))
    return out


def _as_css_value(raw: str) -> str:
    """Normalize a font-stack literal to brand.schema.json's ``cssValue``
    pattern, which allows a single quote but not a double one (the pattern
    is what stops a brand value from closing a ``<style>`` declaration early
    — see brand.schema.json's ``cssValue``). CSS treats both quote styles
    identically in a string, so this is a lossless rewrite."""
    return raw.replace('"', "'")


def build_typography(css_text: str) -> dict[str, str]:
    """``theme.typography`` — the paper font stack plus the theme-independent
    monospace stack (declared once in design-tokens.css, no per-theme
    override, so it is read from the whole file rather than the paper
    block)."""
    font_family = paper_declarations(css_text).get("--ds-font")
    if font_family is None:
        raise SystemExit(f"the paper block in {TOKENS_CSS_PATH} declares no --ds-font token")
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    mono_match = _FONT_MONO_RE.search(stripped)
    if mono_match is None:
        raise SystemExit(f"{TOKENS_CSS_PATH} declares no --ds-font-mono token")
    return {
        "fontFamily": _as_css_value(font_family),
        "fontMono": _as_css_value(mono_match.group(1).strip()),
    }


def build_shadows(css_text: str) -> dict[str, str]:
    """``theme.shadows`` (light) straight from the paper block's own
    ``--ds-shadow-{sm,md,lg}`` declarations — shadows have no registry hex
    counterpart, so they are carried verbatim rather than projected."""
    declarations = paper_declarations(css_text)
    shadows: dict[str, str] = {}
    for key in ("sm", "md", "lg"):
        token = f"--ds-shadow-{key}"
        value = declarations.get(token)
        if value is None:
            raise SystemExit(f"the paper block in {TOKENS_CSS_PATH} declares no {token} token")
        shadows[key] = value
    return shadows


def build_radii(style_custom_css_text: str) -> dict[str, str]:
    """``theme.radii`` from style-custom.css's ``--radius-{sm,md,lg})`` — a
    different file and a different variable family than design-tokens.css,
    because the radius scale predates it and still lives with the Jinja
    chrome's own stylesheet; theme-independent, so this is a single global
    read, not a per-theme block."""
    radii: dict[str, str] = {}
    for key, pattern in _RADIUS_RE.items():
        match = pattern.search(style_custom_css_text)
        if match is None:
            raise SystemExit(f"{STYLE_CUSTOM_CSS_PATH} declares no --radius-{key} token")
        radii[key] = match.group(1).strip()
    return radii


def build_default_brand(css_text: str, style_custom_css_text: str | None = None) -> dict:
    if style_custom_css_text is None:
        style_custom_css_text = STYLE_CUSTOM_CSS_PATH.read_text(encoding="utf-8")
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
                f"{source} backs the brand colour {registry_name!r} but the paper block declares no such token"
            )
        colors[registry_name] = hex_to_rgb_triplet(hex_value)
    return {
        "$schema": "brand.schema.json",
        "id": "agnes-paper",
        "name": "Agnes (paper)",
        "theme": {
            "colors": colors,
            "colorsDark": add_dark_fill_labels(colors, build_colors_dark(css_text)),
            "typography": build_typography(css_text),
            "radii": build_radii(style_custom_css_text),
            "shadows": build_shadows(css_text),
        },
        "shell": "sidebar",
        "extensions": {"agnes": {"tokens": tokens}},
    }


# The two legacy themes, as the cascade that paints each of them. Unlike paper,
# neither is one self-contained block: navy IS the bare `:root` blocks, and blue
# is navy plus a small override. Dark mode on both drops the light override
# (`data-theme` becomes "dark") and adds the dark blocks, plus the blue variant
# `_theme_resolve.html` stamps on a blue instance.
LEGACY_THEMES: dict[str, dict[str, tuple[str, ...]]] = {
    "navy": {
        "light": (":root",),
        "dark": (":root", ':root[data-theme="dark"]'),
    },
    "blue": {
        "light": (":root", ':root[data-theme="blue"]'),
        "dark": (":root", ':root[data-theme="dark"]', ':root[data-theme="dark"][data-theme-variant="blue"]'),
    },
}


def cascade_declarations(css_text: str, selectors: tuple[str, ...]) -> dict[str, str]:
    """``{--token: winning value}`` for the blocks ``selectors`` names, resolved
    as the browser does: a more specific selector wins, then the later block."""
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    blocks = [
        (m.group(1).count("["), m.start(), m.group(2))
        for m in _ROOT_BLOCK_RE.finditer(stripped)
        if m.group(1) in selectors
    ]
    merged: dict[str, str] = {}
    for _, _, body in sorted(blocks):
        merged.update(_ANY_DECL_RE.findall(body))
    return merged


def legacy_root_declarations(style_custom_css_text: str) -> dict[str, str]:
    """style-custom.css's bare ``:root`` custom properties (``--primary`` …)."""
    return cascade_declarations(style_custom_css_text, (":root",))


def _resolve(value: str, declarations: dict[str, str], legacy: dict[str, str]) -> str:
    """Follow ``var()`` references to a value, the way the cascade does."""
    for _ in range(8):
        match = _VAR_ANY_RE.match(value.strip())
        if match is None:
            return value.strip()
        name = match.group(1)
        if name in declarations:
            value = declarations[name]
        elif name in legacy:
            value = legacy[name]
        else:
            return value.strip()
    return value.strip()


def _resolved_hex(value: str, background: str | None) -> str | None:
    """A plain hex colour, or an ``rgba()`` tint flattened onto ``background``
    — which is what the tint paints as on the canvas it sits on."""
    plain = _normalized_hex(value)
    if plain is not None:
        return plain
    match = _RGBA_RE.match(value)
    if match is None or background is None:
        return None
    r, g, b = (int(match.group(i)) for i in (1, 2, 3))
    alpha = float(match.group(4)) if match.group(4) is not None else 1.0
    base = [int(background[i : i + 2], 16) for i in (1, 3, 5)]
    mixed = (round(c * alpha + bc * (1 - alpha)) for c, bc in zip((r, g, b), base))
    return "#" + "".join(f"{c:02x}" for c in mixed)


def legacy_registry_colors(
    declarations: dict[str, str], legacy: dict[str, str], *, strict: bool, theme: str
) -> dict[str, str]:
    """Registry colours for one resolved cascade. ``strict`` fails loudly on a
    colour that does not resolve (light mode); otherwise it is left out."""
    background = _normalized_hex(_resolve(declarations.get("--ds-bg", ""), declarations, legacy))
    colors: dict[str, str] = {}
    for registry_name, source in PAPER_TO_REGISTRY.items():
        if source.startswith("#"):
            colors[registry_name] = hex_to_rgb_triplet(source)
            continue
        raw = declarations.get(source)
        hex_value = None if raw is None else _resolved_hex(_resolve(raw, declarations, legacy), background)
        if hex_value is None:
            if strict:
                raise SystemExit(
                    f"{source} backs the brand colour {registry_name!r} but does not resolve to a "
                    f"hex colour in the {theme} theme (got {raw!r})"
                )
            continue
        colors[registry_name] = hex_to_rgb_triplet(hex_value)
    return colors


def legacy_dark_fill_labels(colors_dark: dict[str, str]) -> dict[str, str]:
    """``colors_dark`` with every constant fill label re-picked for its dark fill.

    A label whose ``PAPER_TO_REGISTRY`` source is a constant (``#ffffff``) is
    the same colour in both modes, while its fill is lightened for dark
    surfaces — white on the dark destructive fill reads at ~2:1. Such a label
    becomes whichever of the constant and the dark background reads better on
    the dark fill, the same choice ``add_dark_fill_labels`` makes for paper. A
    label the stylesheet redeclares for dark mode (``--ds-primary-ink``) is
    kept as written."""
    out = dict(colors_dark)
    background = out["background"]
    for fill, label in _DARK_FILL_LABELS:
        if PAPER_TO_REGISTRY[label].startswith("#"):
            out[label] = max((out[label], background), key=lambda c: _contrast(c, out[fill]))
    return out


def build_legacy_brand(theme: str, css_text: str, style_custom_css_text: str | None = None) -> dict:
    """The bundled brand for the ``navy`` or ``blue`` theme — what the SPA paints
    on an instance that sets ``instance.theme`` to one of them and names no
    brand file. Its dark palette is complete, not partial like paper's: in dark
    mode neither light override applies, so falling back to the light colours
    would be wrong where they differ from the bare ``:root``."""
    if style_custom_css_text is None:
        style_custom_css_text = STYLE_CUSTOM_CSS_PATH.read_text(encoding="utf-8")
    cascades = LEGACY_THEMES[theme]
    legacy = legacy_root_declarations(style_custom_css_text)
    light = cascade_declarations(css_text, cascades["light"])
    dark = cascade_declarations(css_text, cascades["dark"])
    colors = legacy_registry_colors(light, legacy, strict=True, theme=theme)
    colors_dark = legacy_dark_fill_labels(
        legacy_registry_colors(dark, legacy, strict=False, theme=f"{theme} dark")
    )
    font_family = light.get("--ds-font")
    if font_family is None:
        raise SystemExit(f"the {theme} theme in {TOKENS_CSS_PATH} declares no --ds-font token")
    shadows: dict[str, str] = {}
    for key in ("sm", "md", "lg"):
        value = light.get(f"--ds-shadow-{key}")
        if value is None:
            raise SystemExit(f"the {theme} theme in {TOKENS_CSS_PATH} declares no --ds-shadow-{key} token")
        shadows[key] = _resolve(value, light, legacy)
    tokens = {
        name: hex_value
        for name, value in light.items()
        if name.startswith("--ds-") and (hex_value := _normalized_hex(_resolve(value, light, legacy))) is not None
    }
    return {
        "$schema": "brand.schema.json",
        "id": f"agnes-{theme}",
        "name": f"Agnes ({theme})",
        "theme": {
            "colors": colors,
            "colorsDark": colors_dark,
            "typography": {
                "fontFamily": _as_css_value(_resolve(font_family, light, legacy)),
                "fontMono": build_typography(css_text)["fontMono"],
            },
            "radii": build_radii(style_custom_css_text),
            "shadows": shadows,
        },
        "shell": "sidebar",
        "extensions": {"agnes": {"tokens": dict(sorted(tokens.items()))}},
    }


def bundled_brands(css_text: str) -> dict[Path, dict]:
    """Every bundled brand file, keyed by where it is written."""
    return {
        DEFAULT_BRAND_PATH: build_default_brand(css_text),
        NAVY_BRAND_PATH: build_legacy_brand("navy", css_text),
        BLUE_BRAND_PATH: build_legacy_brand("blue", css_text),
    }


def render(brand: dict) -> str:
    return json.dumps(brand, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a committed brand is stale")
    args = parser.parse_args(argv)
    brands = bundled_brands(TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    if args.check:
        stale = [
            path
            for path, brand in brands.items()
            if (path.read_text(encoding="utf-8") if path.exists() else "") != render(brand)
        ]
        for path in stale:
            print(
                f"{path.relative_to(REPO_ROOT)} is stale; run: python scripts/brand_from_tokens.py",
                file=sys.stderr,
            )
        return 1 if stale else 0
    for path, brand in brands.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(brand), encoding="utf-8")
        print(f"wrote {path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
