""" "Test sign-in" is genuinely unreachable when there is nothing to test.

The control starts a REAL sign-in against the stored SSO config
(``/auth/sso/login?mode=test``), and it is an ``<a>``, not a ``<button>``. Two
consequences the page got wrong:

* the 501 branch disables ``#sso-section input, #sso-section button`` — a
  selector an anchor is not in, so on a DuckDB instance the one control that
  starts a sign-in stayed live inside a section the server had just refused;
* the healthy path toggled a ``btn-disabled`` class that **no stylesheet in the
  repo defines**, so the guard was written and inert.

The fix uses the convention that already exists — ``aria-disabled``, which
``ds.button`` emits and ``style-custom.css`` styles — plus the shared rule
gaining ``pointer-events: none``, because ``opacity`` and ``cursor`` stop a
``<button>`` (the browser refuses it) and stop nothing at all on an anchor.

That last point is why the CSS half is tested by parsing the declaration rather
than grepping for the class name: the previous bug WAS a class name present in
the source with no rule behind it, and a substring test would have passed on it.
"""

from __future__ import annotations

import re
from pathlib import Path

STYLESHEET = Path("app/web/static/style-custom.css")


def _css_without_comments() -> str:
    """Comments first. Several of these selectors are quoted verbatim in the
    prose beside them, so a naive scan matches a rule that exists only in a
    comment — the trap Zdenek hit writing the rail guards."""
    return re.sub(r"/\*.*?\*/", "", STYLESHEET.read_text(encoding="utf-8"), flags=re.S)


def _declarations_for(selector: str) -> list[str]:
    """Every declaration block whose selector list includes ``selector``."""
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css_without_comments()):
        parts = [s.strip() for s in sel.split(",")]
        if selector in parts:
            out.append(body)
    return out


class TestTheSharedDisabledRuleStopsAnAnchor:
    def test_aria_disabled_gets_pointer_events_none(self):
        """The mechanism. Without this, `[aria-disabled]` on an `<a class="btn">`
        is decoration: half opacity, a not-allowed cursor, and a working link."""
        bodies = _declarations_for('.btn[aria-disabled="true"]')
        assert bodies, 'no rule targets .btn[aria-disabled="true"]'
        joined = " ".join(bodies)
        assert re.search(r"pointer-events\s*:\s*none", joined), joined

    def test_the_two_spellings_still_agree_on_the_visual(self):
        """`:disabled` and `[aria-disabled]` share a rule precisely so they read
        the same; the fix must not have split them apart."""
        for selector in (".btn:disabled", '.btn[aria-disabled="true"]'):
            joined = " ".join(_declarations_for(selector))
            assert "opacity" in joined, selector
            assert "not-allowed" in joined, selector

    def test_the_phantom_class_is_gone_repo_wide(self):
        """`btn-disabled` was toggled by JS and defined by nothing. If it comes
        back, it comes back inert."""
        css = _css_without_comments()
        # The exact selector, not the substring: `.ds-disabled-wrap` is a real
        # class and contained the old name until it was renamed to the house
        # `ds-` prefix. A substring check made this test fail on a legitimate
        # neighbour, which is a test being too loose rather than a defect.
        assert not re.search(r"\.btn-disabled\b", css), "define it or do not toggle it"
