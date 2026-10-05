# Frontend Contracts (Plan A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Land the four language-agnostic contracts the React rewrite hangs off — a brand file schema with a generated default brand and a Python loader, an API response-typing ratchet over the committed OpenAPI snapshot, a UI vocabulary file pinned to the Jinja macros and the AG-UI stream, and the desktop-vs-web chat runbook — without changing a single pixel for current users.

**Architecture:** Everything in this plan is pure Python, JSON and Markdown; no Node, no SPA. `app/branding.py` resolves one brand file (`AGNES_BRAND_FILE` env > `instance.brand_file` > bundled `config/brands/agnes-paper.json`), validates it against `config/schemas/brand.schema.json` with `jsonschema`, and derives (a) `--ds-*`/legacy overrides for the Jinja chrome that are emitted **only when an operator configured a brand**, (b) scoped "R G B" tokens for the future SPA mount, and (c) the nav style implied by `shell`. The default brand is generated from the paper theme block of `design-tokens.css` by `scripts/brand_from_tokens.py`, and a round-trip test proves it is an identity over those tokens. The typing ratchet and the vocabulary contract are shrink-only snapshot tests that make an agent's drift visible in CI instead of in review.

**Tech Stack:** Python 3.13, FastAPI, `jsonschema` 4.x (`Draft202012Validator`, already a dependency), pytest, the committed `tests/snapshots/openapi.json`.

**Spec:** `docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md` (sections 5 "Thin heads, thick contracts", 9 "ThemeProvider limitation", 10 "Typed API", 14 "Branding", 15 "Desktop").

## Global Constraints

- **Current users must notice nothing.** With no `AGNES_BRAND_FILE` and no `instance.brand_file`, `get_theme_css_overrides()` returns exactly what it returns today and `get_nav_style()` resolves exactly as today.
- **The bundled default brand emits no CSS.** `_theme.html`'s selector (`:root, :root[data-theme], :root[data-theme][data-theme-variant]`) matches every `data-theme` value; emitting paper values through it would repaint the `blue`/`navy`/`dark` palettes. `brand_css_overrides()` returns `{}` unless the effective brand is an operator file.
- **Vendor-agnostic repo.** No customer names, brand hex values, hostnames, or private repo references anywhere in code, docs, tests, or commit messages. Customer brand files live outside this repo and are mounted; examples use `example.com` / `<install-dir>`.
- **Brand schema mirrors `@keboola/brand-registry` 1.9.4 `brandSchema`**: colours are `"R G B"` strings; required colours are `foreground, background, muted, mutedForeground, border, primary, primaryForeground, destructive, destructiveForeground`; `shell` is `sidebar | topnav` (default `sidebar`) and only seeds the **live** `nav_style` switch (`rail` / `topbar`, `app/switches.py`) — it never touches the retired `ui_layout`/topnav *chrome*, which stays hard-wired to `rail`; Agnes-only data lives under `extensions.agnes`.
- **WCAG AA floor is 4.5:1** (`AA_CONTRAST_MIN` in the registry). Findings are warnings, never hard failures, and are only evaluated for an operator brand.
- **Snapshot tests are exact-equality with two directional messages**: "new untyped route → add `response_model`" and "stale entry → regenerate", never a bare `assert a == b`.
- **No new DuckDB app-state, no migrations, no new routes** in this plan.
- **Hook discipline**: every `.py` file you write is ruff-fixed/formatted by `scripts/post-edit-quality.sh` on save; do not fight it. Module docstrings follow the house header (`Project:` / `Module:` / `Deps:` / `Tested:` / `Key responsibilities:` / `Design constraints:`) — see `app/web/cover_files.py` for the shape.
- **Tests run from the venv**: `source .venv/bin/activate` first; run single files with `.venv/bin/pytest <file> -q`.
- **Commit after every task**, message in the house style (`feat:`/`test:`/`docs:` prefix, imperative, one line). The agent tooling appends the repo's accepted `Co-Authored-By` trailer on its own; add nothing else that advertises authorship (CLAUDE.md → *Git commits & pull requests*). Do not push; do not open a PR — the human decides.

---

## File structure

| Path | Responsibility |
|---|---|
| `config/schemas/brand.schema.json` | Create. JSON Schema 2020-12 for a brand file. The single source of truth the Python loader, the generator and (in Plan C) the SPA build validate against. |
| `config/brands/agnes-paper.json` | Create (generated, committed). The bundled default brand: paper theme as registry colours + every plain-hex `--ds-*` token under `extensions.agnes.tokens`. |
| `scripts/brand_from_tokens.py` | Create. Parses the `:root[data-theme="paper"]` block of `design-tokens.css`, writes/checks the default brand. |
| `app/branding.py` | Create. Resolve, validate, cache the brand; derive Jinja overrides, SPA tokens, nav style, contrast findings. |
| `app/instance_config.py` | Modify `get_theme_css_overrides()` (brand first, `theme:` keys win) and `get_nav_style()` (brand `shell` fallback when nothing explicit is set). |
| `config/instance.yaml.example` | Modify: document `instance.brand_file`. |
| `docs/CONFIGURATION.md` | Modify: one knob-table row for `brand_file`. |
| `docs/branding.md` | Create. Operator guide: authoring a brand file, precedence, what recolors what, the contrast warnings. |
| `scripts/list_untyped_api_routes.py` | Create. Lists `/api/` routes whose success response schema is untyped, from the committed OpenAPI snapshot. |
| `tests/snapshots/untyped_api_routes.txt` | Create (generated, committed). The ratchet. |
| `config/schemas/ui-vocabulary.json` | Create. Closed enums: state kinds, AG-UI event types, nav styles, theme values. |
| `docs/runbooks/desktop-web-chat-gap.md` | Create. How to measure whether the desktop client's better results are a prompt/agent difference. |
| `tests/test_brand_schema.py`, `tests/test_brand_from_tokens.py`, `tests/test_branding.py`, `tests/test_branding_wiring.py`, `tests/test_api_response_typing_ratchet.py`, `tests/test_ui_vocabulary_contract.py` | Create. One test file per contract. |
| `CONTRIBUTING.md`, `docs/README.md`, `changelog.d/frontend-contracts.md` | Modify/create: sync-map rows, doc index lines, changelog fragment. |

---

### Task 1: Brand file JSON Schema

**Files:**
- Create: `config/schemas/brand.schema.json`
- Test: `tests/test_brand_schema.py`

**Interfaces:**
- Produces: the schema file every later task validates against. Definitions later tasks reference: `$defs/rgbTriplet` (pattern for `"R G B"`), `$defs/cssValue` (conservative CSS value pattern), `extensions.agnes.tokens` (object keyed `^--ds-[a-z0-9-]+$`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_brand_schema.py
"""The brand file schema is a valid Draft 2020-12 schema and accepts/rejects
the shapes app/branding.py relies on. See docs/branding.md."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parent.parent / "config" / "schemas" / "brand.schema.json"

MINIMAL_BRAND = {
    "id": "example-brand",
    "name": "Example brand",
    "theme": {
        "colors": {
            "foreground": "15 23 42",
            "background": "243 246 250",
            "muted": "245 247 251",
            "mutedForeground": "71 85 105",
            "border": "226 232 240",
            "primary": "2 132 199",
            "primaryForeground": "255 255 255",
            "destructive": "220 38 38",
            "destructiveForeground": "255 255 255",
        }
    },
}


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _errors(validator: Draft202012Validator, doc: dict) -> list[str]:
    return [e.message for e in validator.iter_errors(doc)]


def test_schema_file_is_valid_2020_12(validator):
    assert validator.schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_minimal_brand_is_valid(validator):
    assert _errors(validator, MINIMAL_BRAND) == []


def test_shell_defaults_to_sidebar_and_accepts_only_two_values(validator):
    assert validator.schema["properties"]["shell"]["default"] == "sidebar"
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["shell"] = "topnav"
    assert _errors(validator, doc) == []
    doc["shell"] = "rail"
    assert _errors(validator, doc) != []


def test_missing_required_colour_is_rejected(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    del doc["theme"]["colors"]["primaryForeground"]
    assert any("primaryForeground" in m for m in _errors(validator, doc))


@pytest.mark.parametrize("bad", ["#0284c7", "2,132,199", "2 132", "256 0 0", "2  132 199", "rgb(2 132 199)"])
def test_colour_must_be_a_space_separated_rgb_triplet(validator, bad):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["theme"]["colors"]["primary"] = bad
    assert _errors(validator, doc) != []


def test_dark_colours_are_partial_but_reject_unknown_keys(validator):
    # colorSetPartial = the same 27 keys + chart/sidebar groups as colorSet, nothing required.
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["theme"]["colorsDark"] = {"primary": "14 116 144", "chart": {"1": "2 132 199"}, "sidebar": {"background": "15 23 42"}}
    assert _errors(validator, doc) == []
    doc["theme"]["colorsDark"] = {"primray": "14 116 144"}  # typo — must not pass silently
    assert any("primray" in m for m in _errors(validator, doc))
    doc["theme"]["colorsDark"] = {"chart": "2 132 199"}  # chart is a group, not a colour
    assert _errors(validator, doc) != []


def test_unknown_top_level_key_is_rejected(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["colours"] = {}
    assert _errors(validator, doc) != []


def test_agnes_extension_tokens_must_be_ds_variables_with_safe_values(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["extensions"] = {"agnes": {"tokens": {"--ds-hero-bg": "#1f1e1c", "--ds-font": "'Inter', -apple-system, sans-serif"}}}
    assert _errors(validator, doc) == []
    doc["extensions"]["agnes"]["tokens"] = {"--primary": "#fff"}
    assert _errors(validator, doc) != [], "legacy --* names are not brand tokens"
    doc["extensions"]["agnes"]["tokens"] = {"--ds-hero-bg": "red; } body { display: none"}
    assert _errors(validator, doc) != [], "a value must not be able to close the declaration block"


def test_logo_paths_are_static_or_https(validator):
    doc = copy.deepcopy(MINIMAL_BRAND)
    doc["logo"] = {"light": "/static/img/logo-light.svg", "dark": "https://example.com/logo-dark.svg", "alt": "Example"}
    assert _errors(validator, doc) == []
    doc["logo"] = {"light": "javascript:alert(1)"}
    assert _errors(validator, doc) != []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_brand_schema.py -q`
Expected: FAIL — `FileNotFoundError` on `config/schemas/brand.schema.json`.

- [ ] **Step 3: Write the schema**

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Agnes brand file",
  "description": "A per-instance brand: colours as \"R G B\" triplets, the chrome shell, logos, and Agnes-only design tokens under extensions.agnes. Mirrors the brandSchema of @keboola/brand-registry 1.9.4 so the same file can feed the React design system; Agnes reads it through app/branding.py. Customer brand files live outside this repository and are pointed at with AGNES_BRAND_FILE or instance.brand_file (docs/branding.md).",
  "type": "object",
  "additionalProperties": false,
  "required": ["id", "name", "theme"],
  "properties": {
    "$schema": { "type": "string" },
    "id": {
      "type": "string",
      "pattern": "^[a-z0-9][a-z0-9-]{0,63}$",
      "description": "Stable slug; surfaces as data-brand on the SPA mount."
    },
    "name": { "type": "string", "minLength": 1, "maxLength": 80 },
    "theme": {
      "type": "object",
      "additionalProperties": false,
      "required": ["colors"],
      "properties": {
        "colors": { "$ref": "#/$defs/colorSet" },
        "colorsDark": {
          "$ref": "#/$defs/colorSetPartial",
          "$comment": "Dark-palette overrides. Accepted and preserved; Agnes consumes it from Phase 6 (AppShell) on."
        },
        "typography": { "type": "object", "$comment": "Registry shape; passed through to the SPA, unused by the Jinja chrome." },
        "radii": { "type": "object", "$comment": "Registry shape; passed through." },
        "shadows": { "type": "object", "$comment": "Registry shape; passed through." },
        "spacing": { "type": "object", "$comment": "Registry shape; passed through." },
        "motion": { "type": "object", "$comment": "Registry shape; passed through." },
        "gradient": { "type": "object", "$comment": "Registry shape; passed through." }
      }
    },
    "shell": {
      "enum": ["sidebar", "topnav"],
      "default": "sidebar",
      "description": "Navigation placement. Seeds Agnes's live nav_style switch (sidebar→rail, topnav→topbar) — a different axis from the retired ui_layout/topnav chrome, which stays inert. An explicit AGNES_NAV_STYLE / instance.nav_style always wins."
    },
    "logo": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "light": { "$ref": "#/$defs/assetPath" },
        "dark": { "$ref": "#/$defs/assetPath" },
        "alt": { "type": "string", "maxLength": 120 }
      }
    },
    "extensions": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "agnes": {
          "type": "object",
          "additionalProperties": false,
          "properties": {
            "tokens": {
              "type": "object",
              "description": "Verbatim --ds-* custom properties for the Jinja chrome. Overlaid after the colours derived from theme.colors, so a token here always wins.",
              "propertyNames": { "pattern": "^--ds-[a-z0-9-]+$" },
              "additionalProperties": { "$ref": "#/$defs/cssValue" }
            }
          }
        }
      }
    }
  },
  "$defs": {
    "rgbTriplet": {
      "type": "string",
      "pattern": "^(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]) (?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]) (?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])$",
      "description": "Three decimal channels separated by single spaces, e.g. \"2 132 199\" — the form rgb(var(--x)) consumes."
    },
    "cssValue": {
      "type": "string",
      "minLength": 1,
      "maxLength": 200,
      "pattern": "^[A-Za-z0-9#(),.%'/ _-]+$",
      "description": "A CSS value that cannot close the declaration block: no ; { } < > or double quotes."
    },
    "assetPath": {
      "type": "string",
      "pattern": "^(?:/static/|https://)[A-Za-z0-9._~/-]+$"
    },
    "colorSet": {
      "type": "object",
      "required": ["foreground", "background", "muted", "mutedForeground", "border", "primary", "primaryForeground", "destructive", "destructiveForeground"],
      "properties": {
        "foreground": { "$ref": "#/$defs/rgbTriplet" },
        "background": { "$ref": "#/$defs/rgbTriplet" },
        "muted": { "$ref": "#/$defs/rgbTriplet" },
        "mutedForeground": { "$ref": "#/$defs/rgbTriplet" },
        "border": { "$ref": "#/$defs/rgbTriplet" },
        "primary": { "$ref": "#/$defs/rgbTriplet" },
        "primaryForeground": { "$ref": "#/$defs/rgbTriplet" },
        "destructive": { "$ref": "#/$defs/rgbTriplet" },
        "destructiveForeground": { "$ref": "#/$defs/rgbTriplet" },
        "card": { "$ref": "#/$defs/rgbTriplet" },
        "cardForeground": { "$ref": "#/$defs/rgbTriplet" },
        "popover": { "$ref": "#/$defs/rgbTriplet" },
        "popoverForeground": { "$ref": "#/$defs/rgbTriplet" },
        "secondary": { "$ref": "#/$defs/rgbTriplet" },
        "secondaryForeground": { "$ref": "#/$defs/rgbTriplet" },
        "accent": { "$ref": "#/$defs/rgbTriplet" },
        "accentForeground": { "$ref": "#/$defs/rgbTriplet" },
        "input": { "$ref": "#/$defs/rgbTriplet" },
        "inputBackground": { "$ref": "#/$defs/rgbTriplet" },
        "ring": { "$ref": "#/$defs/rgbTriplet" },
        "ringOffset": { "$ref": "#/$defs/rgbTriplet" },
        "success": { "$ref": "#/$defs/rgbTriplet" },
        "successForeground": { "$ref": "#/$defs/rgbTriplet" },
        "warning": { "$ref": "#/$defs/rgbTriplet" },
        "warningForeground": { "$ref": "#/$defs/rgbTriplet" },
        "info": { "$ref": "#/$defs/rgbTriplet" },
        "infoForeground": { "$ref": "#/$defs/rgbTriplet" },
        "chart": { "type": "object", "additionalProperties": { "$ref": "#/$defs/rgbTriplet" } },
        "sidebar": { "type": "object", "additionalProperties": { "$ref": "#/$defs/rgbTriplet" } }
      },
      "additionalProperties": false
    },
    "colorSetPartial": {
      "type": "object",
      "properties": {
        "foreground": { "$ref": "#/$defs/rgbTriplet" },
        "background": { "$ref": "#/$defs/rgbTriplet" },
        "muted": { "$ref": "#/$defs/rgbTriplet" },
        "mutedForeground": { "$ref": "#/$defs/rgbTriplet" },
        "border": { "$ref": "#/$defs/rgbTriplet" },
        "primary": { "$ref": "#/$defs/rgbTriplet" },
        "primaryForeground": { "$ref": "#/$defs/rgbTriplet" },
        "destructive": { "$ref": "#/$defs/rgbTriplet" },
        "destructiveForeground": { "$ref": "#/$defs/rgbTriplet" },
        "card": { "$ref": "#/$defs/rgbTriplet" },
        "cardForeground": { "$ref": "#/$defs/rgbTriplet" },
        "popover": { "$ref": "#/$defs/rgbTriplet" },
        "popoverForeground": { "$ref": "#/$defs/rgbTriplet" },
        "secondary": { "$ref": "#/$defs/rgbTriplet" },
        "secondaryForeground": { "$ref": "#/$defs/rgbTriplet" },
        "accent": { "$ref": "#/$defs/rgbTriplet" },
        "accentForeground": { "$ref": "#/$defs/rgbTriplet" },
        "input": { "$ref": "#/$defs/rgbTriplet" },
        "inputBackground": { "$ref": "#/$defs/rgbTriplet" },
        "ring": { "$ref": "#/$defs/rgbTriplet" },
        "ringOffset": { "$ref": "#/$defs/rgbTriplet" },
        "success": { "$ref": "#/$defs/rgbTriplet" },
        "successForeground": { "$ref": "#/$defs/rgbTriplet" },
        "warning": { "$ref": "#/$defs/rgbTriplet" },
        "warningForeground": { "$ref": "#/$defs/rgbTriplet" },
        "info": { "$ref": "#/$defs/rgbTriplet" },
        "infoForeground": { "$ref": "#/$defs/rgbTriplet" },
        "chart": { "type": "object", "additionalProperties": { "$ref": "#/$defs/rgbTriplet" } },
        "sidebar": { "type": "object", "additionalProperties": { "$ref": "#/$defs/rgbTriplet" } }
      },
      "additionalProperties": false
    }
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_brand_schema.py -q`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add config/schemas/brand.schema.json tests/test_brand_schema.py
git commit -m "feat(branding): add brand file JSON Schema mirroring the brand registry shape"
```

---

### Task 2: Generate the default brand from the paper tokens

**Files:**
- Create: `scripts/brand_from_tokens.py`
- Create (generated): `config/brands/agnes-paper.json`
- Test: `tests/test_brand_from_tokens.py`

**Interfaces:**
- Consumes: `config/schemas/brand.schema.json` (Task 1); the `:root[data-theme="paper"]` block in `app/web/static/css/design-tokens.css` (40 plain 6-digit hex `--ds-*` tokens today).
- Produces: `build_default_brand(css_text: str) -> dict`, `paper_hex_tokens(css_text: str) -> dict[str, str]`, `hex_to_rgb_triplet(value: str) -> str` (this module owns the conversion; Task 3 imports it), `DEFAULT_BRAND_PATH`, `TOKENS_CSS_PATH`, `PAPER_TO_REGISTRY: dict[str, str]` (registry colour → `--ds-*` token). CLI: `python scripts/brand_from_tokens.py` writes the file, `--check` exits 1 when the committed file is stale.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_brand_from_tokens.py
"""The bundled default brand is a pure projection of the paper theme block in
design-tokens.css — regenerate with `python scripts/brand_from_tokens.py`."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "brand_from_tokens.py"
SCHEMA = REPO / "config" / "schemas" / "brand.schema.json"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("brand_from_tokens", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_hex_to_rgb_triplet(mod):
    assert mod.hex_to_rgb_triplet("#0284c7") == "2 132 199"
    assert mod.hex_to_rgb_triplet("#FFF") == "255 255 255"
    with pytest.raises(ValueError):
        mod.hex_to_rgb_triplet("rgba(0,0,0,0.5)")


def test_paper_block_yields_only_plain_hex_ds_tokens(mod):
    tokens = mod.paper_hex_tokens(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    assert tokens["--ds-primary"] == "#0284c7"
    assert tokens["--ds-bg"] == "#f3f6fa"
    assert all(k.startswith("--ds-") for k in tokens)
    assert all(len(v) == 7 and v.startswith("#") for v in tokens.values())


def test_every_registry_colour_source_exists_in_paper_block(mod):
    tokens = mod.paper_hex_tokens(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    missing = [ds for ds in mod.PAPER_TO_REGISTRY.values() if ds not in tokens and not ds.startswith("#")]
    assert missing == [], f"PAPER_TO_REGISTRY points at tokens the paper block no longer defines: {missing}"


def test_generated_brand_validates_against_schema(mod):
    brand = mod.build_default_brand(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    assert [e.message for e in validator.iter_errors(brand)] == []
    assert brand["id"] == "agnes-paper"
    assert brand["shell"] == "sidebar"
    assert brand["theme"]["colors"]["primary"] == "2 132 199"
    assert brand["theme"]["colors"]["primaryForeground"] == "255 255 255"
    assert brand["extensions"]["agnes"]["tokens"]["--ds-primary"] == "#0284c7"


def test_committed_default_brand_is_fresh(mod):
    committed = json.loads(mod.DEFAULT_BRAND_PATH.read_text(encoding="utf-8"))
    regenerated = mod.build_default_brand(mod.TOKENS_CSS_PATH.read_text(encoding="utf-8"))
    assert committed == regenerated, (
        "config/brands/agnes-paper.json is stale relative to the paper block in "
        "design-tokens.css. Regenerate: python scripts/brand_from_tokens.py"
    )


def test_check_flag_exits_zero_when_fresh():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, cwd=REPO)
    assert proc.returncode == 0, proc.stdout + proc.stderr
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_brand_from_tokens.py -q`
Expected: FAIL — `FileNotFoundError` for `scripts/brand_from_tokens.py`.

- [ ] **Step 3: Write the generator**

```python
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

_PAPER_BLOCK_RE = re.compile(r':root\[data-theme="paper"\]\s*\{(.*?)\}', re.S)
_HEX_TOKEN_RE = re.compile(r"(--ds-[a-z0-9-]+)\s*:\s*(#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3}))\s*;")
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Registry colour → the paper token it is derived from. A literal hex value
# (starts with "#") is a constant the paper theme has no token for.
PAPER_TO_REGISTRY: dict[str, str] = {
    "primary": "--ds-primary",
    "primaryForeground": "#ffffff",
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
    stripped = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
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
            print(f"{DEFAULT_BRAND_PATH.relative_to(REPO_ROOT)} is stale; run: python scripts/brand_from_tokens.py", file=sys.stderr)
            return 1
        return 0
    DEFAULT_BRAND_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_BRAND_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {DEFAULT_BRAND_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Generate the default brand**

Run: `.venv/bin/python scripts/brand_from_tokens.py`
Expected: `wrote config/brands/agnes-paper.json`. Open the file: `theme.colors.primary` is `"2 132 199"`, `theme.colors.background` is `"243 246 250"`, `extensions.agnes.tokens` has 40 entries starting with `"--ds-primary": "#0284c7"`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_brand_from_tokens.py -q`
Expected: 6 passed.

- [ ] **Step 6: Commit**

```bash
git add scripts/brand_from_tokens.py config/brands/agnes-paper.json tests/test_brand_from_tokens.py
git commit -m "feat(branding): generate the bundled default brand from the paper tokens"
```

---

### Task 3: `app/branding.py` — resolve, validate, cache

**Files:**
- Create: `app/branding.py`
- Test: `tests/test_branding.py`

**Interfaces:**
- Consumes: `config/schemas/brand.schema.json` (Task 1), `config/brands/agnes-paper.json` (Task 2), `app.instance_config.get_value(*keys, default=None)`.
- Produces (used by Tasks 4–5 and Plan C):
  - `class BrandError(ValueError)`
  - `@dataclass(frozen=True) class Brand: id: str; name: str; colors: dict[str, str]; shell: str; logo: dict[str, str]; tokens: dict[str, str]; raw: dict; path: Path` with `Brand.from_dict(raw: dict, path: Path) -> Brand`
  - `BRAND_FILE_ENV = "AGNES_BRAND_FILE"`, `DEFAULT_BRAND_PATH: Path`, `BRAND_SCHEMA_PATH: Path`
  - `validate_brand_dict(raw) -> list[str]`, `load_brand(path: Path) -> Brand`
  - `configured_brand_path() -> Path | None`, `is_brand_configured() -> bool`
  - `get_brand() -> Brand` (operator file when configured and valid, else the bundled default; broken file logged once), `is_operator_brand_active() -> bool`
  - `reset_brand_cache() -> None` (test hook)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_branding.py
"""app/branding.py: which brand file applies, validation, caching, fallback."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from app import branding

VALID = {
    "id": "example-brand",
    "name": "Example brand",
    "shell": "topnav",
    "theme": {
        "colors": {
            "foreground": "15 23 42",
            "background": "255 255 255",
            "muted": "245 247 251",
            "mutedForeground": "71 85 105",
            "border": "226 232 240",
            "primary": "17 24 39",
            "primaryForeground": "255 255 255",
            "destructive": "185 28 28",
            "destructiveForeground": "255 255 255",
        }
    },
    "extensions": {"agnes": {"tokens": {"--ds-hero-bg": "#111827"}}},
}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    branding.reset_brand_cache()
    yield
    branding.reset_brand_cache()


def _write(tmp_path: Path, doc: dict, name: str = "brand.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_default_brand_loads_and_is_not_an_operator_brand():
    brand = branding.get_brand()
    assert brand.id == "agnes-paper"
    assert brand.path == branding.DEFAULT_BRAND_PATH
    assert branding.is_brand_configured() is False
    assert branding.is_operator_brand_active() is False


def test_env_var_selects_the_brand_file(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    brand = branding.get_brand()
    assert (brand.id, brand.shell, brand.path) == ("example-brand", "topnav", path)
    assert brand.tokens == {"--ds-hero-bg": "#111827"}
    assert branding.is_operator_brand_active() is True


def test_instance_brand_file_is_relative_to_config_dir(tmp_path, monkeypatch):
    (tmp_path / "brands").mkdir()
    _write(tmp_path / "brands", VALID, "example.json")
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "brands/example.json" if keys == ("instance", "brand_file") else default,
    )
    assert branding.configured_brand_path() == tmp_path / "brands" / "example.json"
    assert branding.get_brand().id == "example-brand"


def test_env_var_wins_over_instance_yaml(tmp_path, monkeypatch):
    env_doc = dict(VALID, id="from-env")
    yaml_doc = dict(VALID, id="from-yaml")
    env_path = _write(tmp_path, env_doc, "env.json")
    yaml_path = _write(tmp_path, yaml_doc, "yaml.json")
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(env_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: str(yaml_path) if keys == ("instance", "brand_file") else default,
    )
    assert branding.get_brand().id == "from-env"


def test_invalid_brand_file_raises_brand_error_with_json_path(tmp_path):
    bad = json.loads(json.dumps(VALID))
    bad["theme"]["colors"]["primary"] = "#0284c7"
    path = _write(tmp_path, bad)
    with pytest.raises(branding.BrandError) as exc:
        branding.load_brand(path)
    assert "theme/colors/primary" in str(exc.value)


def test_missing_file_raises_brand_error(tmp_path):
    with pytest.raises(branding.BrandError):
        branding.load_brand(tmp_path / "nope.json")


def test_broken_operator_brand_falls_back_to_default_and_warns_once(tmp_path, monkeypatch, caplog):
    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    with caplog.at_level(logging.WARNING, logger="app.branding"):
        first = branding.get_brand()
        second = branding.get_brand()
    assert first.id == second.id == "agnes-paper"
    assert branding.is_brand_configured() is True
    assert branding.is_operator_brand_active() is False, "a broken operator brand must not count as active"
    assert sum("using the bundled default brand" in r.message for r in caplog.records) == 1


def test_cache_invalidates_on_mtime_change(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.get_brand().id == "example-brand"
    _write(tmp_path, dict(VALID, id="example-brand-v2"))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert branding.get_brand().id == "example-brand-v2"


def test_broken_operator_brand_is_validated_once_per_mtime(tmp_path, monkeypatch):
    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    calls: list[Path] = []
    real_load = branding.load_brand

    def counting_load(p: Path) -> branding.Brand:
        calls.append(p)
        return real_load(p)

    monkeypatch.setattr(branding, "load_brand", counting_load)
    assert branding.get_brand().id == "agnes-paper"
    assert branding.get_brand().id == "agnes-paper"
    assert branding.is_operator_brand_active() is False
    assert calls.count(path) == 1, "a broken brand file is re-read and re-validated per mtime, never per request"
    assert calls.count(branding.DEFAULT_BRAND_PATH) == 1, "the fallback must not evict the operator entry, or vice versa"


def test_fixed_operator_brand_is_picked_up_on_the_next_request(tmp_path, monkeypatch):
    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.get_brand().id == "agnes-paper"
    _write(tmp_path, VALID)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert branding.get_brand().id == "example-brand"
    assert branding.is_operator_brand_active() is True
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_branding.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.branding'`.

- [ ] **Step 3: Write the module (loading half)**

```python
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
import re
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


# (path, mtime_ns) -> the loaded brand, or the BrandError that loading raised.
# Failures are cached on purpose: a broken operator file must cost one read
# and one validation per mtime, not one per request. Entries expire only when
# the same path's mtime changes, so a fix is served on the next request, and
# eviction is per path so the bundled default and the operator file coexist.
_BRAND_CACHE: dict[tuple[str, int], Brand | BrandError] = {}
_warned_keys: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key in _warned_keys:
        return
    _warned_keys.add(key)
    logger.warning(message)


def reset_brand_cache() -> None:
    """Test hook: forget loaded brands, cached failures and one-time warnings."""
    _BRAND_CACHE.clear()
    _warned_keys.clear()


def _load_cached(path: Path) -> Brand:
    """Load ``path`` once per (path, mtime); re-raise a cached failure without
    touching the file again. A missing file is not cached — the ``stat`` that
    detects it is the whole cost, and it comes back the moment the file does."""
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError as exc:
        raise BrandError(f"brand file not found: {path}") from exc
    key = (str(path), mtime_ns)
    cached = _BRAND_CACHE.get(key)
    if cached is None:
        for stale in [k for k in _BRAND_CACHE if k[0] == key[0]]:
            del _BRAND_CACHE[stale]
        try:
            cached = load_brand(path)
        except BrandError as exc:
            cached = exc
        _BRAND_CACHE[key] = cached
    if isinstance(cached, BrandError):
        raise cached
    return cached


def get_brand() -> Brand:
    """The effective brand: the operator's file when configured and valid, else
    the bundled default. A broken operator file is logged once and falls back —
    a typo in a brand must never take the instance down — and the failure is
    cached like a success, so the fallback path costs a ``stat`` per request
    until the operator saves a fixed file."""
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_branding.py -q`
Expected: 10 passed.

- [ ] **Step 5: Commit**

```bash
git add app/branding.py tests/test_branding.py
git commit -m "feat(branding): resolve, validate and cache the operator brand file"
```

---

### Task 4: `app/branding.py` — derivations (Jinja overrides, SPA tokens, nav style, contrast)

**Files:**
- Modify: `app/branding.py` (replace the `check_brand_contrast` stub; append the derivation section)
- Test: `tests/test_branding.py` (append)

**Interfaces:**
- Consumes: `app.instance_config.THEME_CSS_VAR_MAP`, `Brand`, `get_brand()`, `is_operator_brand_active()` (Task 3).
- Produces:
  - `hex_to_rgb_triplet(value: str) -> str`, `rgb_triplet_to_hex(triplet: str) -> str`
  - `BRAND_TO_THEME_KEY: dict[str, str]`, `BRAND_TO_DS_EXTRA: dict[str, tuple[str, ...]]`
  - `brand_to_ds_overrides(brand: Brand) -> dict[str, str]` (pure), `brand_css_overrides() -> dict[str, str]` (gated: `{}` unless an operator brand is active)
  - `SPA_TOKEN_SELECTOR = "#agnes-spa, [data-agnes-spa-portal]"`, `brand_spa_tokens(brand) -> dict[str, str]`, `brand_spa_tokens_css(brand, selector=SPA_TOKEN_SELECTOR) -> str`
  - `SHELL_TO_NAV_STYLE = {"sidebar": "rail", "topnav": "topbar"}`, `brand_nav_style() -> str | None`
  - `AA_CONTRAST_MIN = 4.5`, `contrast_ratio(a: str, b: str) -> float`, `check_brand_contrast(brand) -> list[str]`

- [ ] **Step 1: Append the failing tests**

```python
# append to tests/test_branding.py
import re


def _paper_tokens() -> dict[str, str]:
    css = (Path(__file__).parent.parent / "app/web/static/css/design-tokens.css").read_text(encoding="utf-8")
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    block = re.search(r':root\[data-theme="paper"\]\s*\{(.*?)\}', stripped, re.S).group(1)
    return {k: v.lower() for k, v in re.findall(r"(--ds-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", block)}


def test_hex_triplet_round_trip():
    assert branding.hex_to_rgb_triplet("#0284c7") == "2 132 199"
    assert branding.rgb_triplet_to_hex("2 132 199") == "#0284c7"


def test_default_brand_is_identity_over_paper_tokens():
    """The one property that makes the default brand safe: every --ds-* variable it
    would emit already has that exact value in the paper theme."""
    overrides = branding.brand_to_ds_overrides(branding.get_brand())
    paper = _paper_tokens()
    ds_vars = {k: v.lower() for k, v in overrides.items() if k.startswith("--ds-")}
    assert ds_vars, "the default brand derives no --ds-* variables at all"
    diverging = {k: (v, paper.get(k)) for k, v in ds_vars.items() if paper.get(k) != v}
    assert diverging == {}, f"default brand would repaint the paper theme: {diverging}"


def test_brand_css_overrides_is_empty_without_an_operator_brand():
    assert branding.brand_css_overrides() == {}


def test_brand_css_overrides_uses_theme_map_and_token_overlay(tmp_path, monkeypatch):
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    overrides = branding.brand_css_overrides()
    # primary "17 24 39" → both the legacy and the design-system variable, like theme.primary would
    assert overrides["--primary"] == "#111827"
    assert overrides["--ds-primary"] == "#111827"
    assert overrides["--ds-bg"] == "#ffffff"
    assert overrides["--ds-accent-danger-ink"] == "#b91c1c"
    assert overrides["--ds-surface-dim"] == "#f5f7fb"
    # extensions.agnes.tokens is overlaid verbatim
    assert overrides["--ds-hero-bg"] == "#111827"


def test_token_overlay_wins_over_derived_colour(tmp_path, monkeypatch):
    doc = json.loads(json.dumps(VALID))
    doc["extensions"]["agnes"]["tokens"]["--ds-primary"] = "#000000"
    path = _write(tmp_path, doc)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.brand_css_overrides()["--ds-primary"] == "#000000"


def test_spa_tokens_are_kebab_case_rgb_triplets():
    tokens = branding.brand_spa_tokens(branding.get_brand())
    assert tokens["--background"] == "243 246 250"
    assert tokens["--primary"] == "2 132 199"
    assert tokens["--muted-foreground"] == "71 85 105"
    assert tokens["--primary-foreground"] == "255 255 255"
    css = branding.brand_spa_tokens_css(branding.get_brand())
    assert css.startswith("#agnes-spa, [data-agnes-spa-portal] { ")
    assert "--background: 243 246 250;" in css
    assert css.endswith(" }")


def test_brand_nav_style_only_from_an_operator_brand(tmp_path, monkeypatch):
    assert branding.brand_nav_style() is None
    path = _write(tmp_path, VALID)  # shell: topnav
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    branding.reset_brand_cache()
    assert branding.brand_nav_style() == "topbar"


def test_contrast_ratio_matches_wcag_reference_values():
    assert round(branding.contrast_ratio("0 0 0", "255 255 255"), 2) == 21.0
    assert round(branding.contrast_ratio("255 255 255", "255 255 255"), 2) == 1.0
    assert 4.0 < branding.contrast_ratio("255 255 255", "2 132 199") < 4.5


def test_default_brand_has_exactly_the_known_primary_contrast_gap():
    findings = branding.check_brand_contrast(branding.get_brand())
    assert len(findings) == 1 and findings[0].startswith("primaryForeground on primary"), findings


def test_operator_brand_low_contrast_is_warned_once(tmp_path, monkeypatch, caplog):
    doc = json.loads(json.dumps(VALID))
    doc["theme"]["colors"]["foreground"] = "200 200 200"  # light grey on white
    path = _write(tmp_path, doc)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    with caplog.at_level(logging.WARNING, logger="app.branding"):
        branding.get_brand()
        branding.get_brand()
    warnings = [r.message for r in caplog.records if "below WCAG AA" in r.message]
    assert len(warnings) == 1 and "foreground on background" in warnings[0]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_branding.py -q`
Expected: the 8 Task-3 tests pass; the new ones FAIL with `AttributeError: module 'app.branding' has no attribute 'hex_to_rgb_triplet'` (and the contrast-gap test fails because the stub returns `[]`).

- [ ] **Step 3: Replace the stub and append the derivation section**

Delete the two-line `check_brand_contrast` stub at the end of `app/branding.py` and append:

```python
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
}


def brand_to_ds_overrides(brand: Brand) -> dict[str, str]:
    """Every CSS variable ``brand`` recolors in the Jinja chrome, as ``{var: value}``.

    Pure: does not consult which brand is active. Registry colours go through
    THEME_CSS_VAR_MAP first, then ``extensions.agnes.tokens`` overlays verbatim
    so a per-token value always wins over a derived one.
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
    out.update(brand.tokens)
    return out


def brand_css_overrides() -> dict[str, str]:
    """Overrides for ``_theme.html`` — ``{}`` unless an operator brand is active.

    The bundled default is an identity over the paper theme, but ``_theme.html``'s
    selector matches every ``data-theme`` value, so emitting it would repaint the
    blue/navy/dark palettes with paper colours. Hence the gate.
    """
    if not is_operator_brand_active():
        return {}
    return brand_to_ds_overrides(get_brand())


# --------------------------------------------------------------------------
# SPA mount: scoped "R G B" tokens (Plan C consumes these)
# --------------------------------------------------------------------------

SPA_TOKEN_SELECTOR: Final = "#agnes-spa, [data-agnes-spa-portal]"


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def brand_spa_tokens(brand: Brand) -> dict[str, str]:
    """``{"--background": "243 246 250", ...}`` — the custom properties the React
    design system's theme layer reads as ``rgb(var(--background))``, one per
    registry colour, camelCase → kebab-case."""
    return {f"--{_kebab(name)}": triplet for name, triplet in brand.colors.items()}


def brand_spa_tokens_css(brand: Brand, selector: str = SPA_TOKEN_SELECTOR) -> str:
    """One CSS rule scoping the SPA tokens to ``selector`` — never ``:root``, so the
    Jinja chrome's own variables are untouched."""
    tokens = brand_spa_tokens(brand)
    if not tokens:
        return ""
    body = " ".join(f"{name}: {value};" for name, value in tokens.items())
    return f"{selector} {{ {body} }}"


# --------------------------------------------------------------------------
# Chrome shell → nav style
# --------------------------------------------------------------------------

SHELL_TO_NAV_STYLE: Final[dict[str, str]] = {"sidebar": "rail", "topnav": "topbar"}


def brand_nav_style() -> str | None:
    """``"rail"``/``"topbar"`` implied by the operator brand's ``shell``; ``None``
    when no operator brand is active (the caller then uses the switch default)."""
    if not is_operator_brand_active():
        return None
    return SHELL_TO_NAV_STYLE.get(get_brand().shell)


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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_branding.py tests/test_brand_from_tokens.py -q`
Expected: all pass. If `test_default_brand_is_identity_over_paper_tokens` fails, the diverging dict names the mapping entry to fix in `BRAND_TO_THEME_KEY`/`BRAND_TO_DS_EXTRA` or `PAPER_TO_REGISTRY` — the two tables must agree on every `--ds-*` they share.

- [ ] **Step 5: Commit**

```bash
git add app/branding.py tests/test_branding.py
git commit -m "feat(branding): derive chrome overrides, SPA tokens, nav style and contrast findings"
```

---

### Task 5: Wire the brand into `instance_config` and document the knob

**Files:**
- Modify: `app/instance_config.py:1637-1660` (`get_theme_css_overrides`) and `:846-864` (`get_nav_style`)
- Modify: `config/instance.yaml.example` (after the `# nav_style:` line at :47)
- Modify: `docs/CONFIGURATION.md` (knob table, after the "Nav-chrome variant" row at :162)
- Create: `docs/branding.md`
- Test: `tests/test_branding_wiring.py`

**Interfaces:**
- Consumes: `app.branding.brand_css_overrides()`, `app.branding.brand_nav_style()` (Task 4).
- Produces: unchanged signatures `get_theme_css_overrides() -> dict[str, str]`, `get_nav_style() -> str`; new resolution order documented in the docstrings and in `docs/CONFIGURATION.md`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_branding_wiring.py
"""The brand feeds get_theme_css_overrides()/get_nav_style() without changing
what an unbranded instance renders."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import branding, instance_config

BRAND = {
    "id": "example-brand",
    "name": "Example brand",
    "shell": "topnav",
    "theme": {
        "colors": {
            "foreground": "15 23 42",
            "background": "255 255 255",
            "muted": "245 247 251",
            "mutedForeground": "71 85 105",
            "border": "226 232 240",
            "primary": "17 24 39",
            "primaryForeground": "255 255 255",
            "destructive": "185 28 28",
            "destructiveForeground": "255 255 255",
        }
    },
}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.delenv(branding.BRAND_FILE_ENV, raising=False)
    monkeypatch.delenv("AGNES_NAV_STYLE", raising=False)
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    branding.reset_brand_cache()
    yield
    branding.reset_brand_cache()


def _configure_brand(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "brand.json"
    path.write_text(json.dumps(BRAND), encoding="utf-8")
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    return path


def test_unbranded_instance_renders_exactly_as_before():
    assert instance_config.get_theme_css_overrides() == {}
    assert instance_config.get_nav_style() == "rail"


def test_brand_recolors_chrome_when_configured(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    overrides = instance_config.get_theme_css_overrides()
    assert overrides["--ds-primary"] == "#111827"
    assert overrides["--primary"] == "#111827"


def test_operator_theme_keys_win_over_the_brand(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: {"primary": "#ff0000"} if keys == ("theme",) else default,
    )
    overrides = instance_config.get_theme_css_overrides()
    assert overrides["--ds-primary"] == "#ff0000"
    assert overrides["--primary"] == "#ff0000"
    assert overrides["--ds-bg"] == "#ffffff", "keys the theme block does not set still come from the brand"


def test_brand_shell_sets_nav_style_when_nothing_explicit(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    assert instance_config.get_nav_style() == "topbar"


def test_explicit_env_nav_style_wins_over_brand_shell(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setenv("AGNES_NAV_STYLE", "rail")
    assert instance_config.get_nav_style() == "rail"


def test_explicit_instance_nav_style_wins_over_brand_shell(tmp_path, monkeypatch):
    _configure_brand(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "rail" if keys == ("instance", "nav_style") else default,
    )
    assert instance_config.get_nav_style() == "rail"


def test_example_yaml_and_configuration_doc_mention_brand_file():
    repo = Path(__file__).parent.parent
    assert "brand_file" in (repo / "config" / "instance.yaml.example").read_text(encoding="utf-8")
    assert "`instance.brand_file`" in (repo / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    assert (repo / "docs" / "branding.md").exists()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_branding_wiring.py -q`
Expected: `test_unbranded_instance_renders_exactly_as_before` passes; `test_brand_recolors_chrome_when_configured`, `test_brand_shell_sets_nav_style_when_nothing_explicit`, and the docs test FAIL.

- [ ] **Step 3: Rewrite `get_theme_css_overrides()`**

Replace the function body at `app/instance_config.py:1637-1660` with:

```python
def get_theme_css_overrides() -> dict[str, str]:
    """CSS custom-property overrides for ``_theme.html``.

    Two layers, in this order:

    1. The operator **brand file** (``app.branding.brand_css_overrides``) —
       contributes nothing unless ``AGNES_BRAND_FILE``/``instance.brand_file``
       points at a valid file, because the selector ``_theme.html`` renders
       under matches every ``data-theme`` palette.
    2. The operator ``theme:`` block — both the legacy ``--*`` family and, per
       :data:`THEME_CSS_VAR_MAP`, the matching ``--ds-*`` token. Applied last,
       so a hand-set ``theme.primary`` still wins over a brand.

    Returns ``{css_var_name: value}`` for every key actually set (never an
    empty value). Rendered by ``_theme.html`` into one inline `<style>` block
    whose selector is deliberately at least as specific as every
    `:root[data-theme="…"]` block in ``design-tokens.css`` — see that template
    for the selector rationale.
    """
    # Local import: app.branding imports this module at module level.
    from app.branding import brand_css_overrides

    overrides: dict[str, str] = dict(brand_css_overrides())
    theme = get_theme()
    if not isinstance(theme, dict):
        return overrides
    for key, value in theme.items():
        if not value or key == "font_url":
            continue
        for css_var in THEME_CSS_VAR_MAP.get(key, ()):
            overrides[css_var] = value
    return overrides
```

- [ ] **Step 4: Rewrite `get_nav_style()`**

Replace the function at `app/instance_config.py:846-864` with:

```python
def get_nav_style() -> str:
    """Navigation placement — ``"rail"`` (default) or ``"topbar"``.

    A separate axis from the retired :func:`get_ui_layout`, which stays
    hard-wired and inert: this one is live, and nothing here reopens the
    old ``ui_layout`` knob.

    Resolution: ``AGNES_NAV_STYLE`` env > ``instance.nav_style`` in
    instance.yaml > the operator brand file's ``shell`` (``sidebar``→rail,
    ``topnav``→topbar; only when an operator brand is active, see
    :func:`app.branding.brand_nav_style`) > ``"rail"``. The first two and the
    default are delegated to the ``nav_style`` entry in
    :data:`app.switches.SWITCHES` (kind ``select``, ``on_invalid="default"``),
    so the knob rides the same registry every operator switch is derived
    from. An unrecognised value falls back to ``"rail"`` rather than
    stripping the navigation.
    """
    explicit = os.environ.get("AGNES_NAV_STYLE") or get_value("instance", "nav_style", default=None)
    if explicit is None:
        # Local import: app.branding imports this module at module level.
        from app.branding import brand_nav_style

        from_brand = brand_nav_style()
        if from_brand is not None:
            return from_brand
    from app.switches import switch_value

    return switch_value("nav_style")
```

- [ ] **Step 5: Document the knob in `config/instance.yaml.example`**

Insert directly after the existing `# nav_style:` comment block under `instance:` (line 47 and its continuation lines):

```yaml
  # brand_file: "brands/example.json"    # Optional brand file (JSON, schema:
                                     # config/schemas/brand.schema.json). Relative
                                     # paths resolve against CONFIG_DIR. Recolors the
                                     # chrome and sets the default nav_style from its
                                     # `shell`; explicit `theme:` keys and `nav_style`
                                     # above still win. Env override: AGNES_BRAND_FILE.
                                     # Unset → the bundled look, byte-for-byte as today.
                                     # See docs/branding.md.
```

- [ ] **Step 6: Add the knob row to `docs/CONFIGURATION.md`**

Insert directly after the "Nav-chrome variant (`rail`/`topbar`)" row (line 162) in the per-instance knob table:

```markdown
| Brand file — a JSON brand (`config/schemas/brand.schema.json`) that recolors the chrome and supplies the default nav style from its `shell`. Explicit `theme:` keys and `instance.nav_style` win over it; unset means the bundled look exactly as before. Relative paths resolve against `CONFIG_DIR`. See [`branding.md`](branding.md) | `AGNES_BRAND_FILE` | `instance.brand_file` | unset (bundled `config/brands/agnes-paper.json`, which emits no overrides) | `app.branding.get_brand()` |
```

- [ ] **Step 7: Write `docs/branding.md`**

```markdown
# Branding an instance

Agnes ships one look (the `paper` theme). An operator can rebrand an instance
with a **brand file**: one JSON document that names the colours, the chrome
shell and the logos. The same file format is what the React design system
consumes, so a brand authored once drives both the current server-rendered
pages and the SPA surfaces as they land.

## Where the file lives

Brand files are **not** part of this repository — a customer's palette is the
customer's. Mount the file into the instance and point at it:

| Precedence | Setting | Example |
|---|---|---|
| 1 | `AGNES_BRAND_FILE` env var | `AGNES_BRAND_FILE=/etc/agnes/brand.json` |
| 2 | `instance.brand_file` in `instance.yaml` | `brand_file: "brands/example.json"` (relative to `CONFIG_DIR`, default `./config`) |
| 3 | nothing | the bundled `config/brands/agnes-paper.json` — renders **exactly** the default look; it emits no overrides at all |

A file that fails validation is logged once at startup and the instance falls
back to the bundled default. It never takes the instance down.

## Authoring a brand file

Start from the bundled default and change values:

```bash
cp <install-dir>/config/brands/agnes-paper.json /etc/agnes/brand.json
```

```json
{
  "$schema": "https://example.com/agnes/brand.schema.json",
  "id": "example",
  "name": "Example Analytics",
  "shell": "sidebar",
  "theme": {
    "colors": {
      "foreground": "15 23 42",
      "background": "250 250 249",
      "muted": "244 244 245",
      "mutedForeground": "82 82 91",
      "border": "228 228 231",
      "primary": "124 58 237",
      "primaryForeground": "255 255 255",
      "destructive": "220 38 38",
      "destructiveForeground": "255 255 255"
    }
  },
  "logo": { "light": "/static/img/example-light.svg", "dark": "/static/img/example-dark.svg", "alt": "Example" },
  "extensions": { "agnes": { "tokens": { "--ds-hero-bg": "#2e1065" } } }
}
```

Rules, all enforced by the schema (`config/schemas/brand.schema.json`):

- Colours are `"R G B"` triplets (`"124 58 237"`), not hex — that is the form
  the design system reads (`rgb(var(--primary))`). Nine colours are required:
  `foreground, background, muted, mutedForeground, border, primary,
  primaryForeground, destructive, destructiveForeground`.
- `shell` is `sidebar` (default) or `topnav`.
- `extensions.agnes.tokens` holds verbatim `--ds-*` custom properties for
  anything the registry colours do not cover (hero, code block, status
  surfaces). Values may not contain `;`, `{`, `}`, `<`, `>` or double quotes.
- Logos are `/static/...` paths or `https://` URLs.

Validate before deploying:

```bash
<install-dir>/.venv/bin/python -c "from pathlib import Path; from app.branding import load_brand; print(load_brand(Path('/etc/agnes/brand.json')).id)"
```

## What a brand changes

| Brand field | Server-rendered chrome (today) | SPA mount (`#agnes-spa`, as pages migrate) |
|---|---|---|
| `theme.colors.primary` | `--primary`, `--ds-primary` | `--primary` |
| `accent` / `accentForeground` | `--primary-light`/`--ds-primary-light`, `--primary-dark`/`--ds-primary-dark` | `--accent`, `--accent-foreground` |
| `background`, `card`, `border` | `--ds-bg`, `--ds-surface`, `--ds-border` (+ legacy aliases) | `--background`, `--card`, `--border` |
| `foreground`, `mutedForeground` | `--ds-text-primary`, `--ds-text-secondary` | `--foreground`, `--muted-foreground` |
| `muted`, `secondary`, `info` | `--ds-surface-dim`, `--ds-surface-sunken`, `--ds-info-ink` | `--muted`, `--secondary`, `--info` |
| `success`, `warning`, `destructive` | `--ds-accent-success-ink`, `--ds-accent-warn-ink`, `--ds-accent-danger-ink` (+ legacy) | same names |
| `extensions.agnes.tokens` | applied verbatim, after the derived colours | not applied |
| `shell` | default for the live `nav_style` switch (`sidebar`→rail, `topnav`→topbar); the retired `ui_layout` chrome is untouched | same |
| `logo` | read from Phase 6 (AppShell) on | `data-brand` + logo slot |

The full colour→variable table is `BRAND_TO_THEME_KEY` / `BRAND_TO_DS_EXTRA`
in `app/branding.py`; the chrome side reuses `THEME_CSS_VAR_MAP` from
`app/instance_config.py`, so a brand recolors exactly what an operator
`theme:` block can.

Precedence on the chrome, most specific last: brand → `theme:` keys. A
hand-set `theme.primary` still wins over the brand. For the nav style:
`AGNES_NAV_STYLE` → `instance.nav_style` → brand `shell` → `rail`.

One legacy nit: the pre-redesign `--primary-light` is a 10 % alpha tint in the
stylesheet; a brand (like `theme.primary_light` today) replaces it with the
solid `accent` colour. Only the legacy chrome notices.

## Accessibility check

At startup Agnes computes the WCAG contrast ratio of `foreground` on
`background`, `primaryForeground` on `primary` and `destructiveForeground` on
`destructive`. Anything below **4.5:1** (AA for normal text) is logged once as
a warning naming the pair and the ratio. It is a warning, not a failure — you
decide — but a palette that trips it will also fail the accessibility gate
the SPA pages run in CI.

The bundled default is not checked at startup; its known gap is documented in
`tests/test_branding.py::test_default_brand_has_exactly_the_known_primary_contrast_gap`.

## Regenerating the bundled default

`config/brands/agnes-paper.json` is generated, never hand-edited. When a
plain-hex `--ds-*` token in the `paper` block of
`app/web/static/css/design-tokens.css` changes:

```bash
python scripts/brand_from_tokens.py
```

`tests/test_brand_from_tokens.py` fails until you do.
```

- [ ] **Step 8: Run the tests to verify they pass, then the guard files this touches**

Run: `.venv/bin/pytest tests/test_branding_wiring.py tests/test_branding.py tests/test_ui_layout_theme.py tests/test_design_system_contract.py tests/test_web_home_page.py -q`
Expected: all pass. `test_web_home_page.py` renders the chrome and proves nothing changed for an unbranded instance.

- [ ] **Step 9: Commit**

```bash
git add app/instance_config.py config/instance.yaml.example docs/CONFIGURATION.md docs/branding.md tests/test_branding_wiring.py
git commit -m "feat(branding): brand file feeds theme overrides and nav style; document instance.brand_file"
```

---

### Task 6: API response-typing ratchet

**Files:**
- Create: `scripts/list_untyped_api_routes.py`
- Create (generated): `tests/snapshots/untyped_api_routes.txt`
- Test: `tests/test_api_response_typing_ratchet.py`

**Interfaces:**
- Consumes: `tests/snapshots/openapi.json` (committed; `make update-openapi-snapshot` regenerates it).
- Produces: `is_untyped_schema(schema: dict | None) -> bool`, `untyped_routes(spec: dict) -> list[str]` (sorted `"METHOD /path"` lines), `SNAPSHOT_PATH`, `OPENAPI_PATH`; CLI `python scripts/list_untyped_api_routes.py [--write]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_api_response_typing_ratchet.py
"""Shrink-only list of /api/ routes whose success response has no schema.

A typed response (`response_model=` or a Pydantic return annotation) is what
lets the SPA and other clients generate types from tests/snapshots/openapi.json.
This ratchet stops new untyped routes and forces the list to be regenerated
when a route is typed, so it never silently rots.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
SCRIPT = REPO / "scripts" / "list_untyped_api_routes.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("list_untyped_api_routes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        (None, False),  # no JSON body at all (HTML, 204, redirect) is not an API typing gap
        ({}, True),
        ({"type": "object"}, True),
        ({"type": "object", "title": "Response Foo"}, True),
        ({"type": "object", "additionalProperties": True}, True),
        ({"type": "object", "properties": {"items": {"type": "array"}}}, False),
        ({"type": "object", "additionalProperties": {"$ref": "#/components/schemas/X"}}, False),
        ({"$ref": "#/components/schemas/ConfigSurfaceResponse"}, False),
        ({"type": "array", "items": {}}, True),
        ({"type": "array", "items": {"type": "object"}}, True),
        ({"type": "array", "items": {"$ref": "#/components/schemas/X"}}, False),
        ({"anyOf": [{"$ref": "#/components/schemas/X"}, {"type": "null"}]}, False),
        ({"anyOf": [{"$ref": "#/components/schemas/X"}, {}]}, True),  # one branch admits anything
        ({"oneOf": [{"type": "string"}, {"type": "object"}]}, True),
        ({"allOf": [{}, {"$ref": "#/components/schemas/X"}]}, False),  # one constraining branch is enough
        ({"type": "object", "additionalProperties": {}}, True),
        ({"type": "object", "additionalProperties": {"type": "object"}}, True),
        ({"type": "object", "properties": {}}, True),
        ({"type": "string"}, False),
    ],
)
def test_is_untyped_schema(mod, schema, expected):
    assert mod.is_untyped_schema(schema) is expected


def test_untyped_routes_extracts_success_json_schema_only(mod):
    spec = {
        "paths": {
            "/api/a": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/b": {"post": {"responses": {"201": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}}}}},
            "/api/c": {"get": {"responses": {"200": {"content": {"text/html": {"schema": {"type": "string"}}}}}}},
            "/api/d": {"delete": {"responses": {"204": {"description": "gone"}}}},
            "/home": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/e": {"parameters": [], "put": {"responses": {"200": {"content": {"application/json": {"schema": {"type": "object"}}}}}}},
            # 202 Accepted is a success response with a payload the client has to read (a job id) — in scope.
            "/api/f": {"post": {"responses": {"202": {"content": {"application/json": {"schema": {}}}}}}},
            "/api/g": {"post": {"responses": {"202": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/JobAccepted"}}}}}}},
            # A bodyless 200 plus an untyped 202: the untyped one still counts — every success response is checked.
            "/api/h": {"post": {"responses": {"200": {"description": "no body"}, "202": {"content": {"application/json": {"schema": {}}}}}}},
            # A typed 200 plus an untyped 201: same rule.
            "/api/i": {"post": {"responses": {"200": {"content": {"application/json": {"schema": {"$ref": "#/x"}}}}, "201": {"content": {"application/json": {"schema": {"type": "object"}}}}}}},
            # 206 Partial Content is a 2xx with a body too — every 2xx but 204/205 is in scope.
            "/api/j": {"get": {"responses": {"206": {"content": {"application/json": {"schema": {}}}}}}},
        }
    }
    assert mod.untyped_routes(spec) == ["GET /api/a", "GET /api/j", "POST /api/f", "POST /api/h", "POST /api/i", "PUT /api/e"]


def test_snapshot_matches_openapi_snapshot(mod):
    current = mod.untyped_routes(mod.load_openapi())
    committed = mod.SNAPSHOT_PATH.read_text(encoding="utf-8").splitlines() if mod.SNAPSHOT_PATH.exists() else None
    assert committed is not None, f"missing {mod.SNAPSHOT_PATH}; generate with: python scripts/list_untyped_api_routes.py --write"
    new = sorted(set(current) - set(committed))
    stale = sorted(set(committed) - set(current))
    assert new == [], (
        "New /api/ routes return an untyped JSON body:\n  "
        + "\n  ".join(new)
        + "\nDeclare `response_model=` (or return a Pydantic model) so clients can generate types, "
        "then run `make update-openapi-snapshot`. Only if the route truly cannot be typed yet, "
        "run `python scripts/list_untyped_api_routes.py --write` and say why in the PR."
    )
    assert stale == [], (
        "These routes are now typed but still listed (good!) — shrink the ratchet:\n  "
        + "\n  ".join(stale)
        + "\nRun: python scripts/list_untyped_api_routes.py --write"
    )
    assert current == committed, "snapshot must be sorted and de-duplicated; run --write"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_api_response_typing_ratchet.py -q`
Expected: FAIL — `FileNotFoundError` for the script.

- [ ] **Step 3: Write the script**

```python
#!/usr/bin/env python3
"""List /api/ routes whose success response carries no JSON schema.

Project: Agnes — self-hosted AI harness.
Module: scripts/list_untyped_api_routes.py
Deps:   stdlib only
Tested: tests/test_api_response_typing_ratchet.py

Key responsibilities:
- Read the committed OpenAPI snapshot (tests/snapshots/openapi.json — never the
  live app, so the result is reproducible without building it) and print one
  ``METHOD /path`` line per /api/ operation where ANY declared success
  response (every 2xx that can carry a body — all but 204/205; an
  accepted-but-asynchronous 202 or a partial 206 is a client contract too)
  has an ``application/json`` schema that says nothing:
  ``{}``, a bare ``{"type": "object"}`` with no ``properties`` and no typed
  ``additionalProperties``, or an array of such.
- ``--write`` stores the list in tests/snapshots/untyped_api_routes.txt; the
  ratchet test compares against it in both directions.

Design constraints:
- A response with no JSON content at all (HTML, redirect, 204) is NOT a
  typing gap — it is not an API payload.
- ``$ref``, ``enum`` and any scalar ``type`` count as typed. A combinator
  or a container is only as typed as its contents: every ``anyOf``/``oneOf``
  branch must be typed, at least one ``allOf`` branch must be, ``properties``
  must be non-empty, and an ``additionalProperties``/``items`` schema must
  itself be typed. The ratchet is about "says nothing", not about how good
  the type is.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / "tests" / "snapshots" / "openapi.json"
SNAPSHOT_PATH = REPO_ROOT / "tests" / "snapshots" / "untyped_api_routes.txt"

_METHODS = ("get", "post", "put", "patch", "delete")
# Every 2xx that can carry a body: 204 No Content and 205 Reset Content cannot.
_SUCCESS_WITH_BODY = frozenset(str(status) for status in range(200, 300)) - {"204", "205"}


def _branches(schema: dict, key: str) -> list[dict] | None:
    """The dict branches of a combinator key, or ``None`` when the key is absent."""
    raw = schema.get(key)
    return [b for b in raw if isinstance(b, dict)] if isinstance(raw, list) else None


def is_untyped_schema(schema: dict | None) -> bool:
    """True when ``schema`` describes a JSON body but constrains it to nothing.

    Recursive on purpose: a combinator or a container is only as typed as what
    is inside it — ``{"anyOf": [{"$ref": …}, {}]}`` still admits anything, and
    ``{"type": "object", "additionalProperties": {}}`` is a bare object.
    """
    if schema is None:
        return False
    if "$ref" in schema or "enum" in schema:
        return False
    for key in ("anyOf", "oneOf"):  # one branch that says nothing lets anything through
        branches = _branches(schema, key)
        if branches is not None:
            return any(is_untyped_schema(b) for b in branches)
    all_of = _branches(schema, "allOf")
    if all_of is not None:  # one constraining branch constrains the whole
        return all(is_untyped_schema(b) for b in all_of)
    if schema.get("properties"):  # ``properties: {}`` says nothing
        return False
    kind = schema.get("type")
    if kind is None:
        return True  # {} or only title/description
    if kind == "object":
        extra = schema.get("additionalProperties")
        return not isinstance(extra, dict) or is_untyped_schema(extra)
    if kind == "array":
        return is_untyped_schema(schema.get("items", {}))
    return False  # a scalar type is a type


def _success_json_schemas(operation: dict) -> list[dict]:
    """Every declared success response's ``application/json`` schema.

    Every 2xx that can carry a body is checked, not just the first one present: an
    operation with a typed 200 and a bare ``{}`` 202 still ships an untyped
    contract. A success response without a JSON body (a bare 200 description,
    a ``text/html`` payload) contributes nothing.
    """
    responses = operation.get("responses", {})
    out: list[dict] = []
    for status in sorted(s for s in responses if s in _SUCCESS_WITH_BODY):
        content = responses.get(status, {}).get("content", {})
        media = content.get("application/json")
        if media is not None:
            out.append(media.get("schema", {}))
    return out


def untyped_routes(spec: dict) -> list[str]:
    out: set[str] = set()
    for path, item in spec.get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in _METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            if any(is_untyped_schema(schema) for schema in _success_json_schemas(operation)):
                out.add(f"{method.upper()} {path}")
    return sorted(out)


def load_openapi() -> dict:
    return json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="store the list in the ratchet snapshot")
    args = parser.parse_args(argv)
    routes = untyped_routes(load_openapi())
    if args.write:
        SNAPSHOT_PATH.write_text("\n".join(routes) + ("\n" if routes else ""), encoding="utf-8")
        print(f"wrote {len(routes)} routes to {SNAPSHOT_PATH.relative_to(REPO_ROOT)}")
        return 0
    sys.stdout.write("\n".join(routes) + ("\n" if routes else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Generate the ratchet file and inspect it**

Run: `.venv/bin/python scripts/list_untyped_api_routes.py --write && wc -l tests/snapshots/untyped_api_routes.txt && grep -c "" tests/snapshots/untyped_api_routes.txt`
Expected: on the order of 470 lines (the census in the spec counted 417 `{}` + 52 bare-object + 4 array-of-bare-object success schemas). Spot-check: `grep "GET /api/admin/knowledge-digests$" tests/snapshots/untyped_api_routes.txt` prints one line; `grep "GET /api/admin/config-surface$" tests/snapshots/untyped_api_routes.txt` prints nothing (it is typed).

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_api_response_typing_ratchet.py -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add scripts/list_untyped_api_routes.py tests/snapshots/untyped_api_routes.txt tests/test_api_response_typing_ratchet.py
git commit -m "test(api): add shrink-only ratchet of untyped /api/ response schemas"
```

---

### Task 7: UI vocabulary contract

**Files:**
- Create: `config/schemas/ui-vocabulary.json`
- Test: `tests/test_ui_vocabulary_contract.py`

**Interfaces:**
- Consumes: `app/web/templates/macros/_state.html` (the `_icon` macro's `kind == '…'` branches plus the documented default `empty`), `app/api/agent_sse.py` (`"type": "…"` literals), `app.switches.get_switch("nav_style").options`.
- Produces: `$defs.stateKind`, `$defs.agUiEvent`, `$defs.navStyle`, `$defs.themeValue` enums — the file Plan C's TypeScript imports as `const`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_ui_vocabulary_contract.py
"""config/schemas/ui-vocabulary.json is the one list of closed UI vocabularies
(state-panel kinds, AG-UI event types, nav styles, theme values). It must equal
what the Jinja macro, the SSE emitter and the switch registry actually use, so a
React page importing it cannot drift from the server."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).parent.parent
VOCAB_PATH = REPO / "config" / "schemas" / "ui-vocabulary.json"


@pytest.fixture(scope="module")
def vocab() -> dict:
    doc = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(doc)
    return doc


def _enum(vocab: dict, name: str) -> set[str]:
    return set(vocab["$defs"][name]["enum"])


def test_state_kinds_match_the_state_macro(vocab):
    html = (REPO / "app/web/templates/macros/_state.html").read_text(encoding="utf-8")
    in_macro = set(re.findall(r"kind == '([a-z_]+)'", html)) | {"empty"}  # `empty` is the macro's default branch
    assert _enum(vocab, "stateKind") == in_macro, (
        f"stateKind enum {sorted(_enum(vocab, 'stateKind'))} != macro branches {sorted(in_macro)}; "
        "update config/schemas/ui-vocabulary.json (and the design spec) together with _state.html"
    )


def test_ag_ui_events_match_the_sse_emitter(vocab):
    src = (REPO / "app/api/agent_sse.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'"type":\s*"([A-Z_]+)"', src))
    assert emitted, "agent_sse.py no longer emits literal AG-UI event types; update this test's extraction"
    assert _enum(vocab, "agUiEvent") == emitted


def test_nav_styles_match_the_switch_registry(vocab):
    from app.switches import get_switch

    assert _enum(vocab, "navStyle") == set(get_switch("nav_style").options)


def test_theme_values_match_design_tokens_blocks(vocab):
    css = (REPO / "app/web/static/css/design-tokens.css").read_text(encoding="utf-8")
    in_css = set(re.findall(r':root\[data-theme="([a-z]+)"\]', css))
    assert _enum(vocab, "themeValue") - {"auto"} == in_css, (
        "themeValue must list every :root[data-theme=…] block in design-tokens.css plus `auto`"
    )
    assert "auto" in _enum(vocab, "themeValue")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_ui_vocabulary_contract.py -q`
Expected: FAIL — `FileNotFoundError` for the vocabulary file.

- [ ] **Step 3: Write the vocabulary file**

First confirm the theme blocks: `grep -o ':root\[data-theme="[a-z]*"\]' app/web/static/css/design-tokens.css | sort -u` — expected `blue`, `dark`, `navy`, `paper`. If the list differs, use what the grep prints.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Agnes UI vocabulary",
  "description": "Closed vocabularies shared by the server-rendered pages, the SSE agent stream and the SPA. Each enum is pinned to its runtime source by tests/test_ui_vocabulary_contract.py; change both together.",
  "$defs": {
    "stateKind": {
      "description": "The 'nothing to show' panel kinds of app/web/templates/macros/_state.html — see docs/superpowers/specs/2026-08-29-empty-blocked-forbidden-vocabulary-design.md. `blocked` is the DISCLOSED denial only; an undisclosed denial renders as nothing_found.",
      "enum": ["nothing_found", "empty", "blocked", "failed"]
    },
    "agUiEvent": {
      "description": "AG-UI event `type` values emitted by app/api/agent_sse.py on /api/v1 agent session streams.",
      "enum": ["RUN_STARTED", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END", "TOOL_CALL_START", "TOOL_CALL_END", "RUN_FINISHED", "RUN_ERROR"]
    },
    "navStyle": {
      "description": "Values of the `nav_style` switch (app/switches.py) — `<html data-ui-layout>` chrome variant.",
      "enum": ["rail", "topbar"]
    },
    "themeValue": {
      "description": "Values of `<html data-theme>`: every :root[data-theme=…] palette in design-tokens.css plus `auto` (follows the OS).",
      "enum": ["paper", "blue", "navy", "dark", "auto"]
    }
  }
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_ui_vocabulary_contract.py -q`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add config/schemas/ui-vocabulary.json tests/test_ui_vocabulary_contract.py
git commit -m "test(web): pin the shared UI vocabulary (state kinds, AG-UI events, nav styles, themes)"
```

---

### Task 8: Desktop vs. web chat runbook

**Files:**
- Create: `docs/runbooks/desktop-web-chat-gap.md`

**Interfaces:**
- Consumes (read-only, cites): `app/web/static/js/chat.js:113` (comment: the plain chat posts no `agent_slug`) and `:3961` (`if (agentSlug) body.agent_slug = agentSlug;`), the `llm_calls` ledger (`src/models/llm_observability.py`, fields in `src/observability/llm_record.py:96-118`), the CLI chat path (`cli/commands/chat.py`, `agnes chat --agent <slug> --once --json`). This repository's `clients/macos/` has **no chat surface** (liveness census §4, [`../specs/2026-09-23-web-frontend-liveness-census.md`](../specs/2026-09-23-web-frontend-liveness-census.md)), so the "desktop client" of the report is whichever wrapper drives that CLI path; step 0 of the runbook identifies it.
- Produces: a runbook an operator can execute in 30 minutes to confirm or refute the hypothesis; feeds spec §15 and Phase 5.

- [ ] **Step 1: Write the runbook**

```markdown
# Runbook: why does the desktop client answer better than web chat?

**Symptom.** Users report the native desktop client gives noticeably better
answers than the web chat for the same question on the same instance.

**Hypothesis.** The two clients do not run the same agent. The reported
"desktop client" is a wrapper around the CLI chat path
(`agnes chat --agent <slug> --once --json`) — it is **not** this repository's
`clients/macos/`, which has no chat surface (liveness census §4) — so every
turn carries an **agent profile** (system prompt, pinned model, scope, memory). The
web chat's default surface posts **no `agent_slug`** — see the comment at
`app/web/static/js/chat.js:113` and the guard at `:3961`
(`if (agentSlug) body.agent_slug = agentSlug;`) — so it runs the instance-wide
default configuration. If that is the whole difference, the fix is a chat
default, not a rewrite.

This runbook measures it instead of arguing about it. Postgres app-state only
(`llm_calls` is Postgres-only under the A3 ratchet).

## 0. Identify the client

Ask the reporters which application they mean and confirm it calls
`agnes chat --agent <slug>` (its logs, or `llm_calls.workload = 'cli'` for
their user id). This repository's `clients/macos/` is a Marketplace browser
and Agent-Runs cockpit with no chat, so it cannot be the client in the report.
If the client does not wrap the CLI, the hypothesis below does not apply:
record what it does call and stop here.

## 1. Produce two comparable turns

1. Pick one question with a checkable answer (a metric from the catalog).
2. Ask it once from the desktop client and once from the web chat within a few
   minutes of each other, as the **same user**.
3. Note both approximate timestamps.

## 2. Find the two turns in the ledger

```sql
SELECT created_at, workload, purpose, session_id, turn_id, agent_id,
       model_requested, model_response, input_tokens, output_tokens,
       cache_read_tokens, cost_usd, latency_ms
FROM llm_calls
WHERE user_id = '<user id>'
  AND created_at BETWEEN '<t0>' AND '<t1>'
ORDER BY created_at;
```

Each user-visible turn is one `turn_id`; a turn may span several rows (tool
calls). Group them:

```sql
SELECT turn_id, min(created_at) AS started, max(agent_id) AS agent_id,
       max(workload) AS workload, count(*) AS calls,
       sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
       sum(cache_read_tokens) AS cache_read_tokens, sum(cost_usd) AS cost_usd,
       max(model_response) AS model
FROM llm_calls
WHERE user_id = '<user id>' AND created_at BETWEEN '<t0>' AND '<t1>'
GROUP BY turn_id ORDER BY started;
```

## 3. Read the difference

| Column | Desktop turn | Web turn | Meaning if they differ |
|---|---|---|---|
| `agent_id` | set | `NULL` | **Hypothesis confirmed**: web ran without an agent profile. |
| `model_response` | e.g. a larger model | a smaller one | the agent pins a different model — part of the same cause |
| `input_tokens` (first row) | larger | smaller | the agent's system prompt / memory / skills are in play |
| `calls` | more | fewer | the agent used tools (catalog lookup, SQL) the plain chat did not |
| `cache_read_tokens` | > 0 | 0 | the agent's prompt is cached — cheaper, not smarter |

If `agent_id` is set on both, compare the two agents' definitions
(`GET /api/v1/agents/{slug}`) — prompt, `model`, `scope`, `memory_write_mode`.

## 4. Confirm from the web side

In the browser, open the web chat, DevTools → Network, send a message, and
inspect the WebSocket frame or POST body: with the default surface there is no
`agent_slug` key. Now open the same chat with an agent selected (the agent
picker sets `agentSlug`) and repeat — the body carries `agent_slug` and the
ledger row gets `agent_id`.

## 5. Decide

- **`agent_id` is the only difference** → product decision: give the web chat
  a configured default agent (`instance.yaml`, the same profile the desktop
  uses) so both clients share one brain. No frontend rewrite is involved; the
  SPA chat (Phase 5) simply inherits the default.
- **Same agent, different model** → the desktop pins a model the web default
  does not; align `model` on the agent or the default.
- **Same agent, same model, still worse** → the gap is in the client
  (rendering of tool results, truncation, streaming). Capture both transcripts
  and file it with the two `turn_id`s.

Record the outcome in the tracker issue for the desktop/web gap and link the
two `turn_id`s — they are the evidence.
```

- [ ] **Step 2: Verify the two cited lines are still accurate**

Run: `sed -n '113p;3961p' app/web/static/js/chat.js`
Expected: line 113 contains `agent_slug`; line 3961 is `if (agentSlug) body.agent_slug = agentSlug;` (whitespace aside). If either moved, update the two line references in the runbook to where `grep -n "agent_slug" app/web/static/js/chat.js` finds them.

- [ ] **Step 3: Commit**

```bash
git add docs/runbooks/desktop-web-chat-gap.md
git commit -m "docs: runbook to measure the desktop vs web chat quality gap from llm_calls"
```

---

### Task 9: Sync-map rows, doc index, changelog fragment, lane run

**Files:**
- Modify: `CONTRIBUTING.md` (append rows to the sync-map table; the table's last row is at line 236, immediately before the `### Parity enforcement reality` heading at 238)
- Modify: `docs/README.md` (For operators list ends at :40; For developers list starts at :77)
- Create: `changelog.d/frontend-contracts.md`

**Interfaces:**
- Consumes: every file created in Tasks 1–8.
- Produces: the review team (`/agnes-review`) and `scripts/verify_syncmap.py` see the new coupling rules; the release cut sees the user-facing change.

- [ ] **Step 1: Append four sync-map rows**

Insert after the last existing row of the `| Change | Mirror surface that MUST update | Severity | CI guard? |` table (before `### Parity enforcement reality`):

```markdown
| Field added/changed in `config/schemas/brand.schema.json` | `scripts/brand_from_tokens.py` (`PAPER_TO_REGISTRY`) + regenerated `config/brands/agnes-paper.json` + `app/branding.py` (`BRAND_TO_THEME_KEY`/`BRAND_TO_DS_EXTRA`) + `docs/branding.md` table | BLOCKING | `tests/test_brand_schema.py`, `tests/test_brand_from_tokens.py`, `tests/test_branding.py::test_default_brand_is_identity_over_paper_tokens` |
| New or changed plain-hex `--ds-*` token in the `paper` block of `design-tokens.css` | regenerate `config/brands/agnes-paper.json` (`python scripts/brand_from_tokens.py`) | BLOCKING | `tests/test_brand_from_tokens.py::test_committed_default_brand_is_fresh` |
| `/api/` route gains or loses a typed success response (`response_model=` / Pydantic return) | `make update-openapi-snapshot` + `python scripts/list_untyped_api_routes.py --write` (the ratchet only shrinks; a NEW untyped route needs a reason in the PR) | BLOCKING | `tests/test_openapi_snapshot.py` + `tests/test_api_response_typing_ratchet.py` |
| New state-panel kind in `macros/_state.html`, new AG-UI event type in `app/api/agent_sse.py`, new `nav_style` option, or new `data-theme` palette | `config/schemas/ui-vocabulary.json` enum + the design spec that owns the vocabulary | BLOCKING | `tests/test_ui_vocabulary_contract.py` |
```

- [ ] **Step 2: Add the doc index lines**

In `docs/README.md`, append to the **For operators** list (after the `runbooks/wal-recovery.md` line):

```markdown
- [`branding.md`](branding.md) — rebranding an instance with a brand file (`AGNES_BRAND_FILE` / `instance.brand_file`): colours, shell, logos, the contrast warnings
- [`runbooks/desktop-web-chat-gap.md`](runbooks/desktop-web-chat-gap.md) — runbook: measure from `llm_calls` whether the desktop client's better answers are an agent-profile difference
```

And to the **For developers** list (after the `feature-flags.md` line):

```markdown
- [`superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`](superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md) — the web frontend direction: language-agnostic contracts (brand schema, UI vocabulary, typed OpenAPI) under a React + TypeScript SPA replacing Jinja pages route by route
```

- [ ] **Step 3: Write the changelog fragment**

```markdown
### Added
- **Brand files.** An operator can rebrand an instance with one JSON brand file
  (`AGNES_BRAND_FILE` env or `instance.brand_file`; schema in
  `config/schemas/brand.schema.json`) that recolors the chrome and supplies the
  default nav style from its `shell`. Explicit `theme:` keys and `nav_style`
  still win; with no brand file configured nothing changes. A palette below
  WCAG AA 4.5:1 is logged once at startup. See `docs/branding.md`.

### Internal
- `tests/snapshots/untyped_api_routes.txt` is a shrink-only ratchet of `/api/`
  routes whose success response has no schema in the OpenAPI snapshot
  (`scripts/list_untyped_api_routes.py`); `config/schemas/ui-vocabulary.json`
  pins the state-panel kinds, AG-UI event types, nav styles and theme values to
  their runtime sources. Both back the web-frontend contracts design
  (`docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`).
- Runbook `docs/runbooks/desktop-web-chat-gap.md` measures the desktop-vs-web
  chat gap from the `llm_calls` ledger.
```

- [ ] **Step 4: Run the guards and the impacted lane**

```bash
source .venv/bin/activate
python scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_brand_schema.py tests/test_brand_from_tokens.py tests/test_branding.py tests/test_branding_wiring.py tests/test_api_response_typing_ratchet.py tests/test_ui_vocabulary_contract.py -q
# Lanes only, never the whole suite: the full ~24 000 tests are CI's job on the push (CONTRIBUTING.md → "Test lanes").
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

Expected: all green. If `test_changelog_integrity.py` complains, the fix is spelled out in its message (heading names, bullet at column 0).

- [ ] **Step 5: Commit**

```bash
git add CONTRIBUTING.md docs/README.md changelog.d/frontend-contracts.md
git commit -m "docs: sync-map rows, index entries and changelog for the frontend contracts"
```

- [ ] **Step 6: Pre-push gate (do not push)**

Run: `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
Expected: green. This is the pre-push gate and the LAST local run — do not follow it with a full-suite run, CI computes that on the push. Report any red test with its output in the hand-off; do not push or open a PR — that is the human's call.

---

## Self-review

**Spec coverage.** §5 contracts table: `brand.schema.json` (T1), `ui-vocabulary.json` (T7), typed `openapi.json` + ratchet (T6); `spa-routes.json` is Plan C by design. §9: scoped `R G B` tokens via `brand_spa_tokens_css` (T4), no ThemeProvider involved. §10: ratchet + snapshot (T6); openapi-typescript is Plan C. §14: schema mirrors registry 1.9.4 + `extensions.agnes` (T1), generated default (T2), `brand_css_overrides()` gated + legacy keys win (T4/T5), `shell`→nav_style only when nothing explicit (T5), logo light/dark accepted (T1; consumed Phase 6), customer brands out of repo (`docs/branding.md`, T5). §15: runbook (T8). §12 pinned-deps/CSP are Plans B/C. Sync-map rows and changelog (T9).

**Placeholder scan.** No TBD/TODO; every code step has full code; `docs/branding.md` example uses `example.com`, `example`, `<install-dir>`. The line-number citations in T5/T8 are verified by explicit grep steps.

**Type consistency.** `hex_to_rgb_triplet` exists in both `scripts/brand_from_tokens.py` and `app/branding.py` on purpose (the script must stay stdlib-only and importable without the app); both return `"R G B"`. `brand_css_overrides()` takes no argument everywhere (T4, T5, sync-map); `brand_to_ds_overrides(brand)` is the pure form used by the identity test. `is_operator_brand_active()` is what both `brand_css_overrides()` and `brand_nav_style()` gate on, so a broken operator file emits nothing and sets no nav style — asserted in T3 and T4.
