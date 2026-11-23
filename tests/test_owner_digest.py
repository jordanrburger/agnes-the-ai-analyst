from __future__ import annotations

from datetime import UTC, datetime

from src.corporate_memory.owner_digest import Waiting, payload, period


def _item(item_id: str, people: int, day: int, passed_on: bool = False) -> Waiting:
    return Waiting(
        kind="question",
        item_id=item_id,
        title=f"Question {item_id}",
        people=people,
        since=datetime(2026, 11, day, tzinfo=UTC),
        url=f"/x/{item_id}",
        passed_on=passed_on,
    )


def test_the_digest_lists_passed_on_items_first_then_the_most_asked():
    items = [_item("a", 2, 3), _item("b", 9, 5), _item("c", 1, 1, passed_on=True), _item("d", 1, 2)]
    sent = payload(items, 42)
    body = sent["body"]
    shown = [body.index(f"Question {item_id}") for item_id in ("c", "b", "a")]
    assert shown == sorted(shown)
    assert "Question d" not in body
    assert (sent["url"], sent["event_key"], sent["target_id"]) == ("/x/c", "memory-owner-digest:42", "42")


def test_one_digest_per_period_of_the_configured_days():
    monday = datetime(2026, 11, 16, 9, tzinfo=UTC)
    assert period(monday, 7) == period(datetime(2026, 11, 16, 23, tzinfo=UTC), 7)
    assert period(monday, 1) != period(datetime(2026, 11, 17, tzinfo=UTC), 1)
