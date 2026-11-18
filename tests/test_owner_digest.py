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


def test_the_digest_lists_passed_on_items_first_then_the_most_asked_with_since_and_count():
    items = [_item("a", 2, 3), _item("b", 9, 5), _item("c", 1, 1, passed_on=True), _item("d", 1, 2)]
    sent = payload(items, 42)
    assert sent["title"] == "4 items wait on you"
    assert sent["body"] == (
        "Question c, 1 person, since 1 Nov; Question b, 9 people, since 5 Nov; Question a, 2 people, since 3 Nov; "
        "and 1 more"
    )
    assert (sent["url"], sent["event_key"]) == ("/x/c", "memory-owner-digest:42")


def test_one_digest_per_period_of_the_configured_days():
    monday = datetime(2026, 11, 16, 9, tzinfo=UTC)
    assert period(monday, 7) == period(datetime(2026, 11, 16, 23, tzinfo=UTC), 7)
    assert period(monday, 1) != period(datetime(2026, 11, 17, tzinfo=UTC), 1)
