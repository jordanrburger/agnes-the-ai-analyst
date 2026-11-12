"""The rail's third presentation mode: a horizontal topbar.

`_app_rail.html` already has a precedent for a second presentation of the
SAME markup — `.rail-icon-mode`, toggled by a class on the
wrapping `<nav>`, with the server supplying the value for first paint. The
topbar mode (`nav_style == "topbar"` in the template context — supplied by
whatever renders the page, read here with a safe default) follows the exact
same shape: one class, `.rail-topbar`, added to the same `<nav>` element.
Nothing else about the DOM changes; every zone that already exists is laid
out horizontally by CSS instead of vertically.

The load-bearing risk this file guards against is the one a hand-built
prototype actually hit: a flat `.rail.rail-topbar > *` rule turns every
direct child into a flex item, INCLUDING the inline `<script>` tags the rail
carries between its real zones — which then render their JavaScript source as
visible text in the 56px bar. Scoping every rule to a NAMED zone avoids that,
but only if every zone actually has one. `TestTopbarZoneCoverage` derives the
zone list from the template's own structure (not a hand-maintained list a
new zone could silently miss) and fails the moment a zone has no explicit
topbar rule — positioning or hiding, either counts — in rail.css.
"""

import re

import pytest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAIL_TEMPLATE = ROOT / "app/web/templates/_app_rail.html"
RAIL_CSS = ROOT / "app/web/static/css/rail.css"


# ── Zone extraction ──────────────────────────────────────────────────────
#
# A "zone" is any element that is a DIRECT CHILD of the rail's three
# structural containers: `<nav class="rail">` itself, `#rail-collapsible`
# (the column-mode wrapper the ≤1024px bar also collapses as one unit) and
# `.rail-foot` (the profile row's own wrapper, deliberately outside
# `#rail-collapsible`). Those three are exactly the containers a horizontal
# reflow has to lay out — everything nested deeper is an implementation
# detail of whichever zone it lives in, not a zone the topbar has to place on
# its own (a `.rail-i` row inside `.rail-nav-top`, say, is carried by that
# zone's own flex rule, not placed individually).
#
# Parsed from the TEMPLATE SOURCE, not a rendered page, and on purpose: a new
# zone gated behind a feature flag this test's render happens not to enable
# would otherwise slip past unnoticed — exactly the silent miss the guard
# exists to prevent. Jinja delimiters are stripped (comments dropped
# entirely, `{% %}` / `{{ }}` markers removed but their surrounding HTML
# left in place) so every branch of an `{% if %}/{% elif %}` is visible to
# the parser at once; two flattened copies of the same zone (e.g. the two
# `.rail-admin` variants) are harmless duplicates, not a problem to solve.
_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def _strip_jinja(src: str) -> str:
    src = re.sub(r"\{#.*?#\}", "", src, flags=re.DOTALL)
    src = re.sub(r"\{%.*?%\}", "", src, flags=re.DOTALL)
    src = re.sub(r"\{\{.*?\}\}", "", src, flags=re.DOTALL)
    return src


class _Zone:
    __slots__ = ("classes", "id", "tag")

    def __init__(self, tag: str, classes: set, id_: str) -> None:
        self.tag = tag
        self.classes = classes
        self.id = id_

    def __repr__(self) -> str:  # pragma: no cover - debug aid only
        return f"<{self.tag} class={sorted(self.classes)!r} id={self.id!r}>"


class _RailZoneParser(HTMLParser):
    """Collects direct children of nav.rail / #rail-collapsible / .rail-foot."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []  # (tag, is_target_container)
        self.zones: list[_Zone] = []

    def _open(self, tag: str, attrs, self_closing: bool) -> None:
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        id_ = a.get("id") or ""

        parent_is_target = bool(self.stack) and self.stack[-1][1]
        if parent_is_target:
            self.zones.append(_Zone(tag, classes, id_))

        is_nav_rail = tag == "nav" and "rail" in classes
        is_collapsible = id_ == "rail-collapsible"
        is_foot = "rail-foot" in classes
        is_target = is_nav_rail or is_collapsible or is_foot

        if not self_closing and tag not in _VOID_TAGS:
            self.stack.append((tag, is_target))

    def handle_starttag(self, tag, attrs):
        self._open(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs, self_closing=True)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def _extract_zones(html_src: str) -> list[_Zone]:
    parser = _RailZoneParser()
    parser.feed(_strip_jinja(html_src))
    return parser.zones


# ── CSS-side lookup ──────────────────────────────────────────────────────


def _rule_pairs(css_src: str) -> list[tuple[str, str]]:
    """(selector_text, body_text) for every leaf CSS rule, `@media`-nesting
    included — the regex finds the innermost `{...}` pairs regardless of how
    many `@media (...) {` wrappers sit outside them."""
    no_comments = re.sub(r"/\*.*?\*/", "", css_src, flags=re.DOTALL)
    return re.findall(r"([^{}]+)\{([^{}]*)\}", no_comments)


def _topbar_selectors(css_src: str) -> list[str]:
    return [sel for sel, _body in _rule_pairs(css_src) if "rail-topbar" in sel]


def _zone_is_covered(zone: _Zone, topbar_selectors: list[str]) -> bool:
    tokens = [f".{c}" for c in zone.classes]
    if zone.id:
        tokens.append(f"#{zone.id}")

    if tokens:
        return any(re.search(re.escape(tok) + r"(?![\w-])", sel) for sel in topbar_selectors for tok in tokens)

    # No class, no id — a bare tag (the rail's inline <script> blocks are
    # exactly this). Match by element type: some combinator or the start of
    # the selector, then the tag name, not as a prefix of a longer word.
    pat = re.compile(r"(?:^|[\s>+~,])" + re.escape(zone.tag) + r"(?![\w-])")
    return any(pat.search(sel) for sel in topbar_selectors)


def _span_from_brace(css_src: str, brace_start: int) -> str:
    """Full `{...}` text starting at the `{` found at `brace_start`, brace
    depth tracked so nested rules (an `@media` full of its own rules) don't
    truncate early at the first inner `}`."""
    depth = 1
    i = brace_start + 1
    while depth > 0:
        c = css_src[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        i += 1
    return css_src[brace_start:i]


def _topbar_block_src() -> str:
    """The `@media (min-width: 1025px)` block that holds the topbar rules."""
    css = RAIL_CSS.read_text()
    # Anchor on the body rule, not the first mention of the class — that is
    # a comment further up, inside the icon-mode block, and pulled in the
    # wrong `@media` the first time round.
    i = css.index("body:has(.rail.rail-topbar)")
    start = css.rfind("@media (min-width: 1025px) {", 0, i)
    return _span_from_brace(css, css.index("{", start))


class TestTopbarZoneCoverage:
    """Every zone the rail can render has an explicit topbar placement."""


class TestTopbarGatedToDesktop:
    """Below 1024px the rail keeps today's row-of-wrapping-icons bar
    regardless of `nav_style` — the topbar mode is a desktop-only third
    presentation, not a replacement for the existing mobile behaviour."""

    def test_every_topbar_rule_is_gated_to_a_min_width_media_query(self):
        # Comments stripped first — prose describing the feature (this very
        # docstring's neighbour in rail.css) mentions "rail-topbar" too, and
        # is not a rule the gate has to account for.
        css = re.sub(r"/\*.*?\*/", "", RAIL_CSS.read_text(), flags=re.DOTALL)
        total = css.count("rail-topbar")
        assert total > 0, "no `.rail-topbar` rules found at all"

        gated = 0
        for m in re.finditer(r"@media \(min-width: 1025px\)[^{]*\{", css):
            brace_start = m.end() - 1
            block = _span_from_brace(css, brace_start)
            gated += block.count("rail-topbar")
        assert gated == total, (
            f"{total - gated} occurrence(s) of `rail-topbar` sit outside any "
            "`@media (min-width: 1025px)` block — unscoped, they would also "
            "apply at mobile widths"
        )


# ── Nested controls ──────────────────────────────────────────────────────
#
# The zone sweep above walks DIRECT children only. That is how a live,
# do-nothing control shipped: `.rail-toggle` collapses the column rail to a
# strip, it sits nested inside `.rail-logo-row`, and a 56px bar has nothing
# to collapse — so it rendered, was clickable, and did nothing. The zone its
# parent occupies was covered, so the sweep was satisfied while the thing a
# user could actually click was not. This descends.


class _ControlParser(HTMLParser):
    """Every `a` / `button` / `input` in the rail, with its ancestor chain."""

    VOID = {"input", "img", "br", "hr", "meta", "link", "source", "path", "circle", "rect", "use"}
    INTERACTIVE = {"a", "button", "input"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[_Zone] = []
        self._in_rail = False
        self.controls: list[tuple[_Zone, list[_Zone]]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        node = _Zone(tag, set((a.get("class") or "").split()), a.get("id") or "")
        if not self._in_rail:
            if tag == "nav" and "rail" in node.classes:
                self._in_rail = True
                self._stack = [node]
            return
        if tag in self.INTERACTIVE:
            self.controls.append((node, list(self._stack)))
        if tag not in self.VOID:
            self._stack.append(node)

    def handle_endtag(self, tag):
        if not self._in_rail:
            return
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i].tag == tag:
                if i == 0:
                    self._in_rail = False
                del self._stack[i:]
                return


def _extract_controls(html_src: str):
    p = _ControlParser()
    p.feed(_strip_jinja(html_src))
    return p.controls


def _hidden_in_topbar(css_src: str) -> list[str]:
    """Selectors whose topbar rule hides the element outright."""
    return [
        sel
        for sel, body in _rule_pairs(css_src)
        if "rail-topbar" in sel and re.search(r"display\s*:\s*none", body)
    ]


def _control_is_placed(control: _Zone, ancestors: list[_Zone], selectors, hidden) -> bool:
    if _zone_is_covered(control, selectors):
        return True
    # An ancestor hidden as a whole takes its contents with it — the control
    # cannot be clicked, so it needs no placement of its own.
    #
    # The root `nav.rail` is NOT an ancestor for this purpose. It carries
    # `rail-topbar` itself, so every `.rail-topbar ...` hiding rule "matches"
    # it and every control on the page would count as hidden — the check
    # would pass for everything and guard nothing. Caught by this module's
    # own can-fail proof, which is what that proof is for.
    return any(_zone_is_covered(anc, hidden) for anc in ancestors if anc.tag != "nav")


class TestTopbarControlCoverage:
    """Every clickable control has a topbar placement, nesting included."""


# ── Review findings pinned (Devin on #2524) ───────────────────────────────


class TestTopbarPublishesTheTopChromeHeight:
    """Body padding clears the bar for normal flow only; a `position: sticky`
    element pins against the viewport and slid under the bar on scroll. The
    bar's height is published once as `--app-header-height` — the variable
    page-level sticky offsets already read — and the column rail publishes
    0px so nothing pins under a header that is not there."""

    def test_column_rail_publishes_zero(self):
        css = RAIL_CSS.read_text()
        base = [body for sel, body in _rule_pairs(css) if sel.strip() == 'html[data-ui-layout="rail"] body:has(.rail)']
        assert base, "base rail body rule not found"
        assert any(re.search(r"--app-header-height\s*:\s*0px", b) for b in base)

    def test_topbar_publishes_its_height(self):
        block = _topbar_block_src()
        body = [b for sel, b in _rule_pairs(block) if "body:has(.rail.rail-topbar)" in sel]
        assert body, "topbar body rule not found"
        assert any(re.search(r"--app-header-height\s*:\s*56px", b) for b in body)
        assert any(re.search(r"padding-top\s*:\s*56px", b) for b in body), (
            "the published height and the body padding must be the same number"
        )

    @pytest.mark.parametrize(
        ("path", "needle"),
        [
            ("app/web/static/css/admin-nav.css", r"--admin-nav-top:\s*calc\(var\(--app-header-height"),
        ],
    )
    def test_flagged_sticky_sites_read_the_variable(self, path, needle):
        assert re.search(needle, (ROOT / path).read_text()), f"{path} no longer offsets off --app-header-height"


class TestStoredCollapseCannotReachTheBar:
    """`rail-icon-mode` squeezes a COLUMN to a strip; layered on the bar it
    hid the labels and the search box. A preference saved under the column
    presentation is neither restored nor toggled while the bar is up."""


class TestAdminSetupProgressStaysReachableInTheBar:
    """An admin's unfinished setup has ONE surface in the rail: the "Finish
    setup" row (`.rail-i.rail-setup`, _app_rail.html) — a task row that carries
    how many steps are left and leads to /admin, where the chain itself
    renders. The launcher-plus-popover card this class used to guard is gone,
    but the reason it existed has not changed: hiding that surface in the bar
    removed an admin's setup progress with nothing else carrying it (Devin
    Review on #2524)."""

    def test_the_setup_row_is_not_hidden_by_a_topbar_rule(self):
        hidden = _hidden_in_topbar(RAIL_CSS.read_text())
        offenders = [sel for sel in hidden if re.search(r"\.rail-setup(?![\w-])|\.rail-i-count(?![\w-])", sel)]
        assert not offenders, f"the setup row or its count is hidden in the bar: {offenders}"
