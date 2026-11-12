"""Product vocabulary decisions (TCRD-208).

The design-system contract tests police colour, spacing and component use.
Nothing policed LANGUAGE, which is why sixteen design reviews each re-found a
naming collision independently. This is the missing guard: each assertion
pins one decision, so the word that won stays won.

Deliberately narrow. It pins DECIDED collisions on the files they were
decided on, rather than scanning every template for every banned word — a
broad scanner fires on code comments and internal identifiers, where this
vocabulary is legitimate and where nobody is reading.
"""

from __future__ import annotations

import re
from pathlib import Path

T = Path("app/web/templates")


# Jinja, HTML and JS block comments, plus JS line comments. Stripped as
# BLOCKS rather than line-by-line: a multi-line comment's continuation lines
# carry no marker of their own, so a per-line filter reports the middle of a
# comment as rendered copy — which is exactly the false positive that would
# teach the next author to ignore this file.
_COMMENTS = re.compile(r"\{#.*?#\}|<!--.*?-->|/\*.*?\*/", re.DOTALL)


def _rendered_lines(src: str) -> list[str]:
    """Lines a user could see. A comment's wording and typography reach
    nobody, so they are not this guard's business."""
    stripped = _COMMENTS.sub("", src)
    return [line for line in stripped.splitlines() if not line.strip().startswith("//")]


# ── internal language reaching users ───────────────────────────────────────


# ── one thing, one name ────────────────────────────────────────────────────


def test_drift_columns_are_named_for_the_two_places_not_for_the_pipeline():
    """'upstream' is a pipeline word; the reader is thinking about their own
    system, which has a name.

    The columns this decision renamed lived in the per-project Sources table
    on `/admin/semantic-layer`, which the #1707 rebuild removed outright (the
    page is now Coverage · Health · Mute · Feedback, and no surface reports
    per-source metric/glossary drift). There is therefore no positive copy
    left to assert. What survives — and is what this guard was for — is the
    ban, widened from that one page to every template's RENDERED copy: the
    decision was that this phrasing is wrong for users anywhere, and the
    rebuild must not be a way for it to reappear on a different page.
    """
    for path in sorted(T.glob("*.html")):
        rendered = "\n".join(_rendered_lines(path.read_text(encoding="utf-8")))
        assert "stored / upstream" not in rendered, f"{path.name} uses the retired drift-column wording"


# ── casing and typography ──────────────────────────────────────────────────
