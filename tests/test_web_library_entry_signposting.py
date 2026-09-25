"""The Library's three entry points have to say where the reader landed.

Marketplace, Data Packages and Memory are one page reached with three query
strings, and the page answered all three the same way: it opened on the
Knowledge tab and headed itself "Library".

Two consequences, both observed on a live instance:

  * ``?scope=available`` (the Marketplace entry) opened on Knowledge while
    every addable item sat in Capabilities, so the front door of the product
    rendered "Nothing matches these filters — 0 of 68 items" on an instance
    holding 21 addable plugins.
  * ``?section=data_package`` and ``?section=memory_domain`` kept the generic
    "Library" heading, so clicking one name arrived somewhere called
    something else, with the chrome of the page before it.

These guard the fix for both, plus the lede copy that used to explain the
page's own implementation to the reader.
"""

from __future__ import annotations

import re

import pytest


def _get(seeded_app, path: str):
    return seeded_app["client"].get(path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})


def _active_tab(html: str) -> str | None:
    """Which segment the server rendered as pressed."""
    m = re.search(r'class="fbar-seg__btn is-active"[^>]*data-own="([a-z]+)"', html)
    return m.group(1) if m else None


def _heading(html: str) -> str:
    m = re.search(r'<h1[^>]*class="page-title"[^>]*>([^<]*)', html)
    return m.group(1).strip() if m else ""


# ── The Marketplace entry opens where the items are ──────────────────────


def test_available_scope_opens_on_the_tab_holding_addable_items(seeded_app):
    """``?scope=available`` must not land on an empty tab.

    The entry filter is "not added yet"; the tab that holds nothing addable
    cannot answer it. Landing there made the product's front door read as
    "there is nothing here" while the other tab held every plugin.
    """
    r = _get(seeded_app, "/library?scope=available")
    assert r.status_code == 200
    html = r.text
    tab = _active_tab(html)
    assert tab in ("knowledge", "capabilities")

    # Whichever tab opened, it must be one that has something the entry
    # filter can act on — unless neither does, in which case the choice is
    # arbitrary and the default stands.
    counts = {m.group(1): int(m.group(2)) for m in re.finditer(r'data-seg-count="([a-z]+)">(\d+)<', html)}
    other = "capabilities" if tab == "knowledge" else "knowledge"
    if counts.get(other, 0) and not counts.get(tab, 0):
        pytest.fail(
            f"opened on '{tab}' with 0 items while '{other}' holds {counts[other]} — this is the empty-front-door bug"
        )


def test_explicit_tab_still_wins_over_the_fallback(seeded_app):
    """An explicit ``?tab=`` is the caller's choice and outranks the rescue."""
    r = _get(seeded_app, "/library?scope=available&tab=knowledge")
    assert r.status_code == 200
    assert _active_tab(r.text) == "knowledge"


# ── Each entry names itself ──────────────────────────────────────────────


def _eyebrow(html: str) -> str:
    m = re.search(r'<p[^>]*class="page-eyebrow"[^>]*>([^<]*)', html)
    return m.group(1).strip() if m else ""


@pytest.mark.parametrize(
    "section,name",
    [
        ("data_package", "Data packages"),
        ("memory_domain", "Memory"),
        # The two keys where the template's own copy of the vocabulary had
        # drifted from the band it opens, before the name was resolved from
        # `_SECTION_LABELS`: these expectations are the BAND headings, so a
        # future edit to one without the other fails here.
        ("files", "Artifacts"),
        ("data_app", "Apps"),
    ],
)
def test_section_entry_names_where_the_reader_landed(seeded_app, section, name):
    """Clicking one name must confirm the reader got to that place.

    The h1 deliberately stays "Library" — ``?section=`` selects a tab but does
    not filter within it, so heading the page "Data packages" over a list that
    also holds Files and Memory would claim a narrowing that never happened
    (the rule tests/test_web_library_entry_heading.py enforces). The
    confirmation the reader was missing is the eyebrow above it.
    """
    r = _get(seeded_app, f"/library?section={section}")
    assert r.status_code == 200
    assert _heading(r.text) == "Library", "the h1 must not over-claim a filter"
    assert _eyebrow(r.text) == name, (
        f"?section={section} gives the reader nothing that confirms they are "
        f"where they meant to be"
    )


def test_plain_library_has_no_eyebrow(seeded_app):
    """Nothing was clicked to get here, so there is nothing to confirm."""
    r = _get(seeded_app, "/library")
    assert r.status_code == 200
    assert _eyebrow(r.text) == ""


def test_unknown_section_is_never_echoed_back(seeded_app):
    """Caller text must not reach the page as a heading.

    The eyebrow is keyed off a server-validated section name, so an
    unrecognised value renders no eyebrow at all rather than echoing what the
    caller sent. Asserted on a marker that appears nowhere else in the page,
    so the check cannot pass by accident.
    """
    r = _get(seeded_app, "/library?section=zzsentinel_not_a_section")
    assert r.status_code == 200
    assert _eyebrow(r.text) == ""
    assert "zzsentinel" not in r.text


def test_plain_library_keeps_its_own_name(seeded_app):
    """The un-filtered page is the Library and still says so."""
    r = _get(seeded_app, "/library")
    assert r.status_code == 200
    assert _heading(r.text) == "Library"


# ── The page stops explaining its own implementation ─────────────────────


@pytest.mark.parametrize("path", ["/library?scope=available", "/library?stack=in_stack"])
def test_entry_lede_does_not_describe_the_internal_model(seeded_app, path):
    """ "A filtered view of Library, not a separate page" answers an internal
    design argument, not a reader's question — and reads as an apology for
    something having been removed.
    """
    r = _get(seeded_app, path)
    assert r.status_code == 200
    assert "a filtered view of Library" not in r.text, (
        f"{path} still explains the page's own implementation to the reader"
    )


# ── The tab choice itself, on inputs a seeded instance cannot produce ─────
#
# The page test above can only assert the rule on whatever the seed happens to
# hold, and a seed with nothing addable on either tab satisfies it vacuously.
# These drive the decision directly, with the exact shape the live instance had
# (everything addable in one tab, nothing in the other).


def _choose(**kw):
    from app.web.router import _library_entry_tab

    base = {
        "requested_tab": None,
        "requested_section": None,
        "scope": "",
        "section_tab": {"data_package": "knowledge", "plugin": "capabilities"},
        "available_by_tab": {"knowledge": 0, "capabilities": 0},
        "default": "knowledge",
    }
    return _library_entry_tab(**{**base, **kw})


def test_marketplace_entry_skips_the_tab_with_nothing_addable():
    """The live shape: 21 addable plugins, 0 addable knowledge rows."""
    assert _choose(scope="available", available_by_tab={"knowledge": 0, "capabilities": 21}) == "capabilities"


def test_marketplace_entry_stays_put_when_its_own_tab_has_something():
    """One addable row on the default tab is enough — do not move the reader."""
    assert _choose(scope="available", available_by_tab={"knowledge": 1, "capabilities": 21}) == "knowledge"


def test_marketplace_entry_stays_put_when_nothing_is_addable_anywhere():
    """Nothing to rescue: the default stands and the empty state explains it."""
    assert _choose(scope="available", available_by_tab={"knowledge": 0, "capabilities": 0}) == "knowledge"


def test_rescue_is_scoped_to_the_acquisition_entry():
    """A plain /library visit is not a request for 'what can I add' — it must
    not be bounced to the other tab just because this one has no addable rows.
    """
    assert _choose(scope="", available_by_tab={"knowledge": 0, "capabilities": 21}) == "knowledge"
    assert _choose(scope="mine", available_by_tab={"knowledge": 0, "capabilities": 21}) == "knowledge"


def test_explicit_tab_outranks_the_rescue():
    assert _choose(requested_tab="knowledge", scope="available",
                   available_by_tab={"knowledge": 0, "capabilities": 21}) == "knowledge"


def test_section_outranks_the_rescue():
    """A detail page's back link must return to the section's own tab."""
    assert _choose(requested_section="data_package", scope="available",
                   available_by_tab={"knowledge": 0, "capabilities": 21}) == "knowledge"


def test_unknown_tab_and_section_are_never_trusted():
    """Caller text must not reach the page's JS as a tab key."""
    assert _choose(requested_tab="<script>", requested_section="../etc") == "knowledge"
