"""Operator brand file: resolve, validate, cache, and derive CSS from it.

Project: Agnes — self-hosted AI harness.
Module: app/branding.py
Deps:   jsonschema; app.instance_config (which imports THIS module lazily —
  keep the reverse import at module level here and never the other way round)
Tested: tests/test_branding.py

Key responsibilities:
- Resolve WHICH brand file applies: ``AGNES_BRAND_FILE`` env > ``instance.brand_file``
  (relative to ``CONFIG_DIR``, like instance.yaml) > the bundled default
  ``app/brand_assets/agnes-paper.json``.
- Validate it against ``app/brand_assets/brand.schema.json`` (Draft 2020-12) and
  cache the parsed brand keyed by (path, mtime, ctime).
- Derive: the ``--ds-*``/legacy overrides for the Jinja chrome (ONLY when an
  operator brand is active), the scoped "R G B" tokens for the SPA mount, the
  nav style implied by ``shell``, and WCAG AA contrast findings.

Design constraints:
- The bundled default must be a no-op. ``_theme.html`` renders overrides under a
  selector that matches every ``data-theme`` value, so emitting paper values
  there would repaint the blue/navy/dark palettes. ``brand_css_overrides()``
  returns ``{}`` unless :func:`is_operator_brand_active`.
- Customer brand files live OUTSIDE this repository (mounted, pointed at by the
  two knobs above). Nothing here fetches a brand from the network.
- A broken brand file must never take the instance down: ``get_brand()`` logs
  once and serves the bundled default, and that fallback does NOT count as an
  operator brand (so it emits nothing either). The same holds one level down:
  if the bundled default itself cannot be read, a built-in brand with no
  colours stands in — the chrome renders its stock look instead of a 500.
- The bundled files live in the ``app`` package, NOT under ``config/``: every
  compose file bind-mounts the host's ``./config`` over ``/app/config``, which
  on a deployed VM is an empty directory, so anything the image baked there is
  invisible in production (``tests/test_bundled_assets_outside_config_mount.py``).
- Values from the file reach a ``<style>`` block. The schema's ``cssValue``
  pattern is what keeps ``;`` ``{`` ``}`` ``<`` ``>`` out of them; do not relax
  it without moving the rendering to a stricter escaper.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from markupsafe import Markup

from app import instance_config as _cfg

logger = logging.getLogger(__name__)

_ASSETS_DIR: Final = Path(__file__).resolve().parent / "brand_assets"
BRAND_SCHEMA_PATH: Final = _ASSETS_DIR / "brand.schema.json"
DEFAULT_BRAND_PATH: Final = _ASSETS_DIR / "agnes-paper.json"
NAVY_BRAND_PATH: Final = _ASSETS_DIR / "agnes-navy.json"
BLUE_BRAND_PATH: Final = _ASSETS_DIR / "agnes-blue.json"
BRAND_FILE_ENV: Final = "AGNES_BRAND_FILE"


class BrandError(ValueError):
    """The brand file is missing, unreadable, or fails the schema."""


@dataclass(frozen=True)
class Brand:
    id: str
    name: str
    colors: dict[str, str]  # only the "R G B" string entries of theme.colors
    shell: str  # "sidebar" | "topnav"
    logo: dict[str, str]
    tokens: dict[str, str]  # extensions.agnes.tokens, verbatim
    raw: dict[str, Any]
    path: Path

    @classmethod
    def from_dict(cls, raw: dict[str, Any], path: Path) -> Brand:
        colors = {k: v for k, v in raw["theme"]["colors"].items() if isinstance(v, str)}
        agnes_ext = raw.get("extensions", {}).get("agnes", {})
        return cls(
            id=raw["id"],
            name=raw["name"],
            colors=colors,
            shell=raw.get("shell", "sidebar"),
            logo=dict(raw.get("logo", {})),
            tokens=dict(agnes_ext.get("tokens", {})),
            raw=raw,
            path=path,
        )


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(BRAND_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_brand_dict(raw: Any) -> list[str]:
    """Schema findings as ``"<json path>: <message>"`` lines; empty when valid."""
    errors = sorted(_validator().iter_errors(raw), key=lambda e: [str(p) for p in e.absolute_path])
    return [f"{'/'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}" for err in errors]


def load_brand(path: Path) -> Brand:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BrandError(f"brand file not found: {path}") from exc
    except (OSError, ValueError) as exc:
        raise BrandError(f"brand file unreadable: {path}: {exc}") from exc
    try:
        findings = validate_brand_dict(raw)
    # SchemaError: the file is JSON but not a valid schema; it is not a ValueError.
    except (OSError, ValueError, SchemaError) as exc:
        raise BrandError(f"brand schema unreadable: {BRAND_SCHEMA_PATH}: {exc}") from exc
    if findings:
        raise BrandError(f"brand file {path} fails schema: " + "; ".join(findings[:5]))
    return Brand.from_dict(raw, path)


def configured_brand_path() -> Path | None:
    """The operator's brand file, or ``None`` when none is configured.

    ``AGNES_BRAND_FILE`` wins over ``instance.brand_file``. The relative-path
    rule is the same for both: a path that is not absolute — whichever knob it
    came from — resolves against ``CONFIG_DIR``, exactly as ``instance.yaml``
    does. An env var is usually read verbatim, so say it rather than leave an
    operator to discover that ``AGNES_BRAND_FILE=brands/acme.json`` is not
    relative to the working directory.
    """
    raw = os.environ.get(BRAND_FILE_ENV) or _cfg.get_value("instance", "brand_file", default=None)
    if not raw:
        return None
    path = Path(str(raw))
    if not path.is_absolute():
        # Same base config/loader.py resolves instance.yaml against.
        path = Path(os.environ.get("CONFIG_DIR", "./config")) / path
    return path


def is_brand_configured() -> bool:
    return configured_brand_path() is not None


#: Brands keyed on ``(path, mtime_ns, ctime_ns)`` — and, under the same key, the
#: ``BrandError`` a file that failed to load produced. Caching the failure
#: matters as much as caching the success: an operator brand that fails the
#: schema is read and revalidated on the fallback path otherwise, once per
#: request, for as long as the file stays broken.
#:
#: ``ctime_ns`` is in the key because a repair need not touch the content.
#: ``chmod`` on an unreadable brand moves ctime and leaves mtime alone, so on
#: mtime alone the cached "unreadable" verdict outlived the permissions that
#: caused it and branding stayed off until the file was edited or the process
#: restarted. It only ever invalidates more, never less.
_BRAND_CACHE: dict[tuple[str, int, int], Brand | BrandError] = {}
#: Guards every mutation of the cache above. The cache is read from
#: FastAPI's threadpool on every themed render, and replacing a mounted
#: brand file makes two of those threads evict the same stale key at once:
#: unlocked, the second deletion raised ``KeyError`` and a walk concurrent
#: with an insert raised ``RuntimeError``, failing the requests in flight
#: at exactly the moment an operator is watching. The read itself stays
#: OUTSIDE the lock — parsing and validating a brand under it would
#: serialise every render behind one file read.
_CACHE_LOCK: Final = threading.Lock()
_warned_keys: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key in _warned_keys:
        return
    _warned_keys.add(key)
    logger.warning(message)


def reset_brand_cache() -> None:
    """Test hook: forget loaded brands and one-time warnings."""
    with _CACHE_LOCK:
        _BRAND_CACHE.clear()
    _warned_keys.clear()


def _load_cached(path: Path) -> Brand:
    """The brand at ``path``, read and validated at most once per file state.

    Storing an entry evicts only the *other states of the same path*, never the
    whole cache: an operator brand and the bundled default are both live at
    once on the fallback path, and clearing wholesale made each eviction cost
    the other a re-read. That eviction plus the insert it belongs to are one
    atomic step under :data:`_CACHE_LOCK`; the file read is deliberately not.
    """
    try:
        stat = path.stat()
    except OSError as exc:
        raise BrandError(f"brand file not found: {path}") from exc
    key = (str(path), stat.st_mtime_ns, stat.st_ctime_ns)
    with _CACHE_LOCK:
        cached = _BRAND_CACHE.get(key)
    if cached is None:
        try:
            loaded: Brand | BrandError = load_brand(path)
        except BrandError as exc:
            loaded = exc
        with _CACHE_LOCK:
            # Another thread may have read the same new file state while this
            # one parsed. Its entry is this one's answer, and deferring to it
            # keeps each file state to a single eviction pass.
            cached = _BRAND_CACHE.get(key)
            if cached is None:
                for stale in [k for k in _BRAND_CACHE if k[0] == key[0]]:
                    del _BRAND_CACHE[stale]
                _BRAND_CACHE[key] = loaded
                cached = loaded
    if isinstance(cached, BrandError):
        # A fresh error: re-raising the stored instance would accrete one
        # traceback frame per call for the life of the process.
        raise BrandError(str(cached))
    return cached


def _default_brand() -> Brand:
    """The bundled default, or — when even that cannot be loaded — a built-in
    brand with no colours, which every consumer renders as the stock look.

    The bundled file is part of the image, so failing to read it is a packaging
    bug, and it once shipped: every HTML page answered 500. Logged at ERROR so it
    is found, but the pages keep rendering.
    """
    try:
        return _load_cached(DEFAULT_BRAND_PATH)
    except BrandError as exc:
        if f"brand-default:{exc}" not in _warned_keys:
            _warned_keys.add(f"brand-default:{exc}")
            logger.error("%s; rendering the stock look without a brand file", exc)
        return Brand(
            id="agnes-paper",
            name="Agnes",
            colors={},
            shell="sidebar",
            logo={},
            tokens={},
            raw={},
            path=DEFAULT_BRAND_PATH,
        )


def get_brand() -> Brand:
    """The effective brand: the operator's file when configured and valid, else
    the bundled default. A broken operator file is logged once and falls back —
    a typo in a brand must never take the instance down."""
    configured = configured_brand_path()
    if configured is None:
        return _default_brand()
    try:
        brand = _load_cached(configured)
    except BrandError as exc:
        _warn_once(f"brand:{configured}", f"{exc}; using the bundled default brand")
        return _default_brand()
    for finding in check_brand_contrast(brand):
        _warn_once(f"brand-contrast:{configured}:{finding}", f"brand {brand.id}: {finding}")
    return brand


def is_operator_brand(brand: Brand) -> bool:
    """True when ``brand`` came from an operator file rather than the fallback.

    Takes the brand rather than resolving one, so a caller that needs both the
    gate and the values asks :func:`get_brand` exactly once. Two resolutions
    can disagree — the file may be rewritten, or become invalid, between them —
    and the pair that disagrees emits the fallback's own colours as if an
    operator had chosen them.
    """
    return brand.path != DEFAULT_BRAND_PATH


def is_operator_brand_active() -> bool:
    """True when the effective brand came from an operator file (not the fallback)."""
    return is_operator_brand(get_brand())


# --------------------------------------------------------------------------
# Colour conversion
# --------------------------------------------------------------------------

_HEX_RE: Final = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def hex_to_rgb_triplet(value: str) -> str:
    """``#0284c7`` → ``"2 132 199"``; ``#abc`` expands to ``#aabbcc``."""
    if not _HEX_RE.match(value):
        raise ValueError(f"not a plain hex colour: {value!r}")
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    r, g, b = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return f"{r} {g} {b}"


def rgb_triplet_to_hex(triplet: str) -> str:
    """``"2 132 199"`` → ``#0284c7`` (lower-case)."""
    r, g, b = (int(p) for p in triplet.split())
    return f"#{r:02x}{g:02x}{b:02x}"


# --------------------------------------------------------------------------
# Jinja chrome: --ds-* / legacy overrides
# --------------------------------------------------------------------------

# Registry colour → the operator `theme:` key it corresponds to. Expanded through
# instance_config.THEME_CSS_VAR_MAP so a brand recolors exactly the legacy `--*`
# + `--ds-*` pairs an operator `theme:` block would — one mapping, not two.
BRAND_TO_THEME_KEY: Final[dict[str, str]] = {
    "primary": "primary",
    "accentForeground": "primary_dark",
    "accent": "primary_light",
    "background": "background",
    "card": "surface",
    "border": "border",
    "foreground": "text_primary",
    "mutedForeground": "text_secondary",
    "success": "success",
    "warning": "warning",
    "destructive": "error",
}
# Registry colours with a `--ds-*` home but no operator `theme:` key.
BRAND_TO_DS_EXTRA: Final[dict[str, tuple[str, ...]]] = {
    "muted": ("--ds-surface-dim",),
    "secondary": ("--ds-surface-sunken",),
    "info": ("--ds-info-ink",),
    # The label ON the primary fill. Every `.btn-primary` rule used to hardcode
    # white, which is right for each theme shipped in this repo and wrong for a
    # brand with a light primary: the background followed the brand and the
    # label stayed white, so the one prominent CTA came out unreadable while the
    # brand file had already stated the ink to use.
    "primaryForeground": ("--ds-primary-ink",),
}
# Registry typography → the chrome's font variables. Both families are set
# because only the paper theme derives `--font-primary` from `--ds-font`; the
# blue/navy/dark palettes (style-custom.css) declare it literally. There is no
# display-font variable in the chrome, so `fontDisplay` reaches the SPA only.
BRAND_TYPOGRAPHY_TO_CHROME: Final[dict[str, tuple[str, ...]]] = {
    "fontFamily": ("--ds-font", "--font-primary"),
    "fontMono": ("--ds-font-mono", "--font-mono"),
}
# Registry radii → style-custom.css's radius scale, one step each; `lg` also
# sets the legacy `--radius` (what `theme.radius` sets), which most chrome rules
# read. `--ds-radius-btn` (paper: 9px) is deliberately off-scale and stays out:
# a brand that wants its buttons rounder says so in `extensions.agnes.tokens`.
BRAND_RADII_TO_CHROME: Final[dict[str, tuple[str, ...]]] = {
    "sm": ("--radius-sm",),
    "md": ("--radius-md",),
    "lg": ("--radius-lg", "--radius"),
    "xl": ("--radius-xl",),
    "2xl": ("--radius-2xl",),
    "full": ("--radius-full",),
}
# brand.schema.json's `cssValue`: nothing that can end the declaration, the rule
# or the `<style>` element. Re-checked at render time, next to the Markup below.
_BRAND_CSS_VALUE_RE: Final = re.compile(r"^[A-Za-z0-9#(),.%'/ _-]{1,200}$")


def brand_to_ds_overrides(brand: Brand) -> dict[str, str]:
    """Every CSS variable ``brand`` sets in the Jinja chrome, as ``{var: value}``.

    Pure: does not consult which brand is active. Registry colours go through
    THEME_CSS_VAR_MAP first, typography and radii through their own maps
    above, then ``extensions.agnes.tokens`` overlays verbatim so a per-token
    value always wins over a derived one.
    """
    out: dict[str, str] = {}
    for color, theme_key in BRAND_TO_THEME_KEY.items():
        triplet = brand.colors.get(color)
        if triplet is None:
            continue
        for css_var in _cfg.THEME_CSS_VAR_MAP.get(theme_key, ()):
            out[css_var] = rgb_triplet_to_hex(triplet)
    for color, css_vars in BRAND_TO_DS_EXTRA.items():
        triplet = brand.colors.get(color)
        if triplet is None:
            continue
        for css_var in css_vars:
            out[css_var] = rgb_triplet_to_hex(triplet)
    theme = brand.raw.get("theme", {})
    for group, mapping in (("typography", BRAND_TYPOGRAPHY_TO_CHROME), ("radii", BRAND_RADII_TO_CHROME)):
        for name, value in (theme.get(group) or {}).items():
            if not (isinstance(value, str) and value.strip()):
                continue
            for css_var in mapping.get(name, ()):
                out[css_var] = value
    out.update(brand.tokens)
    return out


def brand_css_overrides() -> dict[str, str]:
    """Overrides for ``_theme.html`` — ``{}`` unless an operator brand is active.

    The bundled default is an identity over the paper theme, but ``_theme.html``'s
    selector matches every ``data-theme`` value, so emitting it would repaint the
    blue/navy/dark palettes with paper colours. Hence the gate.
    """
    brand = get_brand()
    if not is_operator_brand(brand):
        return {}
    # Marked safe so autoescape leaves a quoted font family (`'Inter', …`) as
    # written: `_theme.html` renders into a `<style>` element, where `&#39;` is
    # not decoded and would break the whole declaration. Safe because every
    # value is either a derived hex or matches the schema's `cssValue`, which
    # admits no `<`, `;`, `{`, `}` or `"` — re-checked here rather than trusted.
    out: dict[str, str] = {}
    for css_var, value in brand_to_ds_overrides(brand).items():
        if _BRAND_CSS_VALUE_RE.match(value):
            out[css_var] = Markup(value)
        else:
            logger.warning("brand %s: %s ignored, not a plain CSS value", brand.id, css_var)
    return out


# --------------------------------------------------------------------------
# SPA mount: the brand's whole theme, scoped
# --------------------------------------------------------------------------

# Where the design system's own tokens land: web/src/build-plugins/scope-design-
# tokens.ts moves them off `:root` onto these two elements at build time. Mirrored
# here — and pinned from both sides by tests — because the operator's tokens have
# to outrank them, which needs knowing what they are.
SPA_DESIGN_TOKEN_SELECTOR: Final = "#agnes-spa, .tailwindcss-preflight, body > [role=toolbar]"

# The same two elements, each compound doubled: `#agnes-spa#agnes-spa` matches
# exactly what `#agnes-spa` matches, at twice the specificity. The bundle's
# stylesheet loads from the body and this rule from the head, so a tie would hand
# the tokens to the design system on document order alone.
#
# Plus every `.tailwindcss-preflight` under either of them: each @keboola/design
# component puts that class on its own root, so the design system's stock tokens
# are re-declared there, and a declaration on an element beats any value it would
# inherit from the mount. The descendant branches outrank that bare class.
SPA_TOKEN_SELECTOR: Final = (
    "#agnes-spa#agnes-spa, #agnes-spa#agnes-spa .tailwindcss-preflight, "
    "[data-agnes-spa-portal][data-agnes-spa-portal], "
    "[data-agnes-spa-portal][data-agnes-spa-portal] .tailwindcss-preflight"
)


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


#: The registry's own vocabulary for non-colour groups doesn't kebab-case onto
#: the same variable name @keboola/design writes (``typography.fontFamily``
#: becomes ``--font-sans``, not ``--font-family``; ``radii.sm`` becomes
#: ``--radius-sm``, not ``--sm``) — this is the same mapping the design
#: system's own (unexported) ``tokensToCssVars`` uses, mirrored here because
#: nothing importable does it for us. ``tests/test_branding.py`` and
#: ``web/src/theme/spa-brand-css-vars.contract.test.tsx`` read the same JSON
#: fixture and prove this mirror agrees with the real component, so a future
#: @keboola/design upgrade that renames a token is caught here rather than
#: drifting silently.
_TYPOGRAPHY_VAR_NAMES: Final[dict[str, str]] = {
    "fontFamily": "--font-sans",
    "fontDisplay": "--font-display",
    "fontMono": "--font-mono",
}


def brand_spa_tokens(brand: Brand) -> dict[str, str]:
    """``{"--background": "243 246 250", ...}`` — the custom properties the React
    design system's theme layer reads as ``rgb(var(--background))``, one per
    registry colour, camelCase → kebab-case."""
    return {f"--{_kebab(name)}": triplet for name, triplet in brand.colors.items()}


def brand_spa_theme(brand: Brand) -> dict[str, Any]:
    """``brand``'s ``theme`` object verbatim, filtered to the groups the SPA
    consumes (colours, dark colours, typography, radii, shadows) — a
    pass-through of the registry-shaped JSON, not a new derivation. ``chart``/
    ``sidebar`` sub-palettes and ``spacing``/``motion``/``gradient`` are
    accepted by the schema but not yet mapped to a CSS variable below; a brand
    setting them sees no effect, same as it silently would for
    :attr:`Brand.colors` today."""
    theme = brand.raw.get("theme", {})
    return {key: theme[key] for key in ("colors", "colorsDark", "typography", "radii", "shadows") if key in theme}


def spa_theme_css_vars(theme: Mapping[str, Any], scheme: str = "light") -> dict[str, str]:
    """The CSS custom properties for one colour scheme of ``theme`` (as returned
    by :func:`brand_spa_theme`) — colours, typography, radii, shadows.

    Mirrors @keboola/design's internal ``tokensToCssVars`` (in
    ``ThemeProvider``), var-for-var. That function is not part of the
    package's public export (only ``ThemeProvider``/``ThemeScope`` are), so it
    cannot be called directly from Python or from a Python test; the contract
    test mounts the real component instead and diffs its computed styles
    against this function's output for a shared fixture.
    """
    colors: Mapping[str, Any] = (theme.get("colorsDark") if scheme == "dark" else theme.get("colors")) or {}
    typography: Mapping[str, Any] = theme.get("typography") or {}
    radii: Mapping[str, Any] = theme.get("radii") or {}
    shadows: Mapping[str, Any] = theme.get("shadows") or {}

    out: dict[str, str] = {}
    for name, value in colors.items():
        if isinstance(value, str) and value.strip():
            out[f"--{_kebab(name)}"] = value
    for name, value in typography.items():
        var = _TYPOGRAPHY_VAR_NAMES.get(name)
        if var is not None and isinstance(value, str) and value.strip():
            out[var] = value
    for name, value in radii.items():
        if isinstance(value, str) and value.strip():
            out[f"--radius-{_kebab(name)}"] = value
    for name, value in shadows.items():
        if isinstance(value, str) and value.strip():
            out[f"--shadow-{_kebab(name)}"] = value
    return out


#: ``instance.theme`` → (bundled brand for light mode, bundled brand whose
#: ``colorsDark`` paints dark mode), mirroring what `_theme_resolve.html` puts on
#: ``<html>``: ``auto`` in light mode is the bare ``:root`` look (navy), and a
#: ``dark`` instance a user flips to light gets ``blue`` while its dark mode is
#: the plain dark palette, no variant.
_BUNDLED_THEME_BRANDS: Final[dict[str, tuple[Path, Path]]] = {
    "paper": (DEFAULT_BRAND_PATH, DEFAULT_BRAND_PATH),
    "blue": (BLUE_BRAND_PATH, BLUE_BRAND_PATH),
    "navy": (NAVY_BRAND_PATH, NAVY_BRAND_PATH),
    "auto": (NAVY_BRAND_PATH, NAVY_BRAND_PATH),
    "dark": (BLUE_BRAND_PATH, NAVY_BRAND_PATH),
}


def _bundled_brand(path: Path) -> Brand:
    """A bundled brand file, or the bundled default when it cannot be read."""
    if path == DEFAULT_BRAND_PATH:
        return _default_brand()
    try:
        return _load_cached(path)
    except BrandError as exc:
        _warn_once(f"brand-bundled:{path}", f"{exc}; using the bundled default brand")
        return _default_brand()


def bundled_spa_theme(instance_theme: str) -> dict[str, Any]:
    """The SPA theme an instance with no operator brand paints for its
    ``instance.theme`` — the bundled brand generated from that theme's own
    stylesheet blocks, so the SPA matches the Jinja chrome around it."""
    light_path, dark_path = _BUNDLED_THEME_BRANDS.get(instance_theme, _BUNDLED_THEME_BRANDS["paper"])
    theme = brand_spa_theme(_bundled_brand(light_path))
    if dark_path != light_path:
        dark = brand_spa_theme(_bundled_brand(dark_path)).get("colorsDark")
        theme = {**theme, **({"colorsDark": dark} if dark else {})}
    return theme


def brand_spa_tokens_css(brand: Brand, selector: str = SPA_TOKEN_SELECTOR) -> str:
    """CSS scoping ``brand``'s whole SPA theme — light and (if present) dark —
    to ``selector``, never ``:root``, so the Jinja chrome's own variables are
    untouched. Colour scheme follows ``<html data-theme="dark">``, matching
    how the Jinja chrome itself switches (`design-tokens.css`)."""
    return spa_theme_tokens_css(brand_spa_theme(brand), selector)


def spa_theme_tokens_css(theme: Mapping[str, Any], selector: str = SPA_TOKEN_SELECTOR) -> str:
    """:func:`brand_spa_tokens_css` for a theme object rather than a brand."""
    light = spa_theme_css_vars(theme, "light")
    dark = spa_theme_css_vars(theme, "dark")
    parts = []
    if light:
        body = " ".join(f"{name}: {value};" for name, value in light.items())
        parts.append(f"{selector} {{ {body} }}")
    if dark:
        body = " ".join(f"{name}: {value};" for name, value in dark.items())
        # A prefix binds to one branch of a selector list, not to all of them, so
        # each branch gets its own: prefixing the list whole would leave the
        # portal branch unconditional and paint it dark in every theme.
        branches = [b.strip() for b in selector.split(",") if b.strip()]
        dark_selector = ", ".join(f'[data-theme="dark"] {b}' for b in branches)
        parts.append(f"{dark_selector} {{ {body} }}")
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Chrome shell → nav style
# --------------------------------------------------------------------------

SHELL_TO_NAV_STYLE: Final[dict[str, str]] = {"sidebar": "rail", "topnav": "topbar"}


def brand_nav_style() -> str | None:
    """``"rail"``/``"topbar"`` implied by the operator brand's ``shell``; ``None``
    when no operator brand is active (the caller then uses the switch default)."""
    brand = get_brand()
    if not is_operator_brand(brand):
        return None
    return SHELL_TO_NAV_STYLE.get(brand.shell)


# --------------------------------------------------------------------------
# WCAG contrast (warnings only)
# --------------------------------------------------------------------------

AA_CONTRAST_MIN: Final = 4.5  # mirrors AA_CONTRAST_MIN in @keboola/brand-registry
_CONTRAST_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("foreground", "background"),
    ("primaryForeground", "primary"),
    ("destructiveForeground", "destructive"),
)


def _relative_luminance(triplet: str) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (int(p) for p in triplet.split())
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(a: str, b: str) -> float:
    """WCAG 2.x contrast ratio between two ``"R G B"`` colours (1.0 … 21.0)."""
    la, lb = _relative_luminance(a), _relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def check_brand_contrast(brand: Brand) -> list[str]:
    """Human-readable AA findings for the text/background pairs a brand defines.
    Pure; ``get_brand()`` logs them once for an operator brand."""
    findings: list[str] = []
    for fg, bg in _CONTRAST_PAIRS:
        if fg in brand.colors and bg in brand.colors:
            ratio = contrast_ratio(brand.colors[fg], brand.colors[bg])
            if ratio < AA_CONTRAST_MIN:
                findings.append(f"{fg} on {bg} is {ratio:.2f}:1, below WCAG AA {AA_CONTRAST_MIN}:1")
    return findings
