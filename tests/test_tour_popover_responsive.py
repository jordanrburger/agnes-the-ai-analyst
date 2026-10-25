"""Static-source guards for the coach-mark tour popover's positioning and
responsive layout.

The tour engine is pure client-side (no headless browser in CI), so these
assert the source contract the way test_chat_surface_badge.py and
test_design_system_contract.py do.

Three defects, one root cause each:

1. Positioning read the anchor's PRE-scroll bounding rect because
   `requestAnimationFrame` (~16ms) fired long before a `behavior: 'smooth'`
   `scrollIntoView` (~300-500ms) had settled — the popover landed wherever the
   anchor used to be and was never corrected.
2. There was no vertical viewport clamp (only horizontal), so a card taller
   than the space on either side of its anchor got pinned to the very top of
   the screen and spilled past the fold with nothing to scroll it.
3. `tour.css` had no width breakpoints at all — every dimension was a desktop
   constant, and the final step's button stacking applied unconditionally at
   every width despite a comment claiming otherwise.
"""

import re
from pathlib import Path

TOUR_JS = Path("app/web/static/js/tour.js")
TOUR_CSS = Path("app/web/static/css/tour.css")
DESKTOP_MIN_PX = 1025


def _js() -> str:
    return TOUR_JS.read_text(encoding="utf-8")


def _css() -> str:
    return TOUR_CSS.read_text(encoding="utf-8")


# --- Stale-rect positioning ------------------------------------------------


def test_scroll_into_view_no_longer_positions_on_the_next_frame_only():
    """The old bug: scrollIntoView(smooth) + a single requestAnimationFrame.
    Positioning must instead wait for the anchor's rect to stop moving."""
    js = _js()
    assert "_waitForScrollSettle" in js
    assert "getBoundingClientRect()" in js
    # A settle timeout must exist so a scroll that never stabilizes can't hang
    # the tour forever.
    assert "SCROLL_SETTLE_TIMEOUT_MS" in js


# --- Vertical containment ----------------------------------------------


def test_popover_has_a_vertical_viewport_clamp():
    """CSS counterpart to the horizontal `calc(100vw - 24px)` clamp — without
    it a tall card has nothing stopping it from spilling past the fold."""
    css = _css()
    assert "max-height: calc(100dvh - 24px)" in css


def test_popover_body_scrolls_independently_of_header_and_footer():
    css = _css()
    body_block = css.split(".tour-popover-body {", 1)[1].split("}", 1)[0]
    assert "overflow-y: auto" in body_block


def test_a_card_that_fits_neither_side_takes_the_roomier_one_and_caps_itself():
    """Centering used to be the fallback whenever the card fit on neither side
    of its anchor — which lays it straight OVER the thing the step points at.
    Fatal for the composer step, where the anchor is what the user is being
    asked to type into. The card now takes the side with more room and caps
    itself to it (the body scrolls, so nothing is unreachable)."""
    js = _js()
    assert "spaceBelow" in js and "spaceAbove" in js
    assert "Math.max(spaceBelow, spaceAbove)" in js
    assert "popover.style.maxHeight = `${roomier}px`" in js
    # And the cap comes off before the next measurement, or a reflow into a
    # roomier spot would keep the old constrained height forever.
    assert "popover.style.maxHeight = '';" in js


def test_centering_survives_as_the_last_resort_only():
    """When not even a readable card fits beside the anchor, centering is still
    the honest layout — pinning to the viewport top reads as broken."""
    js = _js()
    assert "MIN_POPOVER_HEIGHT" in js
    assert "roomier < MIN_POPOVER_HEIGHT" in js
    assert "_positionPopover(popover, anchor, true)" in js


# --- Compact breakpoint --------------------------------------------------


def _rules_with_ancestors(css: str) -> list[tuple[str, str, list[str]]]:
    rules, stack, start = [], [], 0
    for i, ch in enumerate(css):
        if ch == "{":
            stack.append((" ".join(css[start:i].split()), i + 1))
            start = i + 1
        elif ch == "}":
            if stack:
                prelude, opened = stack.pop()
                if not prelude.startswith("@"):
                    rules.append((prelude, css[opened:i], [p for p, _ in stack]))
            start = i + 1
        elif ch == ";":
            start = i + 1
    return rules


def _width_limited(prelude: str) -> bool:
    media = re.match(r"@media\b\s*(.*)", prelude, flags=re.IGNORECASE | re.DOTALL)
    condition = media.group(1).lower() if media else ""
    return (
        media is not None
        and not re.search(r"\b(or|not)\b", condition)
        and all(
            (bound := re.search(r"max-width\s*:\s*(\d+(?:\.\d+)?)px", alternative))
            and float(bound.group(1)) < DESKTOP_MIN_PX
            for alternative in condition.split(",")
        )
    )


def test_final_step_stacking_is_scoped_to_the_compact_breakpoint():
    """Regression guard: `.tour-popover--final .tour-actions { flex-direction:
    column }` used to apply unconditionally, so the final step's buttons
    stacked full-width even on a 1440px screen."""
    css = re.sub(r"/\*.*?\*/", "", _css(), flags=re.DOTALL)
    targets = {".tour-actions", ".tour-popover--final .tour-actions"}
    stacking = [
        ancestors
        for prelude, body, ancestors in _rules_with_ancestors(css)
        if targets & {" ".join(selector.split()) for selector in prelude.split(",")}
        and re.search(r"(?<![\w-])flex-direction\s*:\s*column\b", body, flags=re.IGNORECASE)
    ]
    assert stacking
    assert all(any(_width_limited(a) for a in ancestors) for ancestors in stacking), (
        "final-step button stacking must live inside the compact media query, not apply at every width"
    )
