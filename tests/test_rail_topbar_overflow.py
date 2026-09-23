"""The topbar's overflow menu ("…"): two rows tuck behind a trigger.

The pre-redesign topnav's set was Dashboard · Marketplace · Data Packages ·
Library · Memory · Studio — no Chats, no Agents. Comparing that against the
topbar mode's current row (New chat · Chats · Library · Marketplace · Data
Packages · Memory · Agents · Admin) is what motivated this: Chats
(``#nav-chats``) and Agents (``#nav-agents``) tuck behind a "…" trigger
instead of sitting in the main row. This is TOPBAR-ONLY and STATIC (the two
named rows always move, never a priority-plus list that reacts to available
width), and it must not touch the column rail at all — that presentation
has vertical room for every destination already.

``#nav-chats`` and ``#nav-agents`` are the SAME elements the rail already
renders in ``.rail-nav-top`` / ``.rail-nav-bottom`` — rail.css only hides
them from the topbar's main row and floats them near the trigger; there is
no second ``<a>`` anywhere, which this file also pins directly (one
``href="/chats"``, one ``href="/agents"`` in the whole template).
"""

import re
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
RAIL_TEMPLATE = ROOT / "app/web/templates/_app_rail.html"
RAIL_CSS = ROOT / "app/web/static/css/rail.css"
RAIL_JS = ROOT / "app/web/static/js/rail_topbar_overflow.js"


def _rule_pairs(css_src: str) -> list[tuple[str, str]]:
    """(selector_text, body_text) for every leaf CSS rule, mirroring the
    helper in tests/test_rail_topbar_mode.py — reimplemented locally so this
    file stays self-contained rather than reaching into another test
    module's internals."""
    no_comments = re.sub(r"/\*.*?\*/", "", css_src, flags=re.DOTALL)
    return re.findall(r"([^{}]+)\{([^{}]*)\}", no_comments)


def _span_from_brace(css_src: str, brace_start: int) -> str:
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


def _topbar_block(css_src: str) -> str:
    """Text of the (first) `@media (min-width: 1025px) { ... }` block that
    follows the "Third rail presentation" section header — the one holding
    every `.rail-topbar` rule."""
    idx = css_src.index("Third rail presentation")
    start = css_src.index("@media (min-width: 1025px)", idx)
    brace_start = css_src.index("{", start)
    return _span_from_brace(css_src, brace_start)


class TestOverflowTriggerMarkup:
    """The "…" trigger: a real, accessible button, not emoji or literal dots."""

    def _button_tag(self, html: str) -> str:
        m = re.search(r'<button[^>]*id="rail-overflow-toggle"[^>]*>', html)
        assert m, 'expected a <button id="rail-overflow-toggle"> in _app_rail.html'
        return m.group(0)

    def _button_element(self, html: str) -> str:
        m = re.search(r'<button[^>]*id="rail-overflow-toggle".*?</button>', html, re.DOTALL)
        assert m
        return m.group(0)

    def test_trigger_is_a_real_button(self):
        html = RAIL_TEMPLATE.read_text()
        tag = re.search(r'<(\w+)[^>]*id="rail-overflow-toggle"', html)
        assert tag.group(1) == "button", "must be Tab-reachable without an explicit tabindex"
        assert 'tabindex="-1"' not in self._button_tag(html)
        assert "disabled" not in self._button_tag(html)

    def test_trigger_has_accessible_name_and_aria_expanded(self):
        tag = self._button_tag(RAIL_TEMPLATE.read_text())
        assert re.search(r'aria-label="[^"]+"', tag), "trigger needs an accessible name"
        assert 'aria-expanded="false"' in tag, "starts closed; window.railPopover flips this on open/close"
        # `aria-haspopup` / `aria-controls` are set by rail_topbar_overflow.js
        # at runtime instead — the same division the onboarding cards'
        # already uses for `#nav-chats` (both attributes claim a relationship
        # that only exists once the module has actually wired it), which
        # also keeps a blanket "no aria-haspopup" template guard elsewhere
        # (tests/test_rail_journey_chrome.py, guarding against the RETIRED
        # Admin flyout) from colliding with this unrelated trigger.
        assert "aria-haspopup" not in tag
        assert "aria-controls" not in tag

    def test_trigger_aria_controls_and_haspopup_are_set_by_js(self):
        src = RAIL_JS.read_text()
        assert 'setAttribute("aria-haspopup", "true")' in src
        assert "aria-controls" in src
        assert "nav-chats" in src and "nav-agents" in src

    def test_trigger_glyph_is_svg_not_literal_dots_or_emoji(self):
        button = self._button_element(RAIL_TEMPLATE.read_text())
        visible_text = re.sub(r"<[^>]+>", "", button).strip()
        assert "..." not in visible_text, "literal three periods are banned — use an SVG glyph"
        assert "…" not in visible_text, "even the single-character ellipsis must not be the label text"
        assert "<svg" in button, "expected an inline SVG glyph, matching every other rail icon"

    def test_wrap_element_present(self):
        html = RAIL_TEMPLATE.read_text()
        assert 'class="rail-overflow" id="rail-overflow"' in html or 'id="rail-overflow" class="rail-overflow"' in html


class TestNoDuplicateLinks:
    """Requirement: the menu's items are the SAME <a> elements as today —
    no second copy that would double them in the rail."""

    def test_nav_chats_id_appears_exactly_once(self):
        """`href="/chats"` alone appears twice by design — the pre-existing
        "View all chats" row at the foot of the history list shares the
        destination but is a distinct, id-less anchor with a different job.
        `#nav-chats` — the specific element this menu reveals/hides — is
        the one that must not be duplicated."""
        html = RAIL_TEMPLATE.read_text()
        assert html.count('id="nav-chats"') == 1

    def test_agents_href_appears_exactly_once(self):
        html = RAIL_TEMPLATE.read_text()
        assert html.count('href="/agents"') == 1

    def test_nav_agents_id_is_on_the_existing_agents_row_not_a_new_one(self):
        html = RAIL_TEMPLATE.read_text()
        m = re.search(r'<a\b[^>]*id="nav-agents"[^>]*>', html)
        assert m, 'expected id="nav-agents" on the Agents row'
        assert 'href="/agents"' in m.group(0)
        # And there is exactly one element carrying that id.
        assert html.count('id="nav-agents"') == 1


class TestOnlyTheOverflowSetIsHiddenInTopbar:
    """Every OTHER destination stays in the main row, unconditionally.

    The set is the three rows the pre-redesign topnav never carried:
    Chats, Agents and "Take <brand> to your tools". Named here rather than
    left open-ended so that folding a FOURTH row away — quietly shrinking
    the visible bar — has to be a deliberate edit to this list.
    """

    OVERFLOW = {"nav-chats", "nav-agents", "nav-connect"}

    def _hidden_ids_in_topbar(self) -> set[str]:
        block = _topbar_block(RAIL_CSS.read_text())
        hidden: set[str] = set()
        for sel, body in _rule_pairs(block):
            if "rail-overflow" in sel:
                continue  # the trigger's own hide/reveal, not a destination row
            if re.search(r"display\s*:\s*none", body):
                hidden.update(re.findall(r"#([\w-]+)", sel))
        return hidden

    def test_only_the_overflow_set_is_hidden(self):
        assert self._hidden_ids_in_topbar() <= self.OVERFLOW

    def test_all_of_them_are_actually_hidden_somewhere(self):
        assert self.OVERFLOW <= self._hidden_ids_in_topbar()

    def test_other_destinations_carry_no_display_none_rule(self):
        block = _topbar_block(RAIL_CSS.read_text())
        for row_id in ("new-chat", "nav-artefacts", "nav-marketplace", "nav-data-packages", "nav-memory"):
            for sel, body in _rule_pairs(block):
                if f"#{row_id}" in sel:
                    assert not re.search(r"display\s*:\s*none", body), (
                        f"#{row_id} must stay visible in the topbar's main row"
                    )


class TestTriggerPresentOnlyInTopbarMode:
    """The rail (column, default) presentation must render none of this —
    it already has vertical room for every destination."""

    def test_default_state_is_hidden_outside_any_topbar_rule(self):
        css = RAIL_CSS.read_text()
        # rail.css has an EARLIER, unrelated `@media (min-width: 1025px)`
        # block (the admin icon-strip), so anchor on the topbar section's
        # own heading first and look at the text between it and ITS media
        # block's opening brace — the base rule must exist there, outside
        # the topbar's own media query, or the trigger would be un-hidden
        # at every other width too the moment topbar mode is chosen.
        idx = css.index("Third rail presentation")
        media_start = css.index("@media (min-width: 1025px)", idx)
        before = css[idx:media_start]
        assert re.search(r"\.rail-overflow\s*\{[^}]*display\s*:\s*none", before), (
            "expected a default `display: none` for .rail-overflow outside the topbar block"
        )

    def test_topbar_block_reveals_it(self):
        block = _topbar_block(RAIL_CSS.read_text())
        assert re.search(r"\.rail\.rail-topbar\s+\.rail-overflow\s*\{[^}]*display\s*:\s*flex", block)

    def test_topbar_rules_absent_from_the_mobile_block(self):
        """Same discipline tests/test_rail_topbar_mode.py holds every other
        topbar rule to: nothing here leaks into the ≤1024px wrapping bar."""
        css = RAIL_CSS.read_text()
        start = css.index("@media (max-width: 1024px)")
        brace_start = css.index("{", start)
        mobile = _span_from_brace(css, brace_start)
        assert "rail-overflow" not in mobile

    def test_every_overflow_rule_is_gated_to_the_desktop_media_query(self):
        css = re.sub(r"/\*.*?\*/", "", RAIL_CSS.read_text(), flags=re.DOTALL)
        total = css.count("rail-overflow")
        assert total > 0

        gated = 0
        for m in re.finditer(r"@media \(min-width: 1025px\)[^{]*\{", css):
            brace_start = m.end() - 1
            block = _span_from_brace(css, brace_start)
            gated += block.count("rail-overflow")
        # Every occurrence sits either inside the min-width block (the
        # reveal + float rules) or is the one hand-written default outside
        # it, which is a single occurrence of the bare selector.
        outside = total - gated
        assert outside == 1, (
            f"expected exactly one `.rail-overflow` occurrence outside the min-width block "
            f"(the default `display: none`), found {outside}"
        )


class TestActiveStateSurvivesHiding:
    """Requirement 3: the trigger must show "you are here" for /chats,
    /agents and /how-it-works once the real rows are tucked away — rendered server-side from
    the same `_path` / `_on_agents` checks those rows already use, pinned
    against the REAL template expression so the two cannot drift apart."""

    EXPECTED_EXPR = "{% if _path.startswith('/chats') or _on_agents or _path == '/how-it-works' %} on{% endif %}"

    def test_template_uses_this_exact_expression(self):
        src = RAIL_TEMPLATE.read_text()
        assert self.EXPECTED_EXPR in src, (
            "the trigger's active-state expression in _app_rail.html changed — "
            "update EXPECTED_EXPR here to match, deliberately"
        )

    def _render_class(self, **ctx) -> str:
        env = Environment()
        tmpl = env.from_string("rail-i rail-overflow-toggle" + self.EXPECTED_EXPR)
        return tmpl.render(**ctx)

    def test_active_on_chats(self):
        cls = self._render_class(_path="/chats", _on_agents=False)
        assert "on" in cls.split()

    def test_active_on_chats_subpaths(self):
        cls = self._render_class(_path="/chats/123", _on_agents=False)
        assert "on" in cls.split()

    def test_active_on_agents(self):
        cls = self._render_class(_path="/agents", _on_agents=True)
        assert "on" in cls.split()

    def test_active_on_connect(self):
        """`#nav-connect` ("Take <brand> to your tools", /how-it-works) is the
        third row in the menu; without this the page showed no current
        destination anywhere in the bar (Devin Review on #2524)."""
        cls = self._render_class(_path="/how-it-works", _on_agents=False)
        assert "on" in cls.split()

    def test_not_active_elsewhere(self):
        cls = self._render_class(_path="/library", _on_agents=False)
        assert "on" not in cls.split()


class TestReusesSharedPopoverImplementation:
    """No second click/Escape/outside-click implementation."""

    def test_module_exists(self):
        assert RAIL_JS.exists(), "expected app/web/static/js/rail_topbar_overflow.js"

    def test_self_guards_on_topbar_being_active(self):
        src = RAIL_JS.read_text()
        assert "rail-topbar" in src

    def test_reuses_railpopover_wire(self):
        src = RAIL_JS.read_text()
        assert "railPopover.wire" in src

    def test_does_not_touch_is_closed_directly(self):
        """Same discipline every other consumer of rail_popover.js keeps —
        `.is-closed` is rail_popover.js's own bookkeeping."""
        src = RAIL_JS.read_text()
        assert '"is-closed"' not in src and "'is-closed'" not in src

    def test_wires_the_real_ids(self):
        src = RAIL_JS.read_text()
        for needle in ("rail-overflow-toggle", "rail-overflow", "nav-chats", "nav-agents"):
            assert needle in src

    def test_script_is_loaded_in_the_template(self):
        html = RAIL_TEMPLATE.read_text()
        assert "rail_topbar_overflow.js" in html


class TestNoRawHexInOverflowRules:
    """Same binding standard as the rest of the topbar: --ds-* tokens only."""

    def test_no_raw_hex_colors(self):
        css = RAIL_CSS.read_text()
        for sel, body in _rule_pairs(css):
            if "rail-overflow" not in sel and "nav-chats" not in sel and "nav-agents" not in sel:
                continue
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body), (
                f"raw hex color in an overflow-menu rule ({sel.strip()!r}) — use a --ds-* token"
            )


class TestOverflowIsOnePanel:
    """The rows live in ONE menu box, and are moved there rather than copied.

    The first implementation floated each row separately, positioned from the
    trigger's rectangle per open — functional, but it read as three loose
    cards rather than a menu, and three coordinates can drift apart where one
    cannot.
    """

    def test_template_ships_an_empty_panel(self):
        html = RAIL_TEMPLATE.read_text()
        assert 'id="rail-overflow-panel"' in html, "no panel container in the template"
        panel = html[html.index('id="rail-overflow-panel"') :]
        panel = panel[: panel.index("</div>")]
        for row_id in ("nav-chats", "nav-agents", "nav-connect"):
            assert row_id not in panel, (
                f"#{row_id} is written inside the panel markup — the rows are MOVED "
                "into it by the script, and a second copy here would render the "
                "destination twice in the column rail"
            )

    def test_script_moves_the_rows_into_the_panel(self):
        js = (ROOT / "app/web/static/js/rail_topbar_overflow.js").read_text()
        assert "panel.appendChild" in js, "the module never moves a row into the panel"
        assert "cloneNode" not in js, (
            "the rows must be moved, not cloned — a clone duplicates the id and "
            "silently breaks every other module that looks one up"
        )

    def test_panel_is_hidden_until_open(self):
        block = _topbar_block(RAIL_CSS.read_text())
        closed = [
            body
            for sel, body in _rule_pairs(block)
            if "rail-overflow-panel" in sel and "is-open" not in sel and "#nav-" not in sel
        ]
        assert closed, "no resting rule for the panel"
        assert any(re.search(r"display\s*:\s*none", b) for b in closed), (
            "the panel has no closed state — it would sit open under the bar"
        )
        opened = [body for sel, body in _rule_pairs(block) if "rail-overflow-panel" in sel and "is-open" in sel]
        assert opened and any(re.search(r"display\s*:\s*flex", b) for b in opened), (
            "nothing reveals the panel when the trigger is open"
        )

    def test_the_bar_does_not_clip_its_panels(self):
        """`.rail.rail-topbar` must not be `overflow: hidden`.

        It was, and three absolutely-positioned descendants that open BELOW
        the bar — the search results, the onboarding panel, the profile
        menu — were clipped out of sight while every existence test passed
        (Devin Review on #2524). The first version of THIS test pinned the
        clipping as a premise and demanded the "…" panel escape it with
        `position: fixed`; that treated the defect as a constraint. The
        invariant now is the other way round.
        """
        block = _topbar_block(RAIL_CSS.read_text())
        bar = [body for sel, body in _rule_pairs(block) if sel.strip().endswith(".rail.rail-topbar")]
        assert bar, "no `.rail.rail-topbar` rule in the topbar block"
        for body in bar:
            assert not re.search(r"overflow(?:-x|-y)?\s*:\s*(hidden|clip)", body), (
                "the bar clips its overflow again — the search results, the onboarding "
                "panel and the profile menu open below it and would vanish"
            )
