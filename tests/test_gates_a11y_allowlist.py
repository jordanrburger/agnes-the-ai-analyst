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
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST = REPO / "web" / "gates" / "a11y-allowlist.json"


@pytest.fixture(scope="module")
def entries() -> list[tuple[str, dict]]:
    pages = json.loads(ALLOWLIST.read_text())["pages"]
    return [(path, entry) for path, findings in pages.items() for entry in findings]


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
