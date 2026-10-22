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






# ── Each entry names itself ──────────────────────────────────────────────


def _eyebrow(html: str) -> str:
    m = re.search(r'<p[^>]*class="page-eyebrow"[^>]*>([^<]*)', html)
    return m.group(1).strip() if m else ""










# ── The page stops explaining its own implementation ─────────────────────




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
