from __future__ import annotations

from src.brain_pages.conflicts import disputed_sentence
from src.company_decisions.offers import agreed_reading
from src.company_decisions.open_items import TWO_ANSWERS, OpenItem, Reading


def _conflict(side_a: set[str], side_b: set[str]) -> OpenItem:
    return OpenItem(
        key="conflict:p1:abc",
        kind=TWO_ANSWERS,
        subject="ARR",
        question="Which is right?",
        readings=(Reading("A", "ARR excludes fees", ""), Reading("B", "ARR includes fees", "")),
        sides=(("A", frozenset(side_a)), ("B", frozenset(side_b))),
    )


def test_both_sides_must_agree_on_one_reading():
    item = _conflict({"petr"}, {"jana"})
    assert agreed_reading(item, {"petr": "A"}) is None
    assert agreed_reading(item, {"petr": "A", "jana": "B"}) is None
    assert agreed_reading(item, {"petr": "B", "jana": "B"}) == "B"


def test_a_side_without_people_only_settles_by_concession():
    item = _conflict(set(), {"jana"})
    assert agreed_reading(item, {"jana": "B"}) is None
    assert agreed_reading(item, {"jana": "A"}) == "A"


def test_comment_goes_on_the_body_sentence_of_the_disputed_item():
    record = {
        "order": ["s1", "s2", "s3"],
        "sentences": {
            "s1": {"text": "In short: ARR is disputed.", "item_ids": ["m1"], "section": -1},
            "s2": {"text": "Churn is monthly.", "item_ids": ["m2"], "section": 0},
            "s3": {
                "text": "Petr says ARR excludes fees; Jana says it includes them.",
                "item_ids": ["m1"],
                "section": 0,
            },
        },
    }
    assert disputed_sentence(record, "m1") == "Petr says ARR excludes fees; Jana says it includes them."
    assert disputed_sentence(record, "m9") is None


def test_conflict_key_changes_when_the_stored_fact_is_revised(monkeypatch):
    from src.company_decisions import open_items

    monkeypatch.setattr(open_items, "autopilot", lambda: True)
    proposal = {"id": "p1", "payload": {"statement": "New wording", "conflict_item_ids": ["i1"]}}

    def card(revision: int):
        item = {"id": "i1", "statement": "Old wording", "revision": revision}
        return open_items._conflicts([proposal], {"i1": item}, [], {})[0]

    assert card(1).key != card(2).key
    assert card(1).public_id == card(2).public_id
