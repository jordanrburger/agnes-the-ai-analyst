"""Behavioural tests for the transcript viewer's grouping — what shape can't cover.

`tests/test_session_transcript_tool_pairing.py` next door asserts on template
SOURCE, which is the house style for a page whose JS has no headless browser
in CI. Shape is the wrong instrument for this particular function, though.
``buildCards`` decides which events merge into one card and which stand alone,
and every way it can be wrong — an off-by-one on the index it consumes, an
inverted ``ri > i``, a merge that swallows the second call's result — leaves
the source text looking exactly right while the page silently drops evidence
an operator is investigating an incident for.

The three shapes that must never collapse, each a real transcript:

  • a call with no result   — the session was interrupted mid-call, which
    makes that card the most important one in the file;
  • a result with no call   — the JSONL was truncated before the call;
  • a duplicate result echo — the first merges, later ones stand alone.

Plus the invariant that makes ``#ev-N`` permalinks survive the merge at all:
every original event index must still be claimed by exactly one card, even
the index of a result that no longer has a card of its own.

So run the SHIPPED function through node, the way
tests/test_tour_pure_functions.py already does for tour.js. ``buildCards``
touches no DOM, so it runs as-is. Skipped when node is absent rather than
silently passing.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path("app/web/templates/admin_session_detail.html")


def _build_cards_source() -> str:
    """The shipped source of ``buildCards`` — never a copy."""
    js = TEMPLATE.read_text(encoding="utf-8")
    start = js.index("  function buildCards(events) {")
    rest = js[start:]
    end = rest.index("return cards;")
    return rest[: end + len("return cards;")] + "\n  }\n"


def _group(events: list[dict]) -> list[dict]:
    """Run the real ``buildCards`` over `events` and return its cards."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _build_cards_source()
        + "\nconsole.log(JSON.stringify(buildCards("
        + json.dumps(events)
        + ").map(c => ({group: c.group, callIdx: c.callIdx, resultIdx: c.resultIdx, idx: c.idx}))));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _use(tuid: str | None = None) -> dict:
    return {"kind": "tool_use", "tool_use_id": tuid, "tool_name": "Bash"}


def _res(tuid: str | None = None) -> dict:
    return {"kind": "tool_result", "tool_use_id": tuid, "text": "out"}


def _text() -> dict:
    return {"kind": "text", "role": "assistant", "text": "hello"}


def _shape(cards: list[dict]) -> list[tuple]:
    return [(c["group"], c["callIdx"], c["resultIdx"]) for c in cards]


class TestPairing:
    def test_parallel_calls_each_keep_their_own_result(self):
        """The bug this change exists to fix: one assistant turn emits BOTH
        calls before EITHER result, so naive adjacency pairs call 2 with
        result 1 — or splits both pairs across four cards."""
        cards = _group([_text(), _use("a"), _use("b"), _res("a"), _res("b")])
        assert _shape(cards) == [("text", None, None), ("tool", 1, 3), ("tool", 2, 4)]

    def test_text_between_a_call_and_its_result_does_not_split_the_pair(self):
        cards = _group([_use("a"), _text(), _res("a")])
        assert _shape(cards) == [("tool", 0, 2), ("text", None, None)]

    def test_a_result_is_never_pulled_backwards_onto_a_later_call(self):
        """Only a result that ARRIVES AFTER a call can be that call's answer.
        A second call reusing an id must not adopt the earlier result."""
        cards = _group([_use("a"), _res("a"), _use("a")])
        assert _shape(cards) == [("tool", 0, 1), ("tool", 2, None)]


class TestNothingIsDroppedForLackOfAPartner:
    def test_unanswered_call_still_gets_a_card(self):
        assert _shape(_group([_use("hung")])) == [("tool", 0, None)]

    def test_orphan_result_still_gets_a_card(self):
        assert _shape(_group([_res("gone")])) == [("tool", None, 0)]

    def test_duplicate_result_echo_stays_visible(self):
        """First merges; the echo stands alone rather than vanishing."""
        cards = _group([_use("a"), _res("a"), _res("a")])
        assert _shape(cards) == [("tool", 0, 1), ("tool", None, 2)]

    def test_a_call_with_no_id_adopts_nothing(self):
        cards = _group([_use(None), _res("x")])
        assert _shape(cards) == [("tool", 0, None), ("tool", None, 1)]


class TestPermalinksSurviveTheMerge:
    def test_every_event_index_is_claimed_by_exactly_one_card(self):
        """``#ev-N`` is indexed by position in the flat event list, so a link
        shared before the merge must still resolve — including one pointing
        at a result that no longer has a card of its own."""
        events = [_text(), _use("a"), _use("b"), _res("a"), _res("b"), _use("c"), _text()]
        claimed: list[int] = []
        for card in _group(events):
            claimed += [i for i in (card["idx"], card["callIdx"], card["resultIdx"]) if i is not None]
        assert sorted(claimed) == list(range(len(events)))
        assert len(claimed) == len(set(claimed)), "an index is claimed by two cards"

    def test_a_merged_card_is_identified_by_its_call(self):
        """The card keeps the CALL's index as its own #ev-N, so the card an
        operator already had a link to is the one that still answers."""
        (card,) = _group([_use("a"), _res("a")])
        assert (card["callIdx"], card["resultIdx"]) == (0, 1)
