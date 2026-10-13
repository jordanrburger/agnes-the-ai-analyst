from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._personal_agent_wake_util import (
    PERSON,
    build_world,
    claim_batch,
    install_client,
    make_artifact,
    narrow,
    reply,
    rows,
    run,
    setting_overrides,
    share_event,
    text,
    tool,
)

pytestmark = pytest.mark.pg_only


@pytest.fixture
def world(state_backend, monkeypatch, pg_engine):
    return build_world(state_backend, monkeypatch, pg_engine)


def _checkpoint(pg_engine):
    return rows(pg_engine, "SELECT checkpoint_position FROM personal_agents WHERE user_id = :u", u=PERSON)[0][
        "checkpoint_position"
    ]


def test_checkpoint_advances_only_when_all_members_terminal(world, pg_engine, monkeypatch):
    settings = setting_overrides(monkeypatch)
    settings["max_model_calls"] = 1
    first = make_artifact(world, "First")
    second = make_artifact(world, "Second")
    share_event(pg_engine, first["id"])
    share_event(pg_engine, second["id"])
    batch = claim_batch()
    assert len(batch["event_positions"]) == 2

    install_client(monkeypatch, [reply(tool("artifact_get", "t1", artifact_id=first["id"]))])
    assert run(batch, lease="lease_1")["state"] == "deferred"
    held = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    assert (held["state"], held["defer_reason"]) == ("deferred", "caps")
    assert _checkpoint(pg_engine) == 0

    from src.personal_agent.batches import sweep

    assert sweep(datetime.now(UTC) + timedelta(hours=1)) == 1
    install_client(monkeypatch, [reply(text("nothing matters"))])
    assert run(batch, job="job_2", lease="lease_2")["state"] == "done"
    assert _checkpoint(pg_engine) == batch["to_position"]


def test_one_open_batch_per_person(world, pg_engine):
    from src.repositories import personal_agent_batches_repo

    repo = personal_agent_batches_repo()
    with ThreadPoolExecutor(max_workers=8) as pool:
        won = list(pool.map(lambda i: repo.claim(f"pab_race_{i}", PERSON, 0, 5, [1, 2]), range(8)))
    assert sum(won) == 1
    assert len(rows(pg_engine, "SELECT * FROM personal_agent_batches WHERE user_id = :u", u=PERSON)) == 1


def test_delivery_drops_message_after_revocation(world, pg_engine, monkeypatch):
    from app import notifications
    from src.personal_agent.delivery import deliver

    sent = []
    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: sent.append(payload))
    kept = make_artifact(world, "Kept")
    revoked = make_artifact(world, "Revoked")
    kept_event = share_event(pg_engine, kept["id"])
    revoked_event = share_event(pg_engine, revoked["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool("message_owner", "t1", artifact_id=kept["id"], event_ids=[kept_event], text="Kept shared"),
                tool("message_owner", "t2", artifact_id=revoked["id"], event_ids=[revoked_event], text="Revoked"),
            ),
            reply(text("done")),
        ],
    )
    run(batch)
    outbox = rows(pg_engine, "SELECT * FROM personal_agent_outbox ORDER BY text")
    assert [o["text"] for o in outbox] == ["Kept shared", "Revoked"]

    narrow(pg_engine, revoked["id"])
    results = [deliver(o["id"]) for o in outbox]

    assert results[0] == {"delivered": outbox[0]["id"]}
    assert results[1] == {"dropped": "access_changed"}
    assert [p["body"] for p in sent] == ["Kept shared"]
    states = rows(pg_engine, "SELECT text, inbox_state FROM personal_agent_outbox ORDER BY text")
    assert [(s["text"], s["inbox_state"]) for s in states] == [("Kept shared", "sent"), ("Revoked", "skipped")]
    assert deliver(outbox[0]["id"]) == {"skipped": "not_pending"}


def test_paused_agent_defers_and_delivers_nothing(world, pg_engine, monkeypatch):
    from src.personal_agent.batches import sweep
    from src.repositories import personal_agents_repo

    pub = make_artifact(world)
    event_id = share_event(pg_engine, pub["id"])
    batch = claim_batch()
    from src.personal_agent import wake

    real_stage = wake._stage

    def stage_then_pause(*args, **kwargs):
        staged = real_stage(*args, **kwargs)
        personal_agents_repo().set_state(PERSON, "paused", "user")
        return staged

    monkeypatch.setattr(wake, "_stage", stage_then_pause)
    messages = install_client(
        monkeypatch,
        [
            reply(tool("message_owner", "t1", artifact_id=pub["id"], event_ids=[event_id], text="Shared")),
            reply(text("never reached")),
        ],
    )

    run(batch)

    assert len(messages.calls) == 1
    held = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    assert (held["state"], held["defer_reason"], held["retry_at"]) == ("deferred", "paused", None)
    assert rows(pg_engine, "SELECT * FROM personal_agent_outbox") == []
    assert rows(pg_engine, "SELECT state FROM personal_agent_intents")[0]["state"] == "dropped"
    assert _checkpoint(pg_engine) == 0

    assert sweep(datetime.now(UTC)) == 0
    personal_agents_repo().set_state(PERSON, "active")
    assert sweep(datetime.now(UTC)) == 1
    assert rows(pg_engine, "SELECT state FROM personal_agent_batches")[0]["state"] == "claimed"


def test_budget_exhausted_defers_to_next_period(world, pg_engine, monkeypatch):
    settings = setting_overrides(monkeypatch)
    settings["autonomous_budget_usd"] = 0.000001
    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    batch = claim_batch()
    messages = install_client(monkeypatch, [reply(text("unused"))])

    result = run(batch)

    assert result["state"] == "deferred"
    assert messages.calls == []
    held = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    now = datetime.now(UTC)
    first_of_next = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=UTC)
    assert (held["defer_reason"], held["retry_at"]) == ("budget", first_of_next)
    assert _checkpoint(pg_engine) == 0
