from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "or-owner"
PERSON = "or-person"
OTHER = "or-other"
ADMIN = "or-admin"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "personal_artifact_agent" else real(name)
    )


@pytest.fixture
def env(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    for uid in (OWNER, PERSON, OTHER, ADMIN):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    user_group_members_repo().add_member(ADMIN, admin_group["id"], source="system_seed")
    ensure_personal_agent(PERSON)
    ensure_personal_agent(ADMIN)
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


def _batch(pg_engine, user_id, batch_id="pab_test"):
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO personal_agent_batches (id, user_id, from_position, to_position) "
                "VALUES (:id, :u, 0, 1) ON CONFLICT DO NOTHING"
            ),
            {"id": batch_id, "u": user_id},
        )
    return batch_id


def _narrow(pg_engine, artifact_id):
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET instance_audience = 'shared' WHERE id = :id"), {"id": artifact_id})


def test_owner_reads_respect_revoked_access_and_hidden_threads(env, pg_engine):
    from src.personal_agent.owner_reads import OwnerReadError, OwnerReads, deps_still_valid

    pub = _artifact(env)
    mine = env.create_comment(actor={"id": PERSON}, artifact_id=pub["id"], body="My question")
    env.create_comment(actor={"id": OTHER}, artifact_id=pub["id"], body="Someone else's remark")
    reads = OwnerReads(PERSON, _batch(pg_engine, PERSON))

    assert "Economy class" in reads.read(pub["id"])["content"]
    assert len(reads.comments(pub["id"])) == 2

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET comments_visible = FALSE WHERE id = :id"), {"id": pub["id"]})
    visible = reads.comments(pub["id"])
    assert [row["thread_id"] for row in visible] == [mine["id"]]
    assert not deps_still_valid(PERSON, reads.deps_for(pub["id"]))

    _narrow(pg_engine, pub["id"])
    for call in (reads.get, reads.read, reads.versions, reads.comments):
        with pytest.raises(OwnerReadError) as refused:
            call(pub["id"])
        assert refused.value.code == "not_found"
    assert not deps_still_valid(PERSON, reads.deps_for(pub["id"]))


def test_owner_reads_ignore_admin_godmode(env, pg_engine):
    from src.personal_agent.owner_reads import OwnerReadError, OwnerReads

    pub = _artifact(env, instance_audience="shared")
    reads = OwnerReads(ADMIN, _batch(pg_engine, ADMIN, "pab_admin"))

    with pytest.raises(OwnerReadError) as refused:
        reads.get(pub["id"])
    assert refused.value.code == "not_found"


def test_owner_reads_stop_when_paused(env, pg_engine):
    from src.personal_agent.owner_reads import OwnerReadError, OwnerReads
    from src.repositories import personal_agents_repo

    pub = _artifact(env)
    reads = OwnerReads(PERSON, _batch(pg_engine, PERSON))
    assert reads.get(pub["id"])["head_version"] == 1

    personal_agents_repo().set_state(PERSON, "paused", "user")
    with pytest.raises(OwnerReadError) as refused:
        reads.get(pub["id"])
    assert refused.value.code == "paused"


def test_deps_cover_the_replies_read_and_fail_when_one_is_gone(env, pg_engine):
    from src.personal_agent.owner_reads import OwnerReads, deps_still_valid
    from src.repositories import artifact_comments_repo

    pub = _artifact(env)
    thread = env.create_comment(actor={"id": OTHER}, artifact_id=pub["id"], body="A remark")
    reply = artifact_comments_repo().add_reply(thread["id"], body="A reply", author_user_id=OTHER)
    reads = OwnerReads(PERSON, _batch(pg_engine, PERSON))
    reads.comments(pub["id"])

    assert reads.deps_for(pub["id"])[0]["reply_ids"] == [reply["id"]]
    assert deps_still_valid(PERSON, reads.deps_for(pub["id"]))

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_comment_replies WHERE id = :id"), {"id": reply["id"]})
    assert not deps_still_valid(PERSON, reads.deps_for(pub["id"]))


def test_deps_fail_when_a_read_thread_was_withdrawn(env, pg_engine):
    from src.artifacts.service import WITHDRAWN_NOTE
    from src.personal_agent.owner_reads import OwnerReads, deps_still_valid

    pub = _artifact(env)
    thread = env.create_comment(actor={"id": OTHER}, artifact_id=pub["id"], body="A remark")
    reads = OwnerReads(PERSON, _batch(pg_engine, PERSON))
    reads.comments(pub["id"])
    assert deps_still_valid(PERSON, reads.deps_for(pub["id"]))

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_comment_threads SET status = 'dismissed', status_note = :note WHERE id = :id"),
            {"id": thread["id"], "note": WITHDRAWN_NOTE},
        )
    assert not deps_still_valid(PERSON, reads.deps_for(pub["id"]))
