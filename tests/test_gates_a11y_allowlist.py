"""The committed accessibility allowlist may not carry the recorder's placeholder.

`AGNES_A11Y_RECORD=1 pnpm gates:a11y` writes every newly observed finding into
`web/gates/a11y-allowlist.json` with `RECORDED_REASON` standing in for a reason
nobody has written yet, and the gate then passes against the file that recording
produced. Nothing downstream reads that text, so a recording committed as it was
written silently turns "this page has an unexplained accessibility defect" into
"this defect is allowed" — the one direction the allowlist is documented never to
move on its own (`docs/frontend-gates.md`: shrink-only by contract).

The reason IS the review. An entry earns its place by naming what was measured —
which token, which ratio, why it is one instance-wide decision rather than a page
bug — and this test is what makes writing it unskippable rather than a convention
every recording diff has to be caught violating by hand.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST = REPO / "web" / "gates" / "a11y-allowlist.json"
LIB = REPO / "web" / "gates" / "lib" / "allowlist.ts"


@pytest.fixture(scope="module")
def placeholder() -> str:
    """The recorder's own text, read from the module that writes it rather than copied.

    A copy here would drift the moment someone reworded the placeholder, and it would
    drift silently: the test would keep passing over an allowlist full of the new
    wording. Read it from the one definition, and fail loudly if it moves.
    """
    match = re.search(r"export const RECORDED_REASON\s*=\s*'([^']+)'", LIB.read_text())
    assert match, f"{LIB.relative_to(REPO)} no longer defines RECORDED_REASON as a single-quoted literal"
    return match.group(1)


@pytest.fixture(scope="module")
def entries() -> list[tuple[str, dict]]:
    pages = json.loads(ALLOWLIST.read_text())["pages"]
    return [(path, entry) for path, findings in pages.items() for entry in findings]


def test_no_entry_carries_the_recorders_placeholder(entries, placeholder) -> None:
    unreviewed = [
        f"{path} → {entry.get('id')} on {entry.get('target')}"
        for path, entry in entries
        if entry.get("reason") == placeholder
    ]
    assert not unreviewed, (
        "these allowlist entries were recorded and committed without anyone writing down why "
        "the finding is allowed:\n  " + "\n  ".join(unreviewed) + "\n\n"
        "Open web/gates/output/a11y/ for the audit, measure the finding, and replace the "
        "placeholder with what you measured — or fix the page and drop the entry."
    )


def test_every_entry_states_a_reason(entries) -> None:
    """A blank or near-blank reason is the placeholder by another route."""
    thin = [
        f"{path} → {entry.get('id')} on {entry.get('target')}: {entry.get('reason')!r}"
        for path, entry in entries
        if len(str(entry.get("reason", "")).strip()) < 40
    ]
    assert not thin, (
        "every allowlist entry states what was measured; these say next to nothing:\n  "
        + "\n  ".join(thin)
    )
