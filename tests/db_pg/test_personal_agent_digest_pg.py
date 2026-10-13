from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from tests.db_pg._personal_agent_wake_util import (
    PERSON,
    build_world,
    claim_batch,
    install_client,
    make_artifact,
    reply,
    rows,
    run,
    share_event,
    text,
    tool,
)

pytestmark = pytest.mark.pg_only


@pytest.fixture
def world(state_backend, monkeypatch, pg_engine):
    return build_world(state_backend, monkeypatch, pg_engine)


def _prague(digest_time="02:30"):
    from src.repositories import personal_agent_settings_repo

    personal_agent_settings_repo().update(PERSON, digest_local_time=digest_time, timezone="Europe/Prague")


def _produce(world, pg_engine, monkeypatch):
    parked = make_artifact(world, "Parked")
    skipped = make_artifact(world, "Skipped")
    parked_event = share_event(pg_engine, parked["id"])
    share_event(pg_engine, skipped["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool("digest_add", "t1", artifact_id=parked["id"], event_id=parked_event, summary="Pricing table moved")
            ),
            reply(text("done")),
        ],
    )
    assert run(batch)["state"] == "done"
    return parked


@pytest.mark.parametrize(
    ("before", "at_or_after", "expected_date"),
    [
        (datetime(2027, 3, 28, 0, 59, tzinfo=UTC), datetime(2027, 3, 28, 1, 0, tzinfo=UTC), date(2027, 3, 28)),
        (datetime(2026, 10, 25, 0, 29, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC), date(2026, 10, 25)),
    ],
)
def test_one_digest_per_local_date_across_dst(world, pg_engine, before, at_or_after, expected_date):
    from src.personal_agent import digest

    _prague()
    assert [d for d in digest.due_users(before) if d[0] == PERSON] == []
    due = [d for d in digest.due_users(at_or_after) if d[0] == PERSON]
    assert due == [(PERSON, expected_date, "Europe/Prague")]

    first = digest.claim_digest(PERSON, expected_date, "Europe/Prague", "tok_1", now=at_or_after)
    assert first["created"] is True
    for later in (at_or_after + timedelta(minutes=1), at_or_after + timedelta(hours=1, minutes=1)):
        assert [d for d in digest.due_users(later) if d[0] == PERSON] == []
    again = digest.claim_digest(PERSON, expected_date, "Europe/Prague", "tok_2", now=at_or_after + timedelta(hours=1))
    assert again["created"] is False
    assert len(rows(pg_engine, "SELECT * FROM personal_agent_digests")) == 1


def test_empty_day_records_empty_and_sends_nothing(world, pg_engine):
    from src.personal_agent import digest

    result = digest.claim_digest(PERSON, date(2027, 1, 5), "UTC", "tok_1", now=datetime(2027, 1, 5, 9, tzinfo=UTC))

    assert result["digest"]["state"] == "empty"
    assert rows(pg_engine, "SELECT * FROM personal_agent_outbox") == []


def test_digest_claims_items_and_dispositions_once(world, pg_engine, monkeypatch):
    from src.personal_agent import digest

    _produce(world, pg_engine, monkeypatch)
    cutoff = datetime.now(UTC) + timedelta(minutes=1)

    def claim(token):
        return digest.claim_digest(PERSON, date(2027, 1, 5), "UTC", token, now=cutoff)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(claim, ["a", "b", "c", "d"]))

    assert sum(1 for r in results if r["created"]) == 1
    digest_id = results[0]["digest"]["id"]
    assert {r["digest"]["id"] for r in results} == {digest_id}
    items = rows(pg_engine, "SELECT state, digest_id FROM personal_agent_digest_items")
    assert [(i["state"], i["digest_id"]) for i in items] == [("claimed", digest_id)]
    dispositions = rows(pg_engine, "SELECT disposition, digest_id FROM personal_agent_dispositions")
    assert sorted(d["disposition"] for d in dispositions) == ["digest", "unimportant"]
    assert {d["digest_id"] for d in dispositions} == {digest_id}
    assert len(rows(pg_engine, "SELECT * FROM personal_agent_outbox WHERE digest_id IS NOT NULL")) == 1

    next_day = digest.claim_digest(PERSON, date(2027, 1, 6), "UTC", "e", now=cutoff + timedelta(days=1))
    assert next_day["digest"]["state"] == "empty"
