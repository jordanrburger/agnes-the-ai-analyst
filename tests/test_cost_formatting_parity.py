"""Four templates render a dollar figure, and each carries its own `fmtUsd`.

There is no globally-loaded script to hang a shared one on, and inventing a
module plus wiring it into four pages is a larger change than this is worth
(Devin Review on #2375 offered either). So the duplication stays and its
PARITY is pinned instead: a reader comparing the Cost card on /admin/adoption
with the one on /admin/telemetry, or with their own /me/activity, must not see
the same spend written two ways.

If you deliberately change the display semantics, change all four and update
this test — that is the point of it failing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"

PAGES = [
    "admin_adoption.html",
    "admin_adoption_user.html",
    "admin_usage.html",
    "me_activity.html",
]


def _fmt_usd_body(page: str) -> str:
    text = (TEMPLATES / page).read_text()
    m = re.search(r"function fmtUsd\s*\(\s*v\s*\)\s*\{", text)
    assert m, f"{page} no longer defines fmtUsd — did it move to a shared module?"
    depth, i = 0, m.end() - 1
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    body = text[m.end() : i]
    # Whitespace and the two spellings of an em dash are not semantics.
    body = body.replace("\\u2014", "—")
    return re.sub(r"\s+", " ", body).strip()


def test_every_page_spells_a_dollar_figure_the_same_way():
    bodies = {page: _fmt_usd_body(page) for page in PAGES}
    distinct = set(bodies.values())
    assert len(distinct) == 1, (
        "fmtUsd has drifted between pages, so the same spend renders differently "
        f"depending on where it is read:\n"
        + "\n".join(f"  {page}: {body}" for page, body in bodies.items())
    )


@pytest.mark.parametrize("page", PAGES)
def test_the_shared_semantics_are_the_ones_we_meant(page):
    """Pinning "they agree" is not enough — they could agree on the wrong
    thing. These are the three decisions the cards depend on."""
    body = _fmt_usd_body(page)
    assert "if (v == null) return '—'" in body, "an unknown cost is an em dash, never $0.00"
    assert "if (v === 0) return '$0.00'" in body, "a real zero is a real zero"
    assert "if (v < 0.01) return '<$0.01'" in body, "a sub-cent spend must not round to $0.00"
