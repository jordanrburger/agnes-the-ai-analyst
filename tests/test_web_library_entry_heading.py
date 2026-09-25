"""``/library``'s h1 + subtitle reflect a REAL entry filter (`?scope=mine`,
`?scope=available`, the older `?stack=in_stack`), so a caller who followed
one of the retired Marketplace/Catalog/My-Stack redirects does not read a
header that just says "Library" and conclude they landed on the wrong page.

`?section=<key>` (the retired Corporate Memory redirect etc.) is
deliberately NOT covered: reading `app/web/router.py` and the page's own
inline JS shows it only opens and scrolls to one band — every other row
stays on screen — so it is not a filter and the heading must not claim it
is one (see the header's own comment in library.html).
"""

from __future__ import annotations

import pytest

from app.web.vocabulary import HAS


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """Same fixture test_web_library.py uses: this exercises the rail
    redesign's unified /library."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _get(seeded_app, query: str = ""):
    return seeded_app["client"].get(f"/library{query}", headers=_auth(seeded_app["admin_token"]))


def test_library_no_filter_heading_is_unchanged(seeded_app):
    """No recognized entry filter: the header must not change AT ALL."""
    r = _get(seeded_app)
    assert r.status_code == 200
    assert '<h1 class="page-title">Library</h1>' in r.text
    assert "Everything here is what your agents can draw on. Your admin decides" in r.text
    # None of the filtered-arrival copy leaked in on the plain page.
    assert f">{HAS}<" not in r.text
    assert "a filtered view of Library, not a separate page" not in r.text


def test_library_scope_available_heading_reflects_filter(seeded_app):
    """`?scope=available` is a REAL filter (the "Not added yet" availability
    facet), verified live — see the task's own note. The heading names what
    the view shows and says plainly this is a Library slice."""
    r = _get(seeded_app, "?scope=available")
    assert r.status_code == 200
    assert '<h1 class="page-title">Not added yet</h1>' in r.text
    # The lede no longer describes the page's own implementation ("a filtered
    # view of Library, not a separate page"). That sentence answered an
    # internal design argument, not a reader's question, and on an instance
    # that had just lost its Marketplace page it read as an apology. What the
    # lede must still do — and what this asserts — is describe THIS view and
    # not the whole Library.
    assert "a filtered view of Library" not in r.text
    assert "your agents can't use yet" in r.text
    # The default, whole-Library sentence must be gone, not merely appended
    # to — leaving it would claim the filtered view IS the whole Library.
    assert "Everything here is what your agents can draw on" not in r.text


def test_library_scope_mine_heading_reflects_filter(seeded_app):
    """`?scope=mine` presses the same "In stack only" toggle `?stack=in_stack`
    does (see library.html's SCOPE handling) — a real filter, not a no-op."""
    r = _get(seeded_app, "?scope=mine")
    assert r.status_code == 200
    assert f'<h1 class="page-title">{HAS}</h1>' in r.text
    assert "a filtered view of Library" not in r.text  # see scope=available above
    assert "What your agents can already use" in r.text
    assert "Everything here is what your agents can draw on" not in r.text


def test_library_stack_in_stack_heading_matches_scope_mine(seeded_app):
    """`?stack=in_stack` is the older spelling of the same "In stack only"
    press `?scope=mine` triggers (identical resulting view), so it earns the
    identical heading — not a distinct, unverifiable one."""
    r = _get(seeded_app, "?stack=in_stack")
    assert r.status_code == 200
    assert f'<h1 class="page-title">{HAS}</h1>' in r.text
    assert "a filtered view of Library" not in r.text  # see scope=available above


def test_library_scope_wins_over_stack_only_when_both_present(seeded_app):
    """Mirrors the page's own JS precedence (`?scope=` pressed before the
    STACK_ONLY branch, "so an old ?stack=in_stack link cannot fight a newer
    ?scope= one"): the heading must follow the same precedence."""
    r = _get(seeded_app, "?scope=available&stack=in_stack")
    assert r.status_code == 200
    assert '<h1 class="page-title">Not added yet</h1>' in r.text
    assert f'<h1 class="page-title">{HAS}</h1>' not in r.text


def test_library_unknown_scope_value_does_not_change_heading(seeded_app):
    """An unrecognized `?scope=` value must not break the heading nor make it
    lie about a filter that (per the router's own validation) never fires."""
    r = _get(seeded_app, "?scope=bogus")
    assert r.status_code == 200
    assert '<h1 class="page-title">Library</h1>' in r.text
    assert "Everything here is what your agents can draw on. Your admin decides" in r.text


def test_library_section_param_does_not_change_heading(seeded_app):
    """`?section=memory_domain` must not change the HEADING.

    It selects a tab, so it does narrow what is on screen — but only to a
    tab, which still holds several kinds. Heading the page "Memory" over a
    list that also carries Files, Recipes and Data apps would claim a
    narrowing that never happened, which is exactly the lie rule 3 forbids.

    The reader's real complaint — arriving with nothing confirming they got
    where they clicked — is answered one line up, by the `.page-eyebrow`
    (tests/test_web_library_entry_signposting.py), not by the h1."""
    r = _get(seeded_app, "?section=memory_domain")
    assert r.status_code == 200
    assert '<h1 class="page-title">Library</h1>' in r.text
    assert "Everything here is what your agents can draw on. Your admin decides" in r.text


def test_library_unknown_section_value_does_not_change_heading(seeded_app):
    """An unrecognized `?section=` value is rejected server-side (validated
    against `_SECTION_LABELS`) and must not perturb the heading either."""
    r = _get(seeded_app, "?section=not_a_real_section")
    assert r.status_code == 200
    assert '<h1 class="page-title">Library</h1>' in r.text
