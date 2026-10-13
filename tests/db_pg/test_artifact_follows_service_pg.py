from __future__ import annotations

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
    assert mention[0]["source_ref"] == thread["mentions"][0]["id"]
    assert [(e["audience"], e["target_user_id"], e["detail"]) for e in share] == [
        ("recipient", OTHER, {"level": "contribute"})
    ]


def test_event_rolls_back_with_the_write(env, pg_engine, monkeypatch):
    from src.artifacts.service import ArtifactsService

    pub = _artifact(env)
    before = len(_events(pg_engine, pub["id"]))
    real = ArtifactsService._record_head_event

    def record_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("write failed after the event")

    monkeypatch.setattr(ArtifactsService, "_record_head_event", staticmethod(record_then_fail))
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
