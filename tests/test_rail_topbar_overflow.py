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
no second ``<a>`` anywhere. Which rows light the trigger is
``web/src/chrome/railActive.test.ts``.
"""

import re
from pathlib import Path

pytestmark = pytest.mark.usefixtures("server_rail")

ROOT = Path(__file__).resolve().parents[1]
RAIL_CSS = ROOT / "app/web/static/css/rail.css"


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


class TestTriggerPresentOnlyInTopbarMode:
    """The rail (column, default) presentation must render none of this —
    it already has vertical room for every destination."""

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


class TestOverflowIsOnePanel:
    """The rows live in ONE menu box, and are moved there rather than copied.

    The first implementation floated each row separately, positioned from the
    trigger's rectangle per open — functional, but it read as three loose
    cards rather than a menu, and three coordinates can drift apart where one
    cannot.
    """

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
