"""The rail's third presentation mode: a horizontal topbar.

`_app_rail.html` already has a precedent for a second presentation of the
SAME markup — `.rail-icon-mode.rail-strip-only`, toggled by a class on the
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


def _block_span(css_src: str, header_literal: str) -> str:
    """Full `{...}` text of the FIRST block starting at `header_literal`.

    Only safe for a header that occurs once in the file — several
    `@media (min-width: 1025px)` blocks share the identical literal header
    text, so a caller that needs a SPECIFIC one among several duplicates
    must locate its own `{` offset (e.g. via `re.finditer`) and call
    `_span_from_brace` directly instead.
    """
    start = css_src.index(header_literal)
    brace_start = css_src.index("{", start)
    return _span_from_brace(css_src, brace_start)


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

    def test_every_named_zone_has_a_topbar_rule(self):
        zones = _extract_zones(RAIL_TEMPLATE.read_text())
        assert zones, "the zone extractor found nothing — it is broken, not the rail"

        selectors = _topbar_selectors(RAIL_CSS.read_text())
        assert selectors, "rail.css has no `.rail-topbar` rules yet"

        missing = [repr(z) for z in zones if not _zone_is_covered(z, selectors)]
        assert not missing, (
            "these rail zones have no explicit topbar rule (positioning or "
            "hiding) in rail.css — a zone that falls through here disappears "
            "or breaks the 56px bar rather than being placed on purpose:\n" + "\n".join(f"  {m}" for m in missing)
        )

    def test_the_checker_can_fail(self):
        """Prove the guard actually guards.

        A checker that always returns True, or a zone extractor that quietly
        drops elements, would pass the test above for the wrong reason. Feed
        the real extractor a template with one more top-level zone than
        rail.css has ever heard of, and the real CSS-side lookup, and confirm
        it is reported as uncovered.
        """
        html_src = RAIL_TEMPLATE.read_text()
        injected = html_src.replace(
            '<div class="rail-foot">',
            '<div class="rail-foot"><div class="rail-totally-new-zone-xyz"></div>',
            1,
        )
        zones = _extract_zones(injected)
        new_zone = next((z for z in zones if "rail-totally-new-zone-xyz" in z.classes), None)
        assert new_zone is not None, "injection did not produce a detectable zone"

        selectors = _topbar_selectors(RAIL_CSS.read_text())
        assert not _zone_is_covered(new_zone, selectors), (
            "the checker reported an invented, never-styled zone as covered "
            "— it cannot fail, so it cannot guard anything"
        )

    def test_zone_extractor_finds_the_known_structural_zones(self):
        """Names a few zones by hand so a change to the extractor itself
        (not the template) that silently narrows what counts as a zone is
        caught here, separately from the coverage test above."""
        zones = _extract_zones(RAIL_TEMPLATE.read_text())
        found = {frozenset(z.classes) for z in zones if z.classes}
        for expected in (
            frozenset({"rail-logo-row"}),
            frozenset({"rail-collapsible"}),
            frozenset({"rail-search"}),
            frozenset({"rail-nav", "rail-nav-top"}),
            frozenset({"rail-history"}),
            frozenset({"rail-nav", "rail-nav-bottom"}),
            frozenset({"rail-admin"}),
            frozenset({"rail-foot"}),
            frozenset({"rail-getstarted", "rail-setupchain"}),
            frozenset({"app-user-menu", "rail-user-menu"}),
        ):
            assert expected in found, f"zone extractor missed {sorted(expected)}"
        # At least one bare, class-less zone — the inline <script> blocks.
        assert any(z.tag == "script" and not z.classes and not z.id for z in zones)


class TestTopbarGatedToDesktop:
    """Below 1024px the rail keeps today's row-of-wrapping-icons bar
    regardless of `nav_style` — the topbar mode is a desktop-only third
    presentation, not a replacement for the existing mobile behaviour."""

    def test_topbar_rules_absent_from_the_mobile_block(self):
        css = RAIL_CSS.read_text()
        mobile = _block_span(css, "@media (max-width: 1024px) {")
        assert "rail-topbar" not in mobile, (
            "a `.rail-topbar` rule leaked into the ≤1024px block — topbar must not apply below the desktop breakpoint"
        )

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


class TestNavStyleReadsWithASafeDefault:
    """`nav_style` is supplied by whatever renders the page (a config layer
    this file does not own); `_app_rail.html` only has to read it safely."""

    @staticmethod
    def _class_attr(rendered_context: dict) -> str:
        """Render the `<nav ...>` open tag's class attribute the way Jinja
        would, using the SAME expression the template carries, in isolation
        — avoids depending on a full app render (and the other agent's not
        yet merged `nav_style` plumbing) for a template-local contract."""
        from jinja2 import Environment

        env = Environment()
        tmpl = env.from_string(
            'rail{% if _admin_page and nav_style != "topbar" %}'
            " rail-icon-mode rail-strip-only{% endif %}"
            '{% if nav_style == "topbar" %} rail-topbar{% endif %}'
        )
        return tmpl.render(**rendered_context)

    def test_default_is_unchanged_when_nav_style_is_absent(self):
        assert self._class_attr({"_admin_page": False}) == "rail"

    def test_admin_default_is_unchanged_when_nav_style_is_absent(self):
        assert self._class_attr({"_admin_page": True}) == "rail rail-icon-mode rail-strip-only"

    def test_topbar_value_adds_the_one_new_class(self):
        assert self._class_attr({"_admin_page": False, "nav_style": "topbar"}) == "rail rail-topbar"

    def test_topbar_wins_over_the_admin_icon_strip(self):
        """The two are different PRESENTATIONS of the same rail, not
        layers — combining a vertical 56px-strip collapse with a horizontal
        56px bar has no coherent rendering, so an instance-wide topbar
        choice is not also collapsed to icon-mode on /admin."""
        assert self._class_attr({"_admin_page": True, "nav_style": "topbar"}) == "rail rail-topbar"

    def test_garbage_nav_style_falls_back_to_the_default(self):
        assert self._class_attr({"_admin_page": False, "nav_style": "sidebar"}) == "rail"

    def test_template_itself_uses_this_exact_condition(self):
        """Pins the real file to the same expression exercised above, so a
        change to one without the other cannot go unnoticed."""
        src = RAIL_TEMPLATE.read_text()
        assert "{% if nav_style == 'topbar' %} rail-topbar{% endif %}" in src or (
            '{% if nav_style == "topbar" %} rail-topbar{% endif %}' in src
        )


class TestNoTopbarHistoryPopover:
    """The history popover is gone, and must not come back by accident.

    It was built for the bar, then `#nav-chats` moved into the "…" menu and
    the module bailed on that condition on every page — a popover that could
    never open, whose tests all passed because they only checked the file
    existed and contained the right words. Existence-only tests guarding an
    unreachable feature are the failure this pins. In the bar, "Chats" is a
    plain link to /chats; the column rail keeps its inline history.
    """

    def test_the_dead_module_stays_deleted(self):
        assert not (ROOT / "app/web/static/js/rail_topbar_history.js").exists(), (
            "rail_topbar_history.js is back — it could never run once #nav-chats "
            "lived inside the overflow menu; delete it or make it reachable"
        )
        assert "rail_topbar_history" not in RAIL_TEMPLATE.read_text()

    def test_history_is_hidden_in_the_bar_not_floated(self):
        selectors = _topbar_selectors(RAIL_CSS.read_text())
        history = [sel for sel in selectors if ".rail-history" in sel]
        assert history, ".rail-history has no topbar placement at all"
        assert not any("is-open" in sel for sel in history), (
            "a `.rail-history.is-open` reveal rule is back with nothing to set it"
        )


class TestTopbarUsesOnlyDesignSystemTokens:
    """Binding standard for all rail UI: `--ds-*` tokens, no raw hex, so the
    third presentation works under every theme (paper/blue/navy/dark) same
    as the other two already do."""

    def test_no_raw_hex_colors_in_the_topbar_rules(self):
        css = RAIL_CSS.read_text()
        for sel, body in _rule_pairs(css):
            if "rail-topbar" not in sel:
                continue
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body), (
                f"raw hex color in a topbar rule ({sel.strip()!r}) — use a --ds-* token"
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

    def test_every_control_is_placed_or_hidden(self):
        controls = _extract_controls(RAIL_TEMPLATE.read_text())
        assert controls, "the control extractor found nothing — it is broken, not the rail"

        css = RAIL_CSS.read_text()
        selectors, hidden = _topbar_selectors(css), _hidden_in_topbar(css)
        assert hidden, "no topbar rule hides anything — the hidden-ancestor half would pass vacuously"

        missing = [
            repr(c) for c, anc in controls if not _control_is_placed(c, anc, selectors, hidden)
        ]
        assert not missing, (
            "these controls render inside the 56px bar with no topbar rule of "
            "their own and no hidden ancestor — the `.rail-toggle` defect, "
            "which is a live control that does nothing:\n" + "\n".join(f"  {m}" for m in missing)
        )

    def test_the_nested_checker_can_fail(self):
        """The zone sweep's own can-fail proof injects a TOP-LEVEL zone, so it
        proves nothing about descending. Inject a control nested inside a zone
        that is itself placed, and confirm it is still reported."""
        injected = RAIL_TEMPLATE.read_text().replace(
            '<div class="rail-logo-row">',
            '<div class="rail-logo-row"><button class="rail-never-styled-control-xyz"></button>',
            1,
        )
        controls = _extract_controls(injected)
        planted = next((c for c, _ in controls if "rail-never-styled-control-xyz" in c.classes), None)
        assert planted is not None, "injection did not produce a detectable control"

        css = RAIL_CSS.read_text()
        selectors, hidden = _topbar_selectors(css), _hidden_in_topbar(css)
        ancestors = next(anc for c, anc in controls if c is planted)
        assert not _control_is_placed(planted, ancestors, selectors, hidden), (
            "an invented, never-styled control nested in a placed zone was "
            "reported as placed — the sweep still does not descend"
        )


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
            ("app/web/templates/library.html", r"\.lib-band \{[^}]*top:\s*var\(--app-header-height"),
            ("app/web/templates/library.html", r"\.lib-table thead th \{[^}]*top:\s*calc\(var\(--app-header-height"),
            ("app/web/static/css/admin-nav.css", r"--admin-nav-top:\s*calc\(var\(--app-header-height"),
        ],
    )
    def test_flagged_sticky_sites_read_the_variable(self, path, needle):
        assert re.search(needle, (ROOT / path).read_text()), f"{path} no longer offsets off --app-header-height"


class TestStoredCollapseCannotReachTheBar:
    """`rail-icon-mode` squeezes a COLUMN to a strip; layered on the bar it
    hid the labels and the search box. A preference saved under the column
    presentation is neither restored nor toggled while the bar is up."""

    def test_bootstrap_bails_and_strips_stale_classes(self):
        src = RAIL_TEMPLATE.read_text()
        boot = src[src.index("var KEY = 'agnes.rail.collapsed.'") - 900 : src.index("var KEY = 'agnes.rail.collapsed.'")]
        assert "classList.contains('rail-topbar')" in boot, "bootstrap restores a stored collapse in topbar mode"
        assert "classList.remove('rail-icon-mode', 'rail-strip-only', 'rail-no-peek')" in boot
        assert boot.index("classList.contains('rail-topbar')") < len(boot), "guard must run before the stored read"

    def test_toggle_module_bails_in_topbar(self):
        js = (ROOT / "app/web/static/js/rail_toggle.js").read_text()
        guard = js.index('classList.contains("rail-topbar")')
        wiring = js.index('const KEY = "agnes.rail.collapsed."')
        assert guard < wiring, "rail_toggle.js wires the collapse (and Cmd+\\) before checking for the bar"


class TestAdminSetupChainStaysReachableInTheBar:
    """The admin setup chain (`.rail-getstarted.rail-setupchain`) is the only
    surface carrying setup progress on admin pages. It shares the analyst
    ring's anatomy — toggle + ring, steps inside the `.rail-getstarted-panel`
    popover — so the bar shows it as a ring like the other; hiding the whole
    card made the progress vanish (Devin Review on #2524)."""

    def test_setupchain_is_not_hidden_by_a_topbar_rule(self):
        hidden = _hidden_in_topbar(RAIL_CSS.read_text())
        offenders = [sel for sel in hidden if re.search(r"\.rail-setupchain(?![\w-])", sel)]
        assert not offenders, f"the setup chain launcher is hidden in the bar again: {offenders}"

    def test_its_panel_opens_below_the_bar(self):
        block = _topbar_block_src()
        panel = [b for sel, b in _rule_pairs(block) if ".rail-getstarted-panel" in sel]
        assert panel, "no topbar rule for .rail-getstarted-panel"
        assert any(re.search(r"bottom\s*:\s*auto", b) and re.search(r"top\s*:\s*calc\(100%", b) for b in panel), (
            "the popover still anchors upward, off the foot of a column"
        )
        # The base rule spans the panel across its container; in the bar that
        # container is the ~60px launcher, which rendered the steps as a
        # syllable-wrapped sliver. The bar must give the panel its own width.
        assert any(re.search(r"width\s*:\s*\d{3}px", b) and re.search(r"left\s*:\s*auto", b) for b in panel), (
            "the panel has no width of its own in the bar and collapses to the launcher's"
        )

    def test_setup_chain_shares_the_launcher_anatomy(self):
        src = RAIL_TEMPLATE.read_text()
        chain = src[src.index('id="railSetupChain"') : src.index('id="rail-setupchain-panel"')]
        assert "rail-getstarted-ring" in chain, "the chain's toggle has no ring — the bar would show an empty button"
