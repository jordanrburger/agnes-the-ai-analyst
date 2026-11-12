"""Static-source guards for the rail's onboarding ("Finish setup") popover
close behavior
(#1037) and the journey panel head / mobile nav collapse (#1039).

No headless browser in CI — these assert the source contract the way
test_chat_surface_badge.py and test_design_system_contract.py do.

Three defects:

1. "×", click-away, and Escape all correctly manipulate `.is-open` in JS, but
   `.rail-getstarted-panel` is ALSO revealed by CSS `:hover` / `:focus-within`
   — which outrank the removal of `.is-open` by specificity, so closing had
   no visible effect while the cursor was still over the launcher (exactly
   the moment a close action fires) or while the toggle button itself held
   focus (it's a descendant, so `:focus-within` stays true).
2. `.cloud-chat-journey-head` was a non-wrapping row; once the "Complete ✓"
   badge appeared it overflowed, and the panel's `overflow-y: auto` clipped
   the ↻ / × buttons past the edge. They were also 20x20px, under the 44px
   touch-target minimum.
3. Below 1024px the rail becomes a wrapping top bar with no way to collapse
   it — the nav zones + recents + Admin stayed permanently on screen.
"""

import re
from pathlib import Path

RAIL_CSS = Path("app/web/static/css/rail.css")
RAIL_HISTORY_JS = Path("app/web/static/js/rail_history.js")
# The popover's open/close behaviour used to live inline in rail_history.js,
# bound by id to the analyst onboarding card. It moved here when the admin setup
# chain — the rail's SECOND `.rail-getstarted` card, with its own ids — turned
# out to be getting none of it: previewable on hover, never openable, pinned or
# collapsible. Defect 1 below is unchanged and still guarded; only the file that
# owns it moved, and both cards now call it.
RAIL_POPOVER_JS = Path("app/web/static/js/rail_popover.js")
ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
RAIL_TEMPLATE = Path("app/web/templates/_app_rail.html")


def _rail_css() -> str:
    return RAIL_CSS.read_text(encoding="utf-8")


def _rail_popover_js() -> str:
    return RAIL_POPOVER_JS.read_text(encoding="utf-8")


def _rail_history_js() -> str:
    return RAIL_HISTORY_JS.read_text(encoding="utf-8")


def _onboarding_js() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


def _strip_js_comments(js: str) -> str:
    """Drop `//` and `/* */` comments so an assertion can target CODE only.

    Needed by any guard phrased as "this identifier must not appear": the file
    that removed a thing usually names it in the comment explaining why, and a
    guard that forbids that forces the code to be undocumented. Not a full
    tokenizer — it does not know about `//` inside a string literal — which is
    fine for the rail scripts and would only ever over-strip, never under-strip.
    """
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", js, flags=re.MULTILINE)


def _rail_template() -> str:
    return RAIL_TEMPLATE.read_text(encoding="utf-8")


# --- #1037: Get started popover close --------------------------------------


def test_is_closed_override_beats_hover_and_focus_within():
    css = _rail_css()
    assert ".rail-getstarted.is-closed .rail-getstarted-panel" in css
    block = css.split(".rail-getstarted.is-closed .rail-getstarted-panel {", 1)[1].split("}", 1)[0]
    assert "display: none !important" in block


# --- #1039: journey head overflow + touch targets --------------------------


# --- Merged #1040: rail cannot collapse below 1024px -------------------------


def test_collapse_toggle_is_inert_above_the_breakpoint():
    """Hidden by default (unscoped) so the column layout is unaffected;
    only shown inside the ≤1024px media query."""
    css = _rail_css()
    unscoped = css.split("@media (max-width: 1024px)", 1)[0]
    scoped = css.split("@media (max-width: 1024px)", 1)[1]
    base_block = unscoped.split('html[data-ui-layout="rail"] .rail-collapse-toggle {', 1)[1].split("}", 1)[0]
    assert "display: none" in base_block
    assert 'html[data-ui-layout="rail"] .rail-collapse-toggle {' in scoped


def test_collapsible_wrapper_is_transparent_above_the_breakpoint():
    """Nesting nav/history/admin one level deeper must not change the
    default (unscoped) column layout — this needs to reproduce .rail's own
    flex/gap/growth exactly, or spacing and the Chats-list scroll region
    both shift for every existing topnav-unaffected, rail-enabled instance."""
    css = _rail_css()
    unscoped = css.split("@media (max-width: 1024px)", 1)[0]
    block = unscoped.split('html[data-ui-layout="rail"] .rail-collapsible {', 1)[1].split("}", 1)[0]
    assert "display: flex" in block
    assert "flex-direction: column" in block
    assert "gap: 2px" in block
    assert "flex: 1 1 auto" in block
    assert "min-height: 0" in block
    # Must NOT set overflow — the Studio hover flyout (rail-nav,
    # position:absolute) needs to keep escaping through this wrapper exactly
    # as it did through .rail directly.
    assert "overflow" not in block


# --- "Start over onboarding" (profile menu) ---------------------------------


def test_every_chrome_context_builder_supplies_the_brand_the_rail_renders():
    """`_app_rail.html` says "How {{ instance_brand_short }} works", and
    `base_ds.html` includes that partial on EVERY page — so the key has to come
    from whichever context builder the page used, not just the rich one.

    `instance_brand_short` is not a Jinja global (it is re-read per request so
    an admin renaming the instance takes effect without a restart), which makes
    this the same context-gap class as the `can_chat` omission that once dropped
    the chat entry on /admin/studio. A page built by a builder that forgets the
    key renders "How  works" — a hole in the middle of a sentence, with nothing
    raising. Cheaper to pin than to re-audit every route.

    Since #996 `_chrome_ctx` is the single owner of every chrome-level key and
    `_build_context` composes it, rather than hand-copying the key into its own
    source — so the static-source half of this check only makes sense against
    `_chrome_ctx`; `_build_context` is verified dynamically (a real request
    must carry the value through the composition), which is a stronger
    guarantee than a source-substring match.
    """
    import inspect
    from types import SimpleNamespace as _NS

    from starlette.requests import Request

    from app.web import router as _router

    assert '"instance_brand_short"' in inspect.getsource(_router._chrome_ctx), (
        "_chrome_ctx must supply instance_brand_short — the rail renders it on every page"
    )

    app = _NS(state=_NS(chat_config=_NS(enabled=False)))
    scope = {
        "type": "http",
        "app": app,
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": [],
        "server": ("test", 80),
        "scheme": "http",
        "client": ("1.2.3.4", 9),
    }
    request = Request(scope)
    ctx = _router._build_context(request)
    assert ctx.get("instance_brand_short"), "_build_context must carry instance_brand_short through from _chrome_ctx"


def _rail_css_rules() -> list[str]:
    """The stylesheet split into rules, comments stripped FIRST.

    Stripping first matters: several of these selectors are quoted inside the
    explanatory comments beside them, and a split that runs before the strip
    would happily match a rule that exists only in prose.
    """
    import re
    from pathlib import Path

    css = Path("app/web/static/css/rail.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [r.strip() for r in css.split("}") if r.strip()]


def test_focusing_the_home_link_does_not_hide_it():
    """The logo row's `:focus-within` hides the orb so the collapse toggle can
    take the 56px slot. That matched when the focused element WAS the orb, so
    tabbing to Home hid Home — focus left on something invisible and
    unclickable, and the next visible control only reachable by tabbing past it
    (Devin Review on #2074).
    """
    hiders = [r for r in _rail_css_rules() if ".rail-logo-row:focus-within .rail-logo" in r and "opacity: 0" in r]
    assert hiders, "expected the orb-gives-way-to-toggle rule to still exist"
    for rule in hiders:
        assert ".rail-logo:not(:focus-within)" in rule, (
            "the orb must give way when focus is elsewhere in the row, never when the keyboard is on the orb itself"
        )
