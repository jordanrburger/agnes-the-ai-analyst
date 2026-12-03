from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "fw-owner"
READER = "fw-reader"
OTHER = "fw-other"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "personal_artifact_agent" else real(name)
    )
    return state


@pytest.fixture
def env(state_backend, monkeypatch, pg_engine, switch):
    _skip_unless_pg(state_backend)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, READER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    from src.artifacts.service import service

    return service()


def _artifact(svc, **over):
    kwargs = {
        "actor": {"id": OWNER},
        "title": "Travel policy",
        "content": {"markdown": "# Travel policy\n\nEconomy class for flights under 6 hours.\n"},
        "visibility": "instance",
        "instance_audience": "everyone",
        "reader_menu": True,
        "password": None,
        "design_system_ref": None,
    }
    kwargs.update(over)
    return svc.create(**kwargs)


def _events(pg_engine, artifact_id, kind=None):
    query = "SELECT * FROM artifact_events WHERE artifact_id = :a"
    params = {"a": artifact_id}
    if kind:
        query += " AND kind = :k"
        params["k"] = kind
    with pg_engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(query + " ORDER BY id"), params).mappings()]


def test_status_event_only_on_real_transition(env, pg_engine):
    pub = _artifact(env)
    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], status="final")
    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], status="final")

    events = _events(pg_engine, pub["id"], "status")
    assert len(events) == 1
    assert events[0]["detail"] == {"from_status": "draft", "to_status": "final"}
    assert events[0]["audience"] == "followers" and events[0]["actor_user_id"] == OWNER


def test_status_events_leave_the_feed_while_the_instance_does_not_use_draft_final(env, monkeypatch):
    from app import switches
    from src.artifacts.events import assign_positions
    from src.artifacts.feed import authorized_feed
    from src.artifacts.follows import follow_manual
    from src.repositories import users_repo

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_status" else real(name))
    pub = _artifact(env)
    assign_positions()
    follow_manual(READER, pub["id"])
    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], status="final")
    assign_positions()
    reader = {**users_repo().get_by_id(READER), "is_admin": False}

    assert "status" in [e["kind"] for e in authorized_feed(reader, after=0, limit=50)["events"]]
    state["on"] = False
    assert "status" not in [e["kind"] for e in authorized_feed(reader, after=0, limit=50)["events"]]


def test_reply_event_carries_thread_reply_and_human_actor(env, pg_engine):
    pub = _artifact(env)
    thread = env.create_comment(actor={"id": READER}, artifact_id=pub["id"], body="Is this current?")
    reply = env.reply(
        actor={"id": OTHER, "agent_id": "agt_helper"}, artifact_id=pub["id"], thread_id=thread["id"], body="Yes."
    )

    replied = [e for e in _events(pg_engine, pub["id"], "comment") if e["detail"]["comment_action"] == "replied"]
    assert len(replied) == 1
    assert replied[0]["thread_id"] == thread["id"] and replied[0]["comment_id"] == reply["id"]
    assert replied[0]["actor_user_id"] == OTHER and replied[0]["actor_agent_id"] == "agt_helper"


def test_mention_and_share_events_are_recipient_only(env, pg_engine):
    from app.api.sharing import add_artifact_user_grant

    pub = _artifact(env)
    thread = env.create_comment(actor={"id": READER}, artifact_id=pub["id"], body="Look", mentions=[OTHER])
    add_artifact_user_grant(pub["id"], OTHER, "contribute", actor={"id": OWNER})

    mention = _events(pg_engine, pub["id"], "mention")
    share = _events(pg_engine, pub["id"], "share")
    assert [(e["audience"], e["target_user_id"], e["thread_id"]) for e in mention] == [
        ("recipient", OTHER, thread["id"])
    ]
    assert mention[0]["source_ref"]
    assert [(e["audience"], e["target_user_id"], e["detail"]) for e in share] == [
        ("recipient", OTHER, {"level": "contribute"})
    ]


def test_event_rolls_back_with_the_write(env, pg_engine, monkeypatch):
    from src.artifacts.service import ArtifactsService

    pub = _artifact(env)
    before = len(_events(pg_engine, pub["id"]))
    real = ArtifactsService._record_version_event

    def record_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("write failed after the event")

    monkeypatch.setattr(ArtifactsService, "_record_version_event", staticmethod(record_then_fail))
    with pytest.raises(RuntimeError):
        env.submit_version(
            actor={"id": OWNER, "level": "owner"},
            artifact_id=pub["id"],
            content={"markdown": "# Travel policy\n\nBusiness class for long flights.\n"},
            base_version=1,
            note=None,
            title=None,
            design_system_ref=None,
        )

    assert len(_events(pg_engine, pub["id"])) == before


def test_out_of_order_commit_gets_later_position(env, pg_engine):
    from src.artifacts.events import assign_positions
    from src.repositories import artifact_events_repo

    pub = _artifact(env)
    repo = artifact_events_repo()
    template = {"artifact_id": pub["id"], "kind": "version", "audience": "followers", "detail": {}}

    slow = pg_engine.connect()
    slow_tx = slow.begin()
    slow_id = repo.insert(slow, template)
    with pg_engine.begin() as fast:
        fast_id = repo.insert(fast, template)
    assign_positions()
    slow_tx.commit()
    slow.close()
    assign_positions()

    with pg_engine.connect() as conn:
        positions = dict(
            conn.execute(
                sa.text("SELECT event_id, position FROM artifact_events WHERE event_id = ANY(:ids)"),
                {"ids": [slow_id, fast_id]},
            ).all()
        )
    assert positions[slow_id] > positions[fast_id]


NAVIGATION = {"sec-fetch-mode": "navigate", "sec-fetch-dest": "document", "sec-fetch-user": "?1"}


def _follows(pg_engine, user_id):
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT * FROM artifact_follows WHERE user_id = :u ORDER BY artifact_id"), {"u": user_id}
        ).mappings()
        return {r["artifact_id"]: dict(r) for r in rows}


def _follow(user_ids, artifact_id, source, actor=None, now=None):
    from src.artifacts.follows import follow_from_interaction
    from src.repositories import artifact_follows_repo

    with artifact_follows_repo().engine.begin() as conn:
        return follow_from_interaction(
            conn,
            user_ids=user_ids,
            artifact_id=artifact_id,
            source=source,
            actor=actor if actor is not None else {"id": OWNER},
            now=now,
        )


def test_comment_creates_follow_for_author_and_mentioned(env, pg_engine):
    pub = _artifact(env)
    env.create_comment(actor={"id": READER}, artifact_id=pub["id"], body="Look", mentions=[OTHER])

    assert _follows(pg_engine, READER)[pub["id"]]["source"] == "comment"
    mentioned = _follows(pg_engine, OTHER)[pub["id"]]
    assert mentioned["source"] == "mention" and mentioned["state"] == "active"


def test_creator_and_publisher_follow(env, pg_engine):
    from app.api.sharing import add_artifact_user_grant

    pub = _artifact(env)
    assert _follows(pg_engine, OWNER)[pub["id"]]["source"] == "created"

    add_artifact_user_grant(pub["id"], OTHER, "manage", actor={"id": OWNER})
    assert _follows(pg_engine, OTHER)[pub["id"]]["source"] == "share"
    env.submit_version(
        actor={"id": OTHER, "level": "manage"},
        artifact_id=pub["id"],
        content={"markdown": "# Travel policy\n\nEconomy class for flights under 5 hours.\n"},
        base_version=1,
        note=None,
        title=None,
        design_system_ref=None,
    )
    assert _follows(pg_engine, OTHER)[pub["id"]]["source"] == "published"


def test_open_follow_expires_unless_reinforced(env, pg_engine):
    from datetime import UTC, datetime, timedelta

    from src.repositories import artifact_follows_repo

    pub = _artifact(env)
    opened_at = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    _follow([READER, OTHER], pub["id"], "open", now=opened_at)
    _follow([OTHER], pub["id"], "comment", now=opened_at + timedelta(days=1))

    later = opened_at + timedelta(days=15)
    repo = artifact_follows_repo()
    assert _follows(pg_engine, READER)[pub["id"]]["expires_at"] == opened_at + timedelta(days=14)
    assert repo.list_for_user(READER, now=later, states=("active",)) == []
    assert [row["artifact_id"] for row in repo.list_for_user(OTHER, now=later, states=("active",))] == [pub["id"]]


def test_agent_credentials_never_create_follows(env, pg_engine):
    from app.auth.session_principal import AgentPrincipal

    pub = _artifact(env)
    shapes = [
        AgentPrincipal(
            session_id="s1", agent_id="agt_1", owner_user_id=READER, owner_email="r@example.com", intersection={}
        ),
        {"id": READER, "principal": object()},
        {"id": READER, "agent_id": "agt_1"},
        {"id": READER, "pat_kind": "agent_pat"},
    ]
    for shape in shapes:
        assert _follow([READER], pub["id"], "comment", actor=shape) == {READER: "skipped_agent"}
    assert _follows(pg_engine, READER) == {}


def test_public_link_only_reader_does_not_follow(env, pg_engine):
    from src.artifacts.follows import follow_on_open

    pub = _artifact(env, instance_audience="shared")
    artifact = env.repo.get(pub["id"])
    stranger = {"id": OTHER}
    assert (
        follow_on_open(headers=NAVIGATION, actor={"id": OTHER}, user=stranger, artifact=artifact, read_only=False)
        is None
    )
    assert _follows(pg_engine, OTHER) == {}

    owner = {"id": OWNER}
    assert (
        follow_on_open(headers=NAVIGATION, actor={"id": OWNER}, user=owner, artifact=artifact, read_only=False)
        == "refreshed"
    )
    without_user_activation = {k: v for k, v in NAVIGATION.items() if k != "sec-fetch-user"}
    for headers in (
        {},
        without_user_activation,
        {**NAVIGATION, "sec-purpose": "prefetch"},
        {**NAVIGATION, "origin": "null"},
    ):
        assert (
            follow_on_open(headers=headers, actor={"id": OWNER}, user=owner, artifact=artifact, read_only=False) is None
        )


def test_cap_skips_and_records_skipped_limit(env, pg_engine, monkeypatch):
    import app.instance_config as ic

    real = ic.get_value
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *keys, default=None: (
            2 if keys == ("artifacts", "follows", "max_per_user") else real(*keys, default=default)
        ),
    )
    first, second, third = (_artifact(env, title=f"Policy {n}") for n in range(3))
    for pub in (first, second):
        _follow([READER], pub["id"], "comment")

    assert _follow([READER], third["id"], "comment") == {READER: "skipped_limit"}
    assert _follow([READER], first["id"], "reply") == {READER: "refreshed"}
    states = {artifact_id: row["state"] for artifact_id, row in _follows(pg_engine, READER).items()}
    assert states == {first["id"]: "active", second["id"]: "active", third["id"]: "skipped_limit"}


def test_concurrent_follows_respect_cap(env, pg_engine, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import app.instance_config as ic

    real = ic.get_value
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *keys, default=None: (
            1 if keys == ("artifacts", "follows", "max_per_user") else real(*keys, default=default)
        ),
    )
    artifacts = [_artifact(env, title=f"Policy {n}") for n in range(4)]
    barrier = threading.Barrier(len(artifacts))

    def follow(artifact_id):
        barrier.wait()
        return _follow([READER], artifact_id, "comment")[READER]

    with ThreadPoolExecutor(max_workers=len(artifacts)) as pool:
        results = list(pool.map(follow, [pub["id"] for pub in artifacts]))

    assert sorted(results) == ["followed"] + ["skipped_limit"] * 3
    assert sum(row["state"] == "active" for row in _follows(pg_engine, READER).values()) == 1


def test_backfill_takes_30_days_once_and_survives_retry(env, pg_engine, switch):
    from datetime import UTC, datetime

    from src.artifacts.follows import backfill_follows
    from src.repositories import personal_agent_settings_repo

    switch["on"] = False
    recent = _artifact(env)
    old = _artifact(env)
    recent_thread = env.create_comment(actor={"id": READER}, artifact_id=recent["id"], body="Recent question")
    old_thread = env.create_comment(actor={"id": READER}, artifact_id=old["id"], body="Old question")
    with pg_engine.begin() as conn:
        for thread, days in ((recent_thread, 10), (old_thread, 40)):
            conn.execute(
                sa.text(
                    "UPDATE artifact_comment_threads SET created_at = CURRENT_TIMESTAMP - make_interval(days => :d) "
                    "WHERE id = :id"
                ),
                {"d": days, "id": thread["id"]},
            )
    switch["on"] = True
    seed = _artifact(env)
    _follow([READER], seed["id"], "open")
    assert list(_follows(pg_engine, READER)) == [seed["id"]]

    assert backfill_follows(READER, days=30, now=datetime.now(UTC)) == 1
    followed = _follows(pg_engine, READER)
    assert set(followed) == {seed["id"], recent["id"]} and followed[recent["id"]]["source"] == "comment"
    assert personal_agent_settings_repo().get(READER)["backfill_state"] == "done"

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE personal_agent_settings SET backfill_state = 'running' WHERE user_id = :u"), {"u": READER}
        )
    assert backfill_follows(READER, days=30, now=datetime.now(UTC)) == 0
    assert set(_follows(pg_engine, READER)) == {seed["id"], recent["id"]}


def test_backfill_records_candidates_over_the_cap_as_skipped(env, pg_engine, switch, monkeypatch):
    from datetime import UTC, datetime

    from src.artifacts.follows import backfill_follows

    switch["on"] = False
    commented = [_artifact(env) for _ in range(3)]
    for artifact in commented:
        env.create_comment(actor={"id": READER}, artifact_id=artifact["id"], body="A question")
    switch["on"] = True
    seed = _artifact(env)
    _follow([READER], seed["id"], "open")
    _cap_two(monkeypatch)

    assert backfill_follows(READER, days=30, now=datetime.now(UTC)) == 1
    states = {aid: row["state"] for aid, row in _follows(pg_engine, READER).items() if aid != seed["id"]}
    assert sorted(states.values()) == ["active", "skipped_limit", "skipped_limit"]


def _cap_two(monkeypatch):
    import app.instance_config as ic

    real = ic.get_value
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *keys, default=None: (
            2 if keys == ("artifacts", "follows", "max_per_user") else real(*keys, default=default)
        ),
    )


def test_expired_follow_cannot_bypass_cap(env, pg_engine, monkeypatch):
    from datetime import UTC, datetime, timedelta

    _cap_two(monkeypatch)
    first, second, third = (_artifact(env, title=f"Policy {n}") for n in range(3))
    _follow([READER], first["id"], "open")
    _follow([READER], second["id"], "comment")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_follows SET expires_at = :past WHERE user_id = :u AND artifact_id = :a"),
            {"past": datetime.now(UTC) - timedelta(days=1), "u": READER, "a": first["id"]},
        )
    assert _follow([READER], third["id"], "comment") == {READER: "followed"}

    assert _follow([READER], first["id"], "open") == {READER: "skipped_limit"}
    rows = _follows(pg_engine, READER)
    assert rows[first["id"]]["state"] == "skipped_limit"
    assert sum(row["state"] == "active" for row in rows.values()) == 2


def test_manual_follow_of_expired_follow_respects_cap(env, pg_engine, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.artifacts.errors import ArtifactError
    from src.artifacts.follows import follow_manual

    _cap_two(monkeypatch)
    first, second, third = (_artifact(env, title=f"Policy {n}") for n in range(3))
    _follow([READER], first["id"], "open")
    _follow([READER], second["id"], "comment")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_follows SET expires_at = :past WHERE user_id = :u AND artifact_id = :a"),
            {"past": datetime.now(UTC) - timedelta(days=1), "u": READER, "a": first["id"]},
        )
    follow_manual(READER, third["id"])

    with pytest.raises(ArtifactError) as raised:
        follow_manual(READER, first["id"])
    assert raised.value.code == "follow_limit_reached"


def test_manual_follow_enqueues_provisioning(env, pg_engine):
    from src.artifacts.follows import follow_manual

    pub = _artifact(env)
    follow_manual(READER, pub["id"])

    with pg_engine.connect() as conn:
        queued = conn.execute(sa.text("SELECT payload_json FROM jobs WHERE kind = 'personal-agent-provision'")).all()
    assert READER in [json.loads(row[0])["user_id"] for row in queued]


def test_unfollow_cancels_earlier_recipient_events_but_not_later_ones(env, pg_engine):
    from app.api.sharing import add_artifact_user_grant
    from src.artifacts.events import assign_positions
    from src.artifacts.follows import unfollow
    from src.repositories import artifact_events_repo

    pub = _artifact(env)
    assign_positions()
    add_artifact_user_grant(pub["id"], OTHER, "contribute", actor={"id": OWNER})
    assign_positions()
    repo = artifact_events_repo()
    assert [e["kind"] for e in repo.candidates_for_user(OTHER, after_position=0, scan_limit=100)] == ["share"]

    assert unfollow(OTHER, pub["id"])
    assert repo.candidates_for_user(OTHER, after_position=0, scan_limit=100) == []

    env.create_comment(actor={"id": READER}, artifact_id=pub["id"], body="Look", mentions=[OTHER])
    assign_positions()
    assert [e["kind"] for e in repo.candidates_for_user(OTHER, after_position=0, scan_limit=100)] == ["mention"]


def test_publishing_while_pinned_records_a_version_event_without_head_move(env, pg_engine):
    pub = _artifact(env)
    env.set_head(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], mode="pinned", number=1)
    before = len(_events(pg_engine, pub["id"], "version"))
    env.submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=pub["id"],
        content={"markdown": "# Travel policy\n\nBusiness class for long flights.\n"},
        base_version=1,
        note=None,
        title=None,
        design_system_ref=None,
    )

    events = _events(pg_engine, pub["id"], "version")
    assert len(events) == before + 1
    assert events[-1]["detail"] == {"version": 2, "head_moved": False}


def test_trash_and_restore_record_no_status_events(env, pg_engine):
    pub = _artifact(env)
    env.trash(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"])
    env.restore(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"])
    assert _events(pg_engine, pub["id"], "status") == []

    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], status="final")
    assert len(_events(pg_engine, pub["id"], "status")) == 1


def test_event_committed_after_follow_began_is_delivered(env, pg_engine):
    from src.artifacts.events import assign_positions
    from src.repositories import artifact_events_repo

    pub = _artifact(env)
    repo = artifact_events_repo()
    assign_positions()
    with pg_engine.begin() as conn:
        repo.insert(conn, {"artifact_id": pub["id"], "kind": "version", "audience": "followers", "detail": {}})
    _follow([READER], pub["id"], "comment")
    assign_positions()

    kinds = [e["kind"] for e in repo.candidates_for_user(READER, after_position=0, scan_limit=100)]
    assert "version" in kinds


def test_backfill_waits_for_a_committed_follow(env, pg_engine):
    from datetime import UTC, datetime

    from src.artifacts.follows import backfill_follows
    from src.repositories import personal_agent_settings_repo

    with pg_engine.begin() as conn:
        personal_agent_settings_repo().get_in(conn, READER)
    assert backfill_follows(READER, days=30, now=datetime.now(UTC)) == 0
    with pg_engine.begin() as conn:
        assert personal_agent_settings_repo().get_in(conn, READER)["backfill_state"] == "pending"


def test_navigation_carrying_authorization_does_not_follow(env, pg_engine):
    from src.artifacts.follows import follow_on_open

    pub = _artifact(env)
    artifact = env.repo.get(pub["id"])
    owner = {"id": OWNER}
    headers = {**NAVIGATION, "authorization": "Bearer pat"}
    assert follow_on_open(headers=headers, actor=owner, user=owner, artifact=artifact, read_only=False) is None


def test_person_outside_the_audience_gets_no_follow_but_their_actions_still_record_events(env, pg_engine, monkeypatch):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.follows import follow_manual
    from src.repositories import user_group_members_repo, user_groups_repo
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    muted = user_groups_repo().create(name="Contractors", created_by="admin1")
    user_group_members_repo().add_member(OTHER, muted["id"], source="admin", added_by="admin1")
    setting_overrides(monkeypatch)["exclude_groups"] = ["contractors"]
    pub = _artifact(env)

    env.create_comment(actor={"id": READER}, artifact_id=pub["id"], body="Look", mentions=[OTHER])
    env.create_comment(actor={"id": OTHER}, artifact_id=pub["id"], body="Seen")

    assert pub["id"] in _follows(pg_engine, READER)
    assert _follows(pg_engine, OTHER) == {}
    assert len(_events(pg_engine, pub["id"], "comment")) == 2
    with pytest.raises(ArtifactError) as raised:
        follow_manual(OTHER, pub["id"])
    assert raised.value.code == "personal_artifact_agent_not_available"
    with pg_engine.connect() as conn:
        queued = [json.loads(row[0]).get("user_id") for row in conn.execute(sa.text("SELECT payload_json FROM jobs"))]
    assert OTHER not in queued


def test_backfill_skipped_while_excluded_runs_after_reinclusion(env, pg_engine, monkeypatch):
    from datetime import UTC, datetime

    from src.artifacts.follows import backfill_follows, run_maintenance_job
    from src.repositories import personal_agent_settings_repo, user_group_members_repo, user_groups_repo
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    seed = _artifact(env)
    _follow([READER], seed["id"], "open")
    muted = user_groups_repo().create(name="Muted", created_by="admin1")
    user_group_members_repo().add_member(READER, muted["id"], source="admin", added_by="admin1")
    settings = setting_overrides(monkeypatch)
    settings["exclude_groups"] = ["Muted"]

    assert backfill_follows(READER, days=30, now=datetime.now(UTC)) == 0
    assert personal_agent_settings_repo().get(READER)["backfill_state"] == "pending"

    settings["exclude_groups"] = []
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM jobs WHERE kind = 'artifact-follow-backfill'"))
    run_maintenance_job({})
    with pg_engine.connect() as conn:
        queued = [
            json.loads(row[0]).get("user_id")
            for row in conn.execute(sa.text("SELECT payload_json FROM jobs WHERE kind = 'artifact-follow-backfill'"))
        ]
    assert READER in queued
    backfill_follows(READER, days=30, now=datetime.now(UTC))
    assert personal_agent_settings_repo().get(READER)["backfill_state"] == "done"
