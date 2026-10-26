# tests/test_branding.py
"""app/branding.py: which brand file applies, validation, caching, fallback."""

from __future__ import annotations

import copy
import dataclasses
import json
import logging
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
    _write(tmp_path / "brands", VALID, "acme.json")
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "brands/acme.json" if keys == ("instance", "brand_file") else default,
    )
    assert branding.configured_brand_path() == tmp_path / "brands" / "acme.json"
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
    import os

    _write(tmp_path, dict(VALID, id="example-brand-v2"))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert branding.get_brand().id == "example-brand-v2"


# append to tests/test_branding.py
import re


def _paper_tokens() -> dict[str, str]:
    css = (Path(__file__).parent.parent / "app/web/static/css/design-tokens.css").read_text(encoding="utf-8")
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    block = re.search(r':root\[data-theme="paper"\]\s*\{(.*?)\}', stripped, re.DOTALL).group(1)
    return {k: v.lower() for k, v in re.findall(r"(--ds-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", block)}


def test_hex_triplet_round_trip():
    assert branding.hex_to_rgb_triplet("#0284c7") == "2 132 199"
    assert branding.rgb_triplet_to_hex("2 132 199") == "#0284c7"


def test_default_brand_is_identity_over_paper_tokens():
    """The one property that makes the default brand safe: every --ds-* variable it
    would emit already has that exact value in the paper theme."""
    overrides = branding.brand_to_ds_overrides(branding.get_brand())
    paper = _paper_tokens()
    # Colours only: `_paper_tokens` reads hex values, and the font variables are
    # checked against the paper stylesheet by the next test.
    ds_vars = {k: v.lower() for k, v in overrides.items() if k.startswith("--ds-") and v.startswith("#")}
    assert ds_vars, "the default brand derives no --ds-* colour variables at all"
    diverging = {k: (v, paper.get(k)) for k, v in ds_vars.items() if paper.get(k) != v}
    assert diverging == {}, f"default brand would repaint the paper theme: {diverging}"


def _css_decl(path: str, block_re: str, var: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", (Path(__file__).parent.parent / path).read_text(encoding="utf-8"), flags=re.DOTALL)
    block = re.search(block_re + r"\s*\{(.*?)\}", css, re.DOTALL).group(1)
    return re.search(re.escape(var) + r"\s*:\s*([^;]+);", block).group(1).strip()


def test_default_brand_font_and_radii_are_identity_over_paper():
    """The default brand's typography and radii name exactly what the paper chrome
    already renders (quote style aside), so a copy of it changes no shape."""
    overrides = branding.brand_to_ds_overrides(branding.get_brand())
    paper_font = _css_decl("app/web/static/css/design-tokens.css", r':root\[data-theme="paper"\]', "--ds-font")
    assert overrides["--ds-font"].replace('"', "'") == paper_font.replace('"', "'")
    assert overrides["--font-primary"] == overrides["--ds-font"]
    base_mono = _css_decl("app/web/static/css/design-tokens.css", r":root", "--ds-font-mono")
    assert overrides["--ds-font-mono"].replace('"', "'") == base_mono.replace('"', "'")
    for step in ("sm", "md", "lg"):
        assert overrides[f"--radius-{step}"] == _css_decl(
            "app/web/static/style-custom.css", r":root", f"--radius-{step}"
        )
    assert overrides["--radius"] == overrides["--radius-lg"]


def test_operator_brand_typography_and_radii_reach_the_chrome(tmp_path, monkeypatch):
    doc = copy.deepcopy(VALID)
    doc["theme"]["typography"] = {
        "fontFamily": "Georgia, 'Times New Roman', serif",
        "fontDisplay": "Georgia",
        "fontMono": "Menlo",
    }
    doc["theme"]["radii"] = {"sm": "2px", "md": "16px", "lg": "24px"}
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(_write(tmp_path, doc)))
    overrides = branding.brand_css_overrides()
    assert overrides["--ds-font"] == overrides["--font-primary"] == "Georgia, 'Times New Roman', serif"
    assert overrides["--ds-font-mono"] == overrides["--font-mono"] == "Menlo"
    assert not any("display" in k for k in overrides), "the chrome has no display-font variable"
    assert (overrides["--radius-sm"], overrides["--radius-md"], overrides["--radius-lg"]) == ("2px", "16px", "24px")
    assert overrides["--radius"] == "24px"
    assert "--ds-radius-btn" not in overrides


def test_a_quoted_brand_font_renders_unescaped_in_theme_html(tmp_path, monkeypatch):
    """`_theme.html` writes into a `<style>` element, where an autoescaped `&#39;`
    stays literal and invalidates the declaration."""
    from types import SimpleNamespace

    from app.instance_config import get_theme_css_overrides
    from app.web.router import templates

    doc = copy.deepcopy(VALID)
    doc["theme"]["typography"] = {"fontFamily": "'Source Sans 3', sans-serif"}
    doc["extensions"]["agnes"]["tokens"]["--ds-font-mono"] = "'JetBrains Mono', monospace"
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(_write(tmp_path, doc)))
    html = templates.env.get_template("_theme.html").render(
        config=SimpleNamespace(theme_overrides=get_theme_css_overrides)
    )
    assert "--ds-font: 'Source Sans 3', sans-serif;" in html
    assert "--ds-font-mono: 'JetBrains Mono', monospace;" in html
    assert "&#39;" not in html


def test_brand_css_overrides_drops_a_value_that_is_not_plain_css(tmp_path, monkeypatch):
    """The schema already refuses it; the render-time check is what the unescaped
    output relies on, so it must hold on its own."""
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(_write(tmp_path, VALID)))
    brand = branding.get_brand()
    evil = dataclasses.replace(brand, tokens={"--ds-hero-bg": "red</style><script>x</script>"})
    monkeypatch.setattr(branding, "get_brand", lambda: evil)
    overrides = branding.brand_css_overrides()
    assert "--ds-hero-bg" not in overrides
    assert overrides["--ds-primary"] == "#111827"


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
    assert tokens["--background"] == "250 251 252"
    assert tokens["--primary"] == "43 66 146"
    assert tokens["--muted-foreground"] == "71 84 103"
    assert tokens["--primary-foreground"] == "255 255 255"
    css = branding.brand_spa_tokens_css(branding.get_brand())
    assert css.startswith(branding.SPA_TOKEN_SELECTOR + " { ")
    assert "--background: 250 251 252;" in css
    assert css.endswith(" }")


def test_brand_spa_theme_passes_through_the_registry_groups_the_spa_consumes():
    doc = json.loads(json.dumps(VALID))
    doc["theme"]["colorsDark"] = {"background": "0 0 0"}
    doc["theme"]["typography"] = {"fontFamily": "Inter, sans-serif"}
    doc["theme"]["radii"] = {"sm": "4px", "md": "6px", "lg": "8px"}
    doc["theme"]["shadows"] = {"sm": "0 1px 2px rgba(0,0,0,0.1)"}
    doc["theme"]["spacing"] = {"gutter": "16px"}  # not yet mapped to a var — passed through, unused
    brand = branding.Brand.from_dict(doc, Path("/x/brand.json"))
    theme = branding.brand_spa_theme(brand)
    assert theme["colorsDark"] == {"background": "0 0 0"}
    assert theme["typography"] == {"fontFamily": "Inter, sans-serif"}
    assert theme["radii"] == {"sm": "4px", "md": "6px", "lg": "8px"}
    assert theme["shadows"] == {"sm": "0 1px 2px rgba(0,0,0,0.1)"}
    assert "spacing" not in theme


def test_spa_theme_css_vars_maps_typography_radii_shadows():
    theme = {
        "colors": {"primary": "1 2 3"},
        "typography": {"fontFamily": "Inter, sans-serif", "fontMono": "monospace"},
        "radii": {"sm": "4px", "md": "6px", "lg": "8px"},
        "shadows": {"sm": "0 1px 2px black", "lift": "0 2px 4px black"},
    }
    css_vars = branding.spa_theme_css_vars(theme)
    assert css_vars["--primary"] == "1 2 3"
    assert css_vars["--font-sans"] == "Inter, sans-serif"
    assert css_vars["--font-mono"] == "monospace"
    assert css_vars["--radius-sm"] == "4px"
    assert css_vars["--radius-md"] == "6px"
    assert css_vars["--radius-lg"] == "8px"
    assert css_vars["--shadow-sm"] == "0 1px 2px black"
    assert css_vars["--shadow-lift"] == "0 2px 4px black"


def test_spa_theme_css_vars_dark_scheme_reads_colors_dark():
    theme = {"colors": {"primary": "1 2 3"}, "colorsDark": {"primary": "9 9 9"}}
    assert branding.spa_theme_css_vars(theme, "light")["--primary"] == "1 2 3"
    assert branding.spa_theme_css_vars(theme, "dark")["--primary"] == "9 9 9"


def test_spa_theme_css_vars_without_dark_colours_is_empty_for_dark_scheme():
    theme = {"colors": {"primary": "1 2 3"}}
    assert branding.spa_theme_css_vars(theme, "dark") == {}


def test_brand_spa_tokens_css_emits_a_scoped_dark_block_when_colors_dark_is_set(tmp_path):
    doc = json.loads(json.dumps(VALID))
    doc["theme"]["colorsDark"] = {"primary": "9 9 9"}
    brand = branding.Brand.from_dict(doc, Path("/x/brand.json"))
    css = branding.brand_spa_tokens_css(brand)
    dark_rule = next(line for line in css.splitlines() if "--primary: 9 9 9;" in line)
    dark_selector = dark_rule.split("{", 1)[0]
    # Every branch carries the dark condition — the portal one included, or it
    # would take the dark palette in light mode too.
    branches = [b.strip() for b in dark_selector.split(",")]
    assert branches == [f'[data-theme="dark"] {b.strip()}' for b in branding.SPA_TOKEN_SELECTOR.split(",")]


def test_default_brand_dark_fills_carry_a_readable_label():
    """colorsDark's pale primary/destructive fills would otherwise inherit the
    light palette's white label (~2:1)."""
    dark = branding.get_brand().raw["theme"]["colorsDark"]
    for fill, label in (("primary", "primaryForeground"), ("destructive", "destructiveForeground")):
        assert branding.contrast_ratio(dark[fill], dark[label]) >= 4.5, (fill, dark[fill], dark[label])


def test_jinja_dark_primary_fill_carries_a_readable_label():
    """The server-rendered chrome's dark themes lighten --ds-primary for AA on
    dark surfaces, so the label on that fill (.btn-primary) cannot stay the
    light theme's white. Checked per dark variant, with each variant block
    layered over the shared dark block the way the cascade does."""
    css_path = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "css" / "design-tokens.css"
    css = re.sub(r"/\*.*?\*/", "", css_path.read_text(encoding="utf-8"), flags=re.DOTALL)
    block_re = re.compile(r':root\[data-theme="dark"\](?:\[data-theme-variant="(\w+)"\])?\s*\{(.*?)\}', re.DOTALL)
    decl_re = re.compile(r"(--ds-primary(?:-ink)?)\s*:\s*(#[0-9a-fA-F]{6})\s*;")
    shared: dict[str, str] = {}
    variants: dict[str, dict[str, str]] = {}
    for m in block_re.finditer(css):
        target = shared if m.group(1) is None else variants.setdefault(m.group(1), {})
        target.update(decl_re.findall(m.group(2)))
    assert {"blue", "paper"} <= variants.keys()
    for name, overlay in {"dark": {}, **variants}.items():
        tokens = {**shared, **overlay}
        fill, ink = (branding.hex_to_rgb_triplet(tokens[k]) for k in ("--ds-primary", "--ds-primary-ink"))
        assert branding.contrast_ratio(fill, ink) >= 4.5, (name, tokens)


def test_default_brand_spa_tokens_css_carries_a_dark_block():
    """agnes-paper.json ships colorsDark, so the bundled default's SPA CSS
    switches with <html data-theme="dark"> exactly like the Jinja chrome."""
    css = branding.brand_spa_tokens_css(branding.get_brand())
    assert '[data-theme="dark"]' in css
    assert "--font-sans:" in css
    assert "--radius-sm: 6px;" in css


def test_spa_theme_css_vars_matches_the_shared_ds_contract_fixture():
    """The other half of the contract: web/src/theme/spa-brand-css-vars.contract.
    test.tsx mounts the real @keboola/design ThemeProvider on the SAME fixture
    and asserts the same expected*Vars — proving this function is not a guess
    at the design system's (unexported) internal tokensToCssVars."""
    fixture_path = Path(__file__).resolve().parent.parent / "web" / "src" / "theme" / "spa-brand-theme.fixture.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert branding.spa_theme_css_vars(fixture["theme"], "light") == fixture["expectedLightVars"]
    assert branding.spa_theme_css_vars(fixture["theme"], "dark") == fixture["expectedDarkVars"]


def _specificity(compound: str) -> tuple[int, int]:
    """``(ids, classes-and-attributes)`` — neither selector names an element type."""
    return (compound.count("#"), compound.count(".") + compound.count("["))


def test_spa_token_selector_outranks_the_design_systems_own_scope():
    """Both selectors address the same two elements, and the design system's block
    arrives in the bundle's stylesheet, which the shell loads from the body — after
    its own ``<style>`` in the head. On a specificity tie the cascade hands the
    tokens to whichever came last, so the operator's brand would never paint. Each
    compound is doubled to settle it by weight, wherever the tags end up."""
    mine = [c.strip() for c in branding.SPA_TOKEN_SELECTOR.split(",")]
    theirs = [c.strip() for c in branding.SPA_DESIGN_TOKEN_SELECTOR.split(",")]
    assert theirs == ["#agnes-spa", ".tailwindcss-preflight", "body > [role=toolbar]", "[class~='tw:z-overlay']"]
    (
        mount,
        mount_components,
        portal,
        portal_components,
        toolbar,
        toolbar_components,
        body_level_components,
        overlay_layer,
    ) = mine
    assert _specificity(overlay_layer) > _specificity("[class~='tw:z-overlay']")
    assert _specificity(mount) > _specificity("#agnes-spa")
    assert body_level_components == ".tailwindcss-preflight.tailwindcss-preflight"
    assert _specificity(body_level_components) > _specificity(".tailwindcss-preflight")
    assert _specificity(portal) > _specificity(".tailwindcss-preflight")  # the portal div carries both
    assert _specificity(toolbar) > _specificity("body > [role=toolbar]")
    # Every @keboola/design component re-declares the stock tokens on its own
    # `.tailwindcss-preflight` root, which beats anything inherited from the
    # mount; the brand has to land on those roots too, by weight.
    for components, scope in (
        (mount_components, mount),
        (portal_components, portal),
        (toolbar_components, toolbar),
    ):
        assert components == f"{scope} .tailwindcss-preflight"
        assert _specificity(components) > _specificity(".tailwindcss-preflight")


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


def test_default_brand_has_no_contrast_gap():
    # The paper primary was sky-600 (#0284c7, 4.1:1 under a white label) until it
    # moved to sky-700; the default brand now clears every pair it is checked on.
    assert branding.check_brand_contrast(branding.get_brand()) == []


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


def test_a_broken_operator_brand_is_read_once_per_mtime(tmp_path, monkeypatch):
    """The fallback path loads two files. Neither may evict the other, and the
    failure must be cached like a success — otherwise every request re-reads and
    re-validates the broken file for as long as it stays broken."""
    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    loaded: list[Path] = []
    real = branding.load_brand
    monkeypatch.setattr(branding, "load_brand", lambda p: (loaded.append(p), real(p))[1])

    for _ in range(3):
        assert branding.get_brand().id == "agnes-paper"

    assert loaded.count(path) == 1, "a failed load is cached under its own (path, mtime) key"
    assert loaded.count(branding.DEFAULT_BRAND_PATH) == 1, "the fallback must not evict the default"


def test_a_repaired_brand_file_is_picked_up(tmp_path, monkeypatch):
    """Caching the failure must not outlive the file that caused it."""
    import os

    path = _write(tmp_path, {"id": "x"})
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    assert branding.get_brand().id == "agnes-paper"

    _write(tmp_path, VALID)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert branding.get_brand().id == "example-brand"
    assert sum(1 for key in branding._BRAND_CACHE if key[0] == str(path)) == 1, "stale mtimes are evicted"


def test_css_overrides_and_nav_style_resolve_the_brand_once(tmp_path, monkeypatch):
    """The gate and the values come from ONE resolution. Two calls can disagree —
    the file is re-read whenever its mtime moves, and an operator brand that just
    became invalid answers the second call with the fallback — and the pair that
    disagrees emits the bundled default's colours as if an operator chose them."""
    operator = branding.load_brand(_write(tmp_path, VALID))
    default = branding.get_brand()
    calls: list[None] = []

    def _first_operator_then_default():
        calls.append(None)
        return operator if len(calls) == 1 else default

    monkeypatch.setattr(branding, "get_brand", _first_operator_then_default)

    assert branding.brand_css_overrides() == branding.brand_to_ds_overrides(operator)
    assert len(calls) == 1

    calls.clear()
    assert branding.brand_nav_style() == "topbar"
    assert len(calls) == 1


def test_a_permission_repair_is_picked_up(tmp_path, monkeypatch):
    """`chmod` moves ctime, not mtime. Keying the cache on mtime alone meant an
    unreadable brand stayed unreadable — branding disabled until the file's
    content changed or the process restarted — long after the permissions were
    fixed."""
    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    path.chmod(0o000)
    try:
        path.read_text(encoding="utf-8")
    except OSError:
        pass
    else:
        pytest.skip("this user can read a 0o000 file; the unreadable state is unreachable")

    assert branding.get_brand().id == "agnes-paper", "an unreadable brand falls back"

    path.chmod(0o644)
    assert branding.get_brand().id == "example-brand"


def test_concurrent_reloads_of_a_changed_brand_serve_it_instead_of_raising(tmp_path, monkeypatch):
    """Two threads that both miss the cache for one new file state both run the
    eviction that replaces the path's older entries. Evicting outside a lock, the
    second thread deleted a key the first had already removed (`KeyError`) — or
    walked the dict while the first inserted (`RuntimeError`) — so editing a
    mounted brand file could fail the requests in flight at that moment, which is
    exactly when an operator is watching. The cache is shared mutable state read
    from FastAPI's threadpool on every themed render; neither a brand nor the
    fallback may ever leave `get_brand()` as an exception.

    The interleaving is forced rather than raced for: a cache that parks the
    first deletion until the second thread also reaches one puts both threads in
    the eviction holding the same stale key, which is the collision itself.
    """
    import os
    import threading

    path = _write(tmp_path, VALID)
    monkeypatch.setenv(branding.BRAND_FILE_ENV, str(path))
    branding.get_brand()  # one state cached, so the next read has something to evict

    collide = threading.Barrier(2, timeout=1)

    class _ParkFirstDeletion(dict):
        def __delitem__(self, key):
            try:
                collide.wait()
            except threading.BrokenBarrierError:
                pass  # the fixed loader serialises, so the second party never arrives
            super().__delitem__(key)

    monkeypatch.setattr(branding, "_BRAND_CACHE", _ParkFirstDeletion(branding._BRAND_CACHE))

    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    failures: list[BaseException] = []
    results: list[str] = []

    def _read():
        try:
            results.append(branding.get_brand().id)
        except BaseException as exc:  # noqa: BLE001 — that nothing escapes is the assertion
            failures.append(exc)

    threads = [threading.Thread(target=_read) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not failures, f"a concurrent brand reload raised {failures[0]!r}"
    assert results == ["example-brand", "example-brand"]
