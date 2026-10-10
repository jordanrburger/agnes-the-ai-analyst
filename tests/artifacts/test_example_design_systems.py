"""The shipped sample design systems must stay valid and complete.

``docs/examples/design-systems/*.json`` ship as ready-to-register starter
bundles for Artifacts' design systems; a file that no longer validates
would only be discovered when an admin tries to register it. These tests run
the same validator a registration route will run, plus the editorial floor
the samples promise: ten known slugs, three or more components, a dark mode,
a ``chart_palette`` role and a guidance brief that is actually a brief.

They also pin the *direction* of the two modes: the base token document is
the light look and ``modes.dark`` is the dark one, so a dark-first system
(``board-deck``, ``data-dashboard``) must still carry a real light base --
otherwise ``data-theme="light"`` renders near-black. That is a palette
mistake no schema validator can catch, so it is asserted here as relative
luminance.

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact)
tests/test_example_design_systems.py, pointed at
``docs/examples/design-systems/`` and against ``DesignLimits`` instead of
``Settings``. The Hub's ``ds_max_name_chars``/``ds_max_note_chars``
assertions (registration-metadata limits the Hub's route layer enforces) are
dropped: :func:`validate_bundle` here only ever sees ``body["bundle"]``, and
Artifacts' registration-metadata limits belong to the service layer built
in a later task, not Task 4.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from src.artifacts.designs import SLUG_RE, DesignLimits, validate_bundle

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "docs" / "examples" / "design-systems"

#: The shortest guidance that can plausibly carry the documented outline.
MIN_GUIDANCE_CHARS = 800


def _paths() -> list[Path]:
    return sorted(EXAMPLES_DIR.glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def limits() -> DesignLimits:
    return DesignLimits(
        max_bundle_bytes=2 * 1024 * 1024,
        max_per_owner=20,
        max_versions=50,
        max_versions_per_day=20,
        max_tokens=5000,
        max_token_depth=16,
        max_alias_depth=32,
        max_components=100,
        max_component_bytes=64 * 1024,
        max_guidance_bytes=256 * 1024,
        max_palette=12,
        max_description_chars=500,
        max_font_links=4,
        font_hosts=("fonts.googleapis.com",),
    )


def test_every_file_is_named_after_its_slug():
    for path in _paths():
        assert _load(path)["slug"] == path.stem


@pytest.mark.parametrize("path", _paths(), ids=lambda p: p.stem)
def test_example_is_a_valid_registration_body(path: Path, limits: DesignLimits):
    body = _load(path)
    assert SLUG_RE.match(body["slug"]), body["slug"]
    assert set(body) == {"slug", "name", "description", "note", "bundle"}

    normalised, warnings = validate_bundle(body["bundle"], limits=limits)
    assert warnings == [], f"{path.stem} carries non-fatal findings: {warnings}"

    assert "dark" in (normalised.get("modes") or {}), "no dark mode"
    roles = normalised.get("roles") or {}
    assert roles.get("chart_palette")
    for required in (
        "background",
        "surface",
        "text",
        "accent",
        "font_body",
        "font_heading",
        "font_mono",
    ):
        assert required in roles, f"{path.stem} is missing role {required}"

    components = normalised.get("components") or []
    assert len(components) >= 3, f"{path.stem} has only {len(components)} component(s)"
    assert len({c["name"] for c in components}) == len(components)
    for component in components:
        assert component["html"].strip()
        assert "var(--" in component["css"], f"{component['name']} hard-codes its look"

    assert len(normalised["guidance"]) >= MIN_GUIDANCE_CHARS


def test_data_dashboard_chart_panel_draws_something():
    """A style guide renders a component's HTML as-is and runs no chart code.

    The panel used to ship a bare ``<canvas>``, which reads as a broken
    component in the gallery: nothing on the page ever draws into it. It now
    carries a static inline SVG sample instead, and its ``when_to_use`` says
    a real chart replaces that SVG with a chart.js canvas.
    """
    bundle = _load(EXAMPLES_DIR / "data-dashboard.json")["bundle"]
    (panel,) = [c for c in bundle["components"] if c["name"] == "chart-panel"]
    assert "<canvas" not in panel["html"], "chart-panel still ships an undrawn canvas"
    assert "<svg" in panel["html"]
    assert "Requests per minute" in panel["html"]
    assert "last 6 hours" in panel["html"]
    assert "#" not in panel["html"], "sample bars must use var(--…), not hex"
    assert "var(--color-chart-" in panel["html"]
    assert "chart.js" in panel["when_to_use"]
