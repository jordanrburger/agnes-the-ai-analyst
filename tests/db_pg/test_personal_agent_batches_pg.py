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


def test_second_undecided_wake_closes_the_batch_as_unimportant(world, pg_engine, monkeypatch):
    from src.personal_agent.batches import sweep

    settings = setting_overrides(monkeypatch)
    settings["max_model_calls"] = 1
    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    batch = claim_batch()

    install_client(monkeypatch, [reply(tool("artifact_get", "t1", artifact_id=pub["id"]))])
    assert run(batch, lease="lease_1")["state"] == "deferred"
    assert sweep(datetime.now(UTC) + timedelta(hours=1)) == 1
    install_client(monkeypatch, [reply(tool("artifact_get", "t1", artifact_id=pub["id"]))])

    assert run(batch, job="job_2", lease="lease_2")["state"] == "done"
    done = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    assert set(done["dispositions"].values()) == {"unimportant"}
    assert _checkpoint(pg_engine) == batch["to_position"]
    last = rows(pg_engine, "SELECT summary, CAST(outcome_json AS JSONB) AS outcome FROM agent_runs WHERE job_id = 'job_2'")[0]
    assert last["outcome"]["not_judged"] == 1
    assert last["summary"].endswith("(1 not judged after 2 wakes)")


def test_an_event_already_messaged_in_the_wake_is_not_messaged_again(world, pg_engine, monkeypatch):
    first = make_artifact(world, "First")
    first_event = share_event(pg_engine, first["id"])
    second_event = share_event(pg_engine, first["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool("message_owner", "t1", artifact_id=first["id"], event_ids=[first_event], text="One"),
                tool(
                    "message_owner",
                    "t2",
                    artifact_id=first["id"],
                    event_ids=[first_event, second_event],
                    text="Both",
                ),
            ),
            reply(text("done")),
        ],
    )

    assert run(batch)["state"] == "deferred"

    assert [o["text"] for o in rows(pg_engine, "SELECT text FROM personal_agent_outbox")] == ["One"]
    held = rows(pg_engine, "SELECT dispositions FROM personal_agent_batches")[0]
    assert sorted(held["dispositions"].values()) == ["messaged", "unfinished"]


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

    assert results == [{"dropped": "access_changed"}, {"dropped": "access_changed"}]
    assert sent == []
    states = rows(pg_engine, "SELECT text, inbox_state FROM personal_agent_outbox ORDER BY text")
    assert [(s["text"], s["inbox_state"]) for s in states] == [("Kept shared", "skipped"), ("Revoked", "skipped")]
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


def _budget_notices(pg_engine):
    return [
        (n["user_id"], n["event_key"])
        for n in rows(pg_engine, "SELECT * FROM notifications WHERE kind = 'personal_agent_budget'")
    ]


def test_budget_exhausted_mid_wake_retries_in_fifteen_minutes(world, pg_engine, monkeypatch):
    from src.personal_agent import wake

    settings = setting_overrides(monkeypatch)
    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    batch = claim_batch()
    settings["autonomous_budget_usd"] = 0.000001
    messages = install_client(monkeypatch, [reply(text("unused"))])
    fixed = datetime(2026, 10, 16, 9, 30, tzinfo=UTC)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(wake, "datetime", FixedClock)

    result = run(batch)

    assert result["state"] == "deferred"
    assert messages.calls == []
    held = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    assert (held["defer_reason"], held["retry_at"]) == ("budget", fixed + timedelta(minutes=15))
    assert len(rows(pg_engine, "SELECT * FROM personal_agent_wake_starts")) == 1
    assert _budget_notices(pg_engine) == [(PERSON, "personal_agent_budget:2026-10")]
    assert _checkpoint(pg_engine) == 0


def test_budget_admission_defers_without_a_wake_and_notifies_once(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from src.personal_agent.batches import sweep

    settings = setting_overrides(monkeypatch)
    settings["autonomous_budget_usd"] = 0.000001
    pub = make_artifact(world)
    event_id = share_event(pg_engine, pub["id"])
    now = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
    period = now.strftime("%Y-%m")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_events SET created_at = :t, positioned_at = :t WHERE event_id = :id"),
            {"t": now - timedelta(minutes=1), "id": event_id},
        )
        conn.execute(
            sa.text("UPDATE personal_agent_notices SET due_at = :d WHERE event_id = :id"),
            {"d": now + timedelta(hours=2), "id": event_id},
        )

    assert sweep(now) == 0
    held = rows(pg_engine, "SELECT * FROM personal_agent_batches")[0]
    assert (held["state"], held["defer_reason"], held["retry_at"]) == (
        "deferred",
        "budget",
        now + timedelta(minutes=15),
    )

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_agent_batches SET retry_at = :r"), {"r": now + timedelta(days=30)})
    assert sweep(now + timedelta(minutes=1)) == 0
    assert rows(pg_engine, "SELECT retry_at FROM personal_agent_batches")[0]["retry_at"] == now + timedelta(minutes=16)

    assert sweep(now + timedelta(minutes=20)) == 0
    assert rows(pg_engine, "SELECT retry_at FROM personal_agent_batches")[0]["retry_at"] == now + timedelta(minutes=35)
    assert rows(pg_engine, "SELECT * FROM personal_agent_wake_starts") == []
    assert rows(pg_engine, "SELECT * FROM jobs WHERE kind = 'personal-agent-wake'") == []
    assert _budget_notices(pg_engine) == [(PERSON, f"personal_agent_budget:{period}")]

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM notifications WHERE kind = 'personal_agent_budget'"))
    assert sweep(now + timedelta(minutes=40)) == 0
    assert _budget_notices(pg_engine) == []

    settings["autonomous_budget_usd"] = 100
    assert sweep(now + timedelta(minutes=60)) == 1
    reopened = rows(pg_engine, "SELECT state, event_positions FROM personal_agent_batches")[0]
    assert (reopened["state"], reopened["event_positions"]) == ("claimed", held["event_positions"])


def test_event_purge_keeps_only_events_waiting_for_an_agent(world, pg_engine):
    import sqlalchemy as sa

    from src.repositories import (
        artifact_events_repo,
        personal_agent_batches_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    def age_all(days):
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_events SET created_at = CURRENT_TIMESTAMP - make_interval(days => :d)"),
                {"d": days},
            )

    def purge(**audience):
        now = datetime.now(UTC)
        artifact_events_repo().purge_older_than(now - timedelta(days=90), now - timedelta(days=365), **audience)
        return [r["position"] for r in rows(pg_engine, "SELECT position FROM artifact_events ORDER BY position")]

    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    share_event(pg_engine, pub["id"])
    age_all(120)
    first, second = [r["position"] for r in rows(pg_engine, "SELECT position FROM artifact_events ORDER BY position")][
        -2:
    ]
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_agents SET checkpoint_position = :p, state = 'active'"), {"p": first})
    batches = personal_agent_batches_repo()
    assert batches.claim("pab_waiting", PERSON, first, second, [second], defer_reason="budget")

    assert purge() == [second]

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM personal_agent_batches"))
    muted = user_groups_repo().create(name="Muted", created_by=PERSON)
    user_group_members_repo().add_member(PERSON, muted["id"], source="admin", added_by=PERSON)
    assert purge(exclude_groups=["Muted"]) == [second]
    assert purge() == []

    share_event(pg_engine, pub["id"])
    age_all(400)
    assert batches.claim("pab_ancient", PERSON, first, second + 10, [second + 1], defer_reason="budget")
    assert purge() == []


def test_restaging_a_dropped_intent_revives_it_but_final_stays(world, pg_engine):
    from src.repositories import personal_agent_batches_repo

    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    batch = claim_batch()
    repo = personal_agent_batches_repo()
    taken = repo.take_over(batch["id"], "tok", "job_x")
    assert taken is not None

    def stage(text_value):
        return repo.stage_intent(
            batch["id"],
            "tok",
            intent_id=f"pai_{text_value}",
            kind="note",
            semantic_key="k",
            payload={"text": text_value},
            deps=[],
        )

    def state():
        return rows(pg_engine, "SELECT state, payload FROM personal_agent_intents")[0]

    assert stage("first")
    with pg_engine.begin() as conn:
        repo.set_intent_state(conn, ["pai_first"], "dropped")
    assert stage("second")
    assert (state()["state"], state()["payload"]["text"]) == ("staged", "second")

    with pg_engine.begin() as conn:
        repo.set_intent_state(conn, ["pai_first"], "final")
    assert stage("third")
    assert (state()["state"], state()["payload"]["text"]) == ("final", "second")


def test_inbox_write_failure_keeps_delivery_pending_and_retry_is_idempotent(world, pg_engine, monkeypatch):
    from app import notifications
    from src.personal_agent import delivery
    from src.repositories import notifications_inbox_repo

    live = []
    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: live.append(payload))
    pub = make_artifact(world)
    event_id = share_event(pg_engine, pub["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(tool("message_owner", "t1", artifact_id=pub["id"], event_ids=[event_id], text="Shared")),
            reply(text("ok")),
        ],
    )
    run(batch)
    outbox = rows(pg_engine, "SELECT * FROM personal_agent_outbox")[0]

    repo_type = type(notifications_inbox_repo())
    real_add = repo_type.add_on

    def broken(self, conn, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(repo_type, "add_on", broken)
    assert delivery.deliver(outbox["id"]) == {"deferred": "inbox_unavailable"}
    assert rows(pg_engine, "SELECT inbox_state FROM personal_agent_outbox")[0]["inbox_state"] == "pending"
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "open"
    assert live == []

    monkeypatch.setattr(repo_type, "add_on", real_add)
    assert delivery.deliver(outbox["id"]) == {"delivered": outbox["id"]}
    assert len(live) == 1
    assert len(rows(pg_engine, "SELECT * FROM notifications WHERE kind = 'personal_agent_message'")) == 1


def test_deferred_retries_count_against_the_daily_wake_cap(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from src.personal_agent.batches import sweep

    settings = setting_overrides(monkeypatch)
    settings["max_wakes_per_day"] = 1
    settings["max_model_calls"] = 1
    pub = make_artifact(world)
    share_event(pg_engine, pub["id"])
    batch = claim_batch()
    install_client(monkeypatch, [reply(tool("artifact_get", "t1", artifact_id=pub["id"]))])
    assert run(batch)["state"] == "deferred"
    assert len(rows(pg_engine, "SELECT * FROM personal_agent_wake_starts")) == 1

    moment = rows(pg_engine, "SELECT started_at FROM personal_agent_wake_starts")[0]["started_at"]
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_agent_batches SET retry_at = :at"), {"at": moment})
    assert sweep(moment) == 0
    assert rows(pg_engine, "SELECT state FROM personal_agent_batches")[0]["state"] == "deferred"


def test_deleted_agent_profile_stops_wakes_and_deliveries(world, pg_engine, monkeypatch):
    from src.personal_agent.batches import sweep
    from src.personal_agent.delivery import deliver
    from src.repositories import agents_repo, personal_agents_repo

    pub = make_artifact(world)
    event_id = share_event(pg_engine, pub["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(tool("message_owner", "t1", artifact_id=pub["id"], event_ids=[event_id], text="Shared")),
            reply(text("ok")),
        ],
    )
    run(batch)
    outbox = rows(pg_engine, "SELECT * FROM personal_agent_outbox")[0]

    agents_repo().soft_delete(personal_agents_repo().get(PERSON)["agent_id"])

    assert deliver(outbox["id"]) == {"dropped": "paused"}
    binding = personal_agents_repo().get(PERSON)
    assert (binding["state"], binding["paused_reason"]) == ("paused", "agent_deleted")
    assert sweep(datetime.now(UTC)) == 0


def _two_messages(world, pg_engine, monkeypatch, importance="normal"):
    first = make_artifact(world, "First")
    second = make_artifact(world, "Second")
    first_event = share_event(pg_engine, first["id"])
    second_event = share_event(pg_engine, second["id"])
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool(
                    "message_owner",
                    "t1",
                    artifact_id=first["id"],
                    event_ids=[first_event],
                    text="First shared",
                    importance=importance,
                ),
                tool(
                    "message_owner",
                    "t2",
                    artifact_id=second["id"],
                    event_ids=[second_event],
                    text="Second shared",
                    importance=importance,
                ),
            ),
            reply(text("done")),
        ],
    )
    run(batch)
    return rows(pg_engine, "SELECT * FROM personal_agent_outbox ORDER BY text")


def test_external_send_rechecks_the_gate_after_the_earlier_send(world, pg_engine, monkeypatch):
    from app import notifications
    from app.artifacts import watch_delivery
    from src.artifacts import watches
    from src.personal_agent.delivery import deliver
    from src.repositories import personal_agents_repo

    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: None)
    monkeypatch.setattr(watches, "slack_user_id", lambda user_id: "U1")
    monkeypatch.setattr(watches, "telegram_chat_id", lambda user_id: "C1")
    sent = []

    def slack(user_id, text_):
        sent.append("slack")
        personal_agents_repo().set_state(PERSON, "paused", "user")
        return True

    monkeypatch.setattr(watch_delivery, "send_slack", slack)
    monkeypatch.setattr(watch_delivery, "send_telegram", lambda user_id, text_: sent.append("telegram") or True)
    outbox = _two_messages(world, pg_engine, monkeypatch, importance="high")[:1]

    deliver(outbox[0]["id"])

    assert sent == ["slack"]
    state = rows(
        pg_engine, "SELECT slack_state, telegram_state FROM personal_agent_outbox WHERE id = :i", i=outbox[0]["id"]
    )
    assert (state[0]["slack_state"], state[0]["telegram_state"]) == ("sent", "skipped")


def test_external_send_left_pending_resumes_and_filters_the_appended_link(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from app import notifications
    from app.artifacts import watch_delivery
    from src.artifacts import watches
    from src.personal_agent import delivery
    from src.repositories import personal_agent_batches_repo

    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: None)
    monkeypatch.setattr(watches, "slack_user_id", lambda user_id: "U1")
    monkeypatch.setattr(watches, "telegram_chat_id", lambda user_id: None)
    monkeypatch.setattr(delivery, "own_hosts", lambda: frozenset({"hub.example.com"}))
    sent = []
    monkeypatch.setattr(watch_delivery, "send_slack", lambda user_id, text_: sent.append(text_) or True)
    outbox_id = _two_messages(world, pg_engine, monkeypatch, importance="high")[0]["id"]
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE personal_agent_outbox SET url = 'https://evil.test/x', inbox_state = 'sent', "
                "slack_state = 'pending', telegram_state = 'pending' WHERE id = :i"
            ),
            {"i": outbox_id},
        )

    assert outbox_id in personal_agent_batches_repo().pending_outbox_ids(10)

    delivery.deliver(outbox_id)

    assert len(sent) == 1
    assert "evil.test" not in sent[0]
    assert outbox_id not in personal_agent_batches_repo().pending_outbox_ids(10)


def test_audience_exclusion_stops_wakes_without_touching_the_binding_and_resumes(world, pg_engine, monkeypatch):
    from src.repositories import personal_agents_repo, user_group_members_repo, user_groups_repo

    muted = user_groups_repo().create(name="Muted", created_by="admin1")
    user_group_members_repo().add_member(PERSON, muted["id"], source="admin", added_by="admin1")
    settings = setting_overrides(monkeypatch)
    settings["exclude_groups"] = ["Muted"]
    share_event(pg_engine, make_artifact(world)["id"])

    assert claim_batch() is None
    assert personal_agents_repo().get(PERSON)["state"] == "active"

    settings["exclude_groups"] = []
    assert claim_batch() is not None


def test_provisioning_backstop_filters_the_audience_before_its_limit(world, pg_engine, monkeypatch):
    from src.artifacts.follows import follow_from_interaction
    from src.personal_agent.audience import audience_filter
    from src.repositories import artifact_follows_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="pw-zlate", email="pw-zlate@example.com", name="pw-zlate")
    artifact = make_artifact(world)
    with artifact_follows_repo().engine.begin() as conn:
        follow_from_interaction(
            conn, user_ids=["pw-zlate"], artifact_id=artifact["id"], source="open", actor={"id": "pw-zlate"}
        )
    muted = user_groups_repo().create(name="Muted", created_by="admin1")
    user_group_members_repo().add_member("pw-owner", muted["id"], source="admin", added_by="admin1")
    setting_overrides(monkeypatch)["exclude_groups"] = ["muted"]
    rule = audience_filter()

    missing = artifact_follows_repo().users_missing_personal_agent(
        now=datetime.now(UTC),
        limit=1,
        include_groups=rule.include,
        exclude_groups=rule.exclude,
        include_wins=rule.include_wins,
    )

    assert missing == ["pw-zlate"]


def _notices(pg_engine, kinds=("artifact_mention", "artifact_share", "personal_agent_message")):
    return [
        n["kind"]
        for n in rows(pg_engine, "SELECT kind FROM notifications WHERE user_id = :u ORDER BY created_at", u=PERSON)
        if n["kind"] in kinds
    ]


def _quiet(monkeypatch):
    from app import notifications

    live = []
    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: live.append(payload))
    monkeypatch.setattr("src.artifacts.share_notify.send_user_chat", lambda user_id, text_, **kw: "not_linked")
    return live


def _mention(world, pg_engine, artifact):
    from app.worker.kinds_artifact_mentions import run_mention_delivery
    from src.repositories import artifact_events_repo
    from tests.db_pg._personal_agent_wake_util import OWNER

    world.create_comment(actor={"id": OWNER}, artifact_id=artifact["id"], body="@pw-person look", mentions=[PERSON])
    mention_id = rows(pg_engine, "SELECT id FROM artifact_comment_mentions")[0]["id"]
    run_mention_delivery({"mention_id": mention_id})
    artifact_events_repo().assign_positions()
    return rows(pg_engine, "SELECT event_id, position FROM artifact_events WHERE kind = 'mention'")[0]


def _share(artifact, level="read"):
    from app.api.sharing import add_artifact_user_grant
    from src.repositories import artifact_events_repo
    from tests.db_pg._personal_agent_wake_util import OWNER

    diff = add_artifact_user_grant(artifact["id"], PERSON, level, actor={"id": OWNER, "email": "o@example.com"})
    artifact_events_repo().assign_positions()
    return diff


def test_mention_to_an_active_agent_reaches_the_inbox_once(world, pg_engine, monkeypatch):
    from src.personal_agent.batches import sweep
    from src.personal_agent.delivery import deliver

    _quiet(monkeypatch)
    pub = make_artifact(world)
    event = _mention(world, pg_engine, pub)
    assert _notices(pg_engine) == []

    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(tool("message_owner", "t1", artifact_id=pub["id"], event_ids=[event["event_id"]], text="Mentioned")),
            reply(text("done")),
        ],
    )
    run(batch)
    outbox = rows(pg_engine, "SELECT id FROM personal_agent_outbox")[0]
    assert deliver(outbox["id"]) == {"delivered": outbox["id"]}
    sweep(datetime.now(UTC) + timedelta(hours=1))

    assert _notices(pg_engine) == ["personal_agent_message"]
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "agent"


def test_mention_while_the_agent_is_paused_gets_only_the_standard_notice(world, pg_engine, monkeypatch):
    from src.repositories import personal_agents_repo

    _quiet(monkeypatch)
    pub = make_artifact(world)
    personal_agents_repo().set_state(PERSON, "paused", "user")
    event = _mention(world, pg_engine, pub)
    personal_agents_repo().set_state(PERSON, "active")

    batch = claim_batch()

    assert rows(pg_engine, "SELECT * FROM personal_agent_notices") == []
    assert batch is None or event["position"] not in batch["event_positions"]
    assert _notices(pg_engine) == ["artifact_mention"]


def test_share_falls_back_to_the_standard_notice_when_no_wake_messaged(world, pg_engine, monkeypatch):
    from src.artifacts.share_notify import notify_new_grantees
    from src.personal_agent.batches import sweep

    live = _quiet(monkeypatch)
    pub = make_artifact(world)
    diff = _share(pub)
    notify_new_grantees(pub, diff, sharer={"id": "pw-owner", "name": "Owner"})
    assert _notices(pg_engine) == []

    sweep(datetime.now(UTC) + timedelta(minutes=10))
    sweep(datetime.now(UTC) + timedelta(minutes=20))

    share_position = rows(
        pg_engine, "SELECT position FROM artifact_events WHERE event_id = :e", e=diff.share_events[PERSON]
    )[0]["position"]
    assert _notices(pg_engine) == ["artifact_share"]
    assert [p["kind"] for p in live if p.get("kind") == "artifact_share"] == ["artifact_share"]
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "fallback"
    assert all(
        share_position not in b["event_positions"] for b in rows(pg_engine, "SELECT * FROM personal_agent_batches")
    )


def test_agent_delivery_racing_the_fallback_leaves_one_notice(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from src.personal_agent.delivery import deliver
    from src.personal_agent.notices import run_fallback

    _quiet(monkeypatch)
    pub = make_artifact(world)
    diff = _share(pub)
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool(
                    "message_owner",
                    "t1",
                    artifact_id=pub["id"],
                    event_ids=[diff.share_events[PERSON]],
                    text="Shared with you",
                )
            ),
            reply(text("done")),
        ],
    )
    run(batch)
    outbox = rows(pg_engine, "SELECT id FROM personal_agent_outbox")[0]
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_agent_notices SET due_at = now() - interval '1 minute'"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        delivered = pool.submit(deliver, outbox["id"])
        fell_back = pool.submit(run_fallback, datetime.now(UTC))
        results = (delivered.result(), fell_back.result())

    state = rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"]
    assert len(_notices(pg_engine)) == 1
    assert state == ("agent" if _notices(pg_engine) == ["personal_agent_message"] else "fallback")
    assert results[1] == int(state == "fallback")


def test_fallback_announces_a_share_lowered_before_it_at_the_current_level(world, pg_engine, monkeypatch):
    from src.personal_agent.batches import sweep
    from src.repositories import artifacts_repo
    from tests.db_pg._personal_agent_wake_util import OWNER

    _quiet(monkeypatch)
    pub = make_artifact(world)
    _share(pub, level="manage")
    with pg_engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, pub["id"], {PERSON: "read"}, actor_id=OWNER)

    sweep(datetime.now(UTC) + timedelta(minutes=10))

    assert _notices(pg_engine) == ["artifact_share"]
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "fallback"


def test_unknown_mention_notice_makes_the_mention_job_retry_without_sending(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from app.worker.kinds_artifact_mentions import run_mention_delivery
    from tests.db_pg._personal_agent_wake_util import OWNER

    _quiet(monkeypatch)
    pub = make_artifact(world)
    world.create_comment(actor={"id": OWNER}, artifact_id=pub["id"], body="@pw-person look", mentions=[PERSON])
    mention_id = rows(pg_engine, "SELECT id FROM artifact_comment_mentions")[0]["id"]
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE personal_agent_notices RENAME TO personal_agent_notices_away"))
    try:
        with pytest.raises(RuntimeError):
            run_mention_delivery({"mention_id": mention_id})
    finally:
        with pg_engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE personal_agent_notices_away RENAME TO personal_agent_notices"))
    assert _notices(pg_engine) == []

    run_mention_delivery({"mention_id": mention_id})
    assert _notices(pg_engine) == []
    assert rows(pg_engine, "SELECT delivered_at FROM artifact_comment_mentions")[0]["delivered_at"] is not None


def _conversation_posts(pg_engine):
    return rows(
        pg_engine,
        "SELECT m.client_msg_id, s.thread_agent_post_seq FROM chat_messages m "
        "JOIN chat_sessions s ON s.id = m.session_id WHERE starts_with(m.client_msg_id, 'personal_agent')",
    )


def _grant_chat():
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")


def _stage_share_message(world, pg_engine, monkeypatch):
    _grant_chat()
    pub = make_artifact(world)
    diff = _share(pub)
    batch = claim_batch()
    install_client(
        monkeypatch,
        [
            reply(
                tool(
                    "message_owner",
                    "t1",
                    artifact_id=pub["id"],
                    event_ids=[diff.share_events[PERSON]],
                    text="Shared with you",
                )
            ),
            reply(text("done")),
        ],
    )
    run(batch)
    return rows(pg_engine, "SELECT id FROM personal_agent_outbox")[0]


def test_conversation_delivery_rolls_back_whole_and_redelivers_once(world, pg_engine, monkeypatch):
    from src.personal_agent import conversation, delivery
    from src.personal_agent.batches import sweep

    _quiet(monkeypatch)
    monkeypatch.setattr(conversation, "enabled", lambda: True)
    outbox = _stage_share_message(world, pg_engine, monkeypatch)

    real_post = conversation.post
    attempts = []

    def crash_after_post(conn, session_id, key, content):
        result = real_post(conn, session_id, key, content)
        if not attempts:
            attempts.append(key)
            raise RuntimeError("crash between the post and the destination")
        return result

    monkeypatch.setattr(conversation, "post", crash_after_post)
    assert delivery.deliver(outbox["id"]) == {"deferred": "conversation_unavailable"}
    stored = rows(pg_engine, "SELECT inbox_state, target_session_id, target_client_msg_id FROM personal_agent_outbox")[
        0
    ]
    assert stored["inbox_state"] == "pending"
    assert stored["target_client_msg_id"] == f"personal_agent:{outbox['id']}"
    assert _conversation_posts(pg_engine) == []
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "open"

    monkeypatch.setattr(conversation, "enabled", lambda: False)
    assert delivery.deliver(outbox["id"]) == {"delivered": outbox["id"]}
    assert delivery.deliver(outbox["id"]) == {"skipped": "not_pending"}
    sweep(datetime.now(UTC) + timedelta(hours=1))

    posts = _conversation_posts(pg_engine)
    assert [(p["client_msg_id"], p["thread_agent_post_seq"]) for p in posts] == [(f"personal_agent:{outbox['id']}", 1)]
    assert _notices(pg_engine) == []
    assert rows(pg_engine, "SELECT state FROM personal_agent_notices")[0]["state"] == "agent"


def test_fallback_racing_conversation_delivery_leaves_one_notice(world, pg_engine, monkeypatch):
    import sqlalchemy as sa

    from src.personal_agent import conversation
    from src.personal_agent.delivery import deliver
    from src.personal_agent.notices import run_fallback

    _quiet(monkeypatch)
    monkeypatch.setattr(conversation, "enabled", lambda: True)
    outbox = _stage_share_message(world, pg_engine, monkeypatch)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_agent_notices SET due_at = now() - interval '1 minute'"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        delivered = pool.submit(deliver, outbox["id"])
        fell_back = pool.submit(run_fallback, datetime.now(UTC))
        delivered.result()
        fell_back.result()

    assert len(_conversation_posts(pg_engine)) == 1
    assert _notices(pg_engine) == []


def _posted_contents(pg_engine, prefix):
    return [
        row["content"]
        for row in rows(
            pg_engine,
            "SELECT content FROM chat_messages WHERE starts_with(client_msg_id, :prefix)",
            prefix=prefix,
        )
    ]


def test_agent_message_in_the_conversation_ends_with_the_artifact_link(world, pg_engine, monkeypatch):
    from src.personal_agent import conversation
    from src.personal_agent.delivery import deliver

    _quiet(monkeypatch)
    monkeypatch.setattr(conversation, "enabled", lambda: True)
    outbox = _stage_share_message(world, pg_engine, monkeypatch)

    assert deliver(outbox["id"]) == {"delivered": outbox["id"]}

    [content] = _posted_contents(pg_engine, "personal_agent:")
    assert content.startswith("Shared with you")
    assert content.endswith(")**")
    assert "**[Travel policy](https://hub.agnes.example.com/p/" in content
    assert "[Open]" not in content


def _fallback_into_conversation(monkeypatch):
    from src.personal_agent import conversation

    _quiet(monkeypatch)
    monkeypatch.setattr(conversation, "enabled", lambda: True)
    _grant_chat()


def test_share_fallback_in_the_conversation_names_who_shared_what(world, pg_engine, monkeypatch):
    from src.artifacts.share_notify import notify_new_grantees
    from src.personal_agent.notices import run_fallback

    _fallback_into_conversation(monkeypatch)
    pub = make_artifact(world)
    notify_new_grantees(pub, _share(pub), sharer={"id": "pw-owner", "name": "Owner"})

    assert run_fallback(datetime.now(UTC) + timedelta(minutes=10)) == 1

    [content] = _posted_contents(pg_engine, "personal_agent_notice:")
    assert content.startswith("**pw-owner** shared **[Travel policy](https://hub.agnes.example.com/p/")


def test_mention_fallback_in_the_conversation_links_straight_to_the_comment(world, pg_engine, monkeypatch):
    from src.personal_agent.notices import run_fallback

    _fallback_into_conversation(monkeypatch)
    pub = make_artifact(world)
    _mention(world, pg_engine, pub)

    assert run_fallback(datetime.now(UTC) + timedelta(hours=1)) == 1

    [content] = _posted_contents(pg_engine, "personal_agent_notice:")
    assert content.startswith("**pw-owner** mentioned you in **[Travel policy](https://hub.agnes.example.com/p/")
    assert "#rv-thread-" in content
    assert "look" in content
