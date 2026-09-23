"""Operator brand file: resolve, validate, cache, and derive CSS from it.

Project: Agnes — self-hosted AI harness.
Module: app/branding.py
Deps:   jsonschema; app.instance_config (which imports THIS module lazily —
  keep the reverse import at module level here and never the other way round)
Tested: tests/test_branding.py, tests/test_branding_wiring.py

Key responsibilities:
- Resolve WHICH brand file applies: ``AGNES_BRAND_FILE`` env > ``instance.brand_file``
  (relative to ``CONFIG_DIR``, like instance.yaml) > the bundled default
  ``config/brands/agnes-paper.json``.
- Validate it against ``config/schemas/brand.schema.json`` (Draft 2020-12) and
  cache the parsed brand keyed by (path, mtime).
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
  operator brand (so it emits nothing either).
- Values from the file reach a ``<style>`` block. The schema's ``cssValue``
  pattern is what keeps ``;`` ``{`` ``}`` ``<`` ``>`` out of them; do not relax
  it without moving the rendering to a stricter escaper.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from jsonschema import Draft202012Validator

from app import instance_config as _cfg

logger = logging.getLogger(__name__)

_REPO_ROOT: Final = Path(__file__).resolve().parents[1]
BRAND_SCHEMA_PATH: Final = _REPO_ROOT / "config" / "schemas" / "brand.schema.json"
DEFAULT_BRAND_PATH: Final = _REPO_ROOT / "config" / "brands" / "agnes-paper.json"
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
    findings = validate_brand_dict(raw)
    if findings:
        raise BrandError(f"brand file {path} fails schema: " + "; ".join(findings[:5]))
    return Brand.from_dict(raw, path)


def configured_brand_path() -> Path | None:
    """The operator's brand file, or ``None`` when none is configured."""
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


_BRAND_CACHE: dict[tuple[str, int], Brand] = {}
_warned_keys: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key in _warned_keys:
        return
    _warned_keys.add(key)
    logger.warning(message)


def reset_brand_cache() -> None:
    """Test hook: forget loaded brands and one-time warnings."""
    _BRAND_CACHE.clear()
    _warned_keys.clear()


def _load_cached(path: Path) -> Brand:
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError as exc:
        raise BrandError(f"brand file not found: {path}") from exc
    key = (str(path), mtime_ns)
    brand = _BRAND_CACHE.get(key)
    if brand is None:
        brand = load_brand(path)
        _BRAND_CACHE.clear()
        _BRAND_CACHE[key] = brand
    return brand


def get_brand() -> Brand:
    """The effective brand: the operator's file when configured and valid, else
    the bundled default. A broken operator file is logged once and falls back —
    a typo in a brand must never take the instance down."""
    configured = configured_brand_path()
    if configured is None:
        return _load_cached(DEFAULT_BRAND_PATH)
    try:
        brand = _load_cached(configured)
    except BrandError as exc:
        _warn_once(f"brand:{configured}", f"{exc}; using the bundled default brand")
        return _load_cached(DEFAULT_BRAND_PATH)
    for finding in check_brand_contrast(brand):
        _warn_once(f"brand-contrast:{configured}:{finding}", f"brand {brand.id}: {finding}")
    return brand


def is_operator_brand_active() -> bool:
    """True when the effective brand came from an operator file (not the fallback)."""
    return get_brand().path != DEFAULT_BRAND_PATH


def check_brand_contrast(brand: Brand) -> list[str]:  # completed in Task 4
    return []
