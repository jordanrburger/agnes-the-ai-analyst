"""Guards for the artifacts vendored visualization libraries (#agnes artifacts
host, issue tracked as the "empty charts" fix): every script tag an agent is
told to write, and every script tag Agnes itself generates, must resolve to
one of the vendored, allowlisted `/_static/<name>` files — never a CDN URL,
never an empty `src`.

Deliberately does not open a browser: these are static, mechanical checks
over the skill Markdown and the designkit HTML generators, matching how the
rest of the artifacts test suite treats CSP conformance as a text-scan
problem (see ``code_review_scan.py``).
"""

from __future__ import annotations

import re
from pathlib import Path

from app.api.artifacts_reader import _FONTS_ROOT, _STATIC_FILES
from src.artifacts.designkit import starter_html, style_guide_html
from src.artifacts.tokens import TokenLimits, validate_document

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "src" / "_builtin_marketplace" / "plugins" / "artifact-publisher"

# Every markdown file a user's agent actually reads for this plugin.
SKILL_FILES = [
    PLUGIN_DIR / "skills" / "artifact-publisher" / "SKILL.md",
    PLUGIN_DIR / "skills" / "artifact-publisher" / "references" / "visualizations.md",
    PLUGIN_DIR / "skills" / "artifact-live-data" / "SKILL.md",
    PLUGIN_DIR / "skills" / "artifact-collaboration" / "SKILL.md",
]

SCRIPT_SRC_RE = re.compile(r'<script[^>]*\bsrc="([^"]*)"')
LINK_HREF_RE = re.compile(r'<link[^>]*\bhref="([^"]*)"')
STATIC_REF_RE = re.compile(r"/_static/([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*)")
CDN_RE = re.compile(r"(?i)\b(?:https?:)?//(?:cdn\.|cdnjs\.|unpkg\.)")
FENCED_CODE_RE = re.compile(r"```(?:html|js|javascript)\n(.*?)```", re.DOTALL)


def _code_blocks(text: str) -> list[str]:
    """Only fenced html/js code blocks -- the copy-pasteable recipes an agent
    actually executes, as opposed to prose that quotes a tag as an example of
    what NOT to write."""
    return FENCED_CODE_RE.findall(text)


def _static_names() -> set[str]:
    return set(_STATIC_FILES.keys())


def test_every_static_file_the_skill_names_is_in_the_allowlist():
    """Every ``/_static/<name>`` the skill/reference material tells an agent
    to write must actually exist in the served allowlist — a typo or a stale
    filename here would silently 404 in a published artifact."""
    names = _static_names()
    seen: set[str] = set()
    for path in SKILL_FILES:
        assert path.is_file(), path
        text = path.read_text(encoding="utf-8")
        for m in STATIC_REF_RE.finditer(text):
            seen.add(m.group(1))
    assert seen, "expected at least one /_static/ reference across the skill files"
    # ``/_static/fonts/...`` is served by its own route out of the bundled
    # fonts directory, not the flat allowlist -- check the file exists there.
    fonts = {n for n in seen if n.startswith("fonts/")}
    missing_fonts = sorted(n for n in fonts if not (_FONTS_ROOT / n.removeprefix("fonts/")).is_file())
    assert not missing_fonts, f"skill text names /_static/fonts/ files that are not bundled: {missing_fonts}"
    missing = (seen - fonts) - names
    assert not missing, f"skill text names /_static/ files not in _STATIC_FILES: {sorted(missing)}"


def test_skill_recipes_never_point_a_script_or_link_tag_at_a_cdn():
    """Inside every fenced html/js code block (the copy-pasteable recipes, as
    opposed to prose that quotes a forbidden tag as an example), every
    ``<script src>``/``<link href>`` must be a ``/_static/`` path -- never a
    CDN URL. The reader host's CSP has no ``https:`` in script-src or
    style-src, so a CDN URL in a recipe would just fail silently for whoever
    follows it."""
    for path in SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        for block in _code_blocks(text):
            for m in SCRIPT_SRC_RE.finditer(block):
                src = m.group(1)
                assert src.startswith("/_static/"), f"{path}: <script src={src!r}> is not a /_static/ path"
            for m in LINK_HREF_RE.finditer(block):
                href = m.group(1)
                if href.startswith(("/_static/", "#")):
                    continue
                raise AssertionError(f"{path}: <link href={href!r}> is not a /_static/ path")
            assert not CDN_RE.search(block), f"{path}: a recipe mentions a CDN host"


def test_visualizations_reference_file_is_shipped_and_pointed_to():
    ref = PLUGIN_DIR / "skills" / "artifact-publisher" / "references" / "visualizations.md"
    assert ref.is_file()
    skill = (PLUGIN_DIR / "skills" / "artifact-publisher" / "SKILL.md").read_text(encoding="utf-8")
    assert "references/visualizations.md" in skill


def test_skill_description_mentions_visualization_triggers():
    skill = (PLUGIN_DIR / "skills" / "artifact-publisher" / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = skill.split("---", 2)[1]
    for keyword in ("chart", "dashboard", "map", "3d", "table", "formula"):
        assert keyword in frontmatter.lower(), f"expected {keyword!r} in the skill's trigger description"


LIMITS = TokenLimits(16, 5000, 32)
_BUNDLE = {
    "tokens": {"color-bg": {"$type": "color", "$value": "#ffffff"}},
    "modes": {},
    "roles": {},
    "charts": {"library": "chart.js", "notes": ""},
    "diagrams": {"library": "mermaid", "notes": ""},
    "fonts": [],
    "components": [],
}


def _sets():
    base, dark, _ = validate_document(_BUNDLE["tokens"], None, limits=LIMITS)
    return base, dark


def test_starter_html_never_emits_an_empty_script_src():
    base, dark = _sets()
    s = starter_html(
        _BUNDLE,
        base,
        dark,
        chartjs_url="/_static/chart.umd.min.js",
        mermaid_url="/_static/mermaid.min.js",
    )
    for m in SCRIPT_SRC_RE.finditer(s):
        assert m.group(1), 'starter_html emitted a <script src="">'
        assert m.group(1).startswith("/_static/")


def test_style_guide_html_never_emits_an_empty_script_src():
    base, dark = _sets()
    g = style_guide_html(
        {"name": "n", "slug": "s", "owner": {}},
        {"version": 1, "created_at": ""},
        _BUNDLE,
        base,
        dark,
        chartjs_url="/_static/chart.umd.min.js",
        mermaid_url="/_static/mermaid.min.js",
        render_markdown=lambda md: "",
    )
    for m in SCRIPT_SRC_RE.finditer(g):
        assert m.group(1), 'style_guide_html emitted a <script src="">'
        assert m.group(1).startswith("/_static/")


def test_mermaid_script_is_a_classic_script_not_a_module():
    """The vendored mermaid build is an IIFE with no default export, and a
    module script needs CORS from an opaque-origin sandbox — both reasons the
    mermaid script must be a plain classic <script src>, never
    ``type="module"`` with an ``import`` statement."""
    base, dark = _sets()
    s = starter_html(
        _BUNDLE,
        base,
        dark,
        chartjs_url="/_static/chart.umd.min.js",
        mermaid_url="/_static/mermaid.min.js",
    )
    assert 'type="module"' not in s
    assert "import mermaid" not in s
    assert '<script src="/_static/mermaid.min.js"></script>' in s
    assert "mermaid.initialize(" in s


def test_all_new_vendor_files_exist_on_disk_and_are_allowlisted():
    new_files = [
        "chart.umd.min.js",
        "echarts.min.js",
        "d3.min.js",
        "topojson-client.min.js",
        "world-countries-110m.js",
        "tabulator.min.js",
        "tabulator.min.css",
        "three.iife.min.js",
        "katex.min.js",
        "katex-auto-render.min.js",
        "katex.min.css",
        "cytoscape.min.js",
        "anime.umd.min.js",
        "rough.min.js",
    ]
    static_root = REPO_ROOT / "app" / "web" / "static"
    for name in new_files:
        assert name in _STATIC_FILES, f"{name} missing from _STATIC_FILES"
        relative, _media_type = _STATIC_FILES[name]
        assert (static_root / relative).is_file(), relative


def test_katex_css_has_no_external_font_url():
    """The rewritten katex.min.css must inline every font as a data: URI --
    none of the stock woff/woff2/ttf relative font paths may remain, since
    font-src is data: only."""
    css = (REPO_ROOT / "app" / "web" / "static" / "vendor" / "katex.min.css").read_text(encoding="utf-8")
    assert "url(fonts/" not in css
    assert css.count("@font-face") >= 20
    assert css.count("data:font/woff2;base64,") >= 20
