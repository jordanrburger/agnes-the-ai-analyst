from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

OWNER_ID = "analyst1"
READER_ID = "other1"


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
def env(state_backend, seeded_app_both, switch):
    return {
        "c": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "admin": _auth(seeded_app_both["admin_token"]),
        "reader": _auth(_other_user(state_backend)),
    }


def _create(env, **extra) -> dict:
    body = {"markdown": "# Travel policy\n\nv1", "instance_audience": "everyone", **extra}
    r = env["c"].post("/api/artifacts", json=body, headers=env["owner"])
    assert r.status_code == 201, r.text
    from src.artifacts.events import assign_positions

    assign_positions()
    return r.json()


def _follow(env, pub, who="reader") -> None:
    r = env["c"].post("/api/me/artifact-follows", json={"artifact": pub["id"]}, headers=env[who])
    assert r.status_code == 201, r.text


def _publish(pub_id: str, markdown: str = "# Travel policy\n\nv2") -> None:
    from src.artifacts.service import service

    service().submit_version(
        actor={"id": OWNER_ID, "level": "owner"},
        artifact_id=pub_id,
        content={"markdown": markdown},
        base_version=1,
        note=None,
        title=None,
        design_system_ref=None,
    )


def _feed(env, who="reader", after=0) -> dict:
    from src.artifacts.events import assign_positions

    assign_positions()
    r = env["c"].get(f"/api/me/artifact-events?after={after}", headers=env[who])
    assert r.status_code == 200, r.text
    return r.json()


def _sql(pg_engine, statement: str, **params) -> None:
    with pg_engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def test_feed_excludes_own_actions_and_unreadable_artifacts(env, pg_engine):
    from src.artifacts.service import service

    kept, hidden = _create(env), _create(env)
    _follow(env, kept)
    _follow(env, hidden)
    _publish(kept["id"])
    _publish(hidden["id"])
    service().create_comment(actor={"id": READER_ID}, artifact_id=kept["id"], body="My own note")
    _sql(pg_engine, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=hidden["id"])

    events = _feed(env)["events"]
    assert [(e["kind"], e["artifact_id"], e["actor_user_id"]) for e in events] == [("version", kept["id"], OWNER_ID)]
    assert all("body" not in e for e in events)


def test_feed_hides_events_on_hidden_or_deleted_threads(env, pg_engine):
    from src.artifacts.service import service
    from src.repositories import artifact_comments_repo

    pub = _create(env)
    _follow(env, pub)
    owner = {"id": OWNER_ID, "level": "owner"}
    service().create_comment(actor=owner, artifact_id=pub["id"], body="Plain note")
    service().create_comment(actor=owner, artifact_id=pub["id"], body="For you", mentions=[READER_ID])
    gone = service().create_comment(actor=owner, artifact_id=pub["id"], body="Soon deleted")

    assert {e["kind"] for e in _feed(env)["events"]} == {"comment", "mention"}

    artifact_comments_repo().delete_thread(gone["id"])
    _sql(pg_engine, "UPDATE artifacts SET comments_visible = FALSE WHERE id = :id", id=pub["id"])
    page = _feed(env)
    assert page["events"] == [] and page["next_after"] > 0


def test_recipient_events_reach_only_the_recipient(env):
    from app.api.sharing import add_artifact_user_grant

    pub = _create(env, instance_audience="shared")
    add_artifact_user_grant(pub["id"], READER_ID, "contribute", actor={"id": OWNER_ID})

    shared = _feed(env)["events"]
    assert [(e["kind"], e["audience"]) for e in shared] == [("share", "recipient")]
    assert _feed(env, who="admin")["events"] == []


def test_feed_advances_past_fully_filtered_pages(env, pg_engine):
    pub = _create(env)
    _follow(env, pub)
    _publish(pub["id"])
    _sql(pg_engine, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=pub["id"])

    first = _feed(env)
    assert first["events"] == [] and first["next_after"] > 0
    assert _feed(env, after=first["next_after"])["next_after"] == first["next_after"]


def test_unfollow_cancels_undelivered_events(env):
    pub = _create(env)
    _follow(env, pub)
    _publish(pub["id"])
    removed = env["c"].delete(f"/api/me/artifact-follows/{pub['id']}", headers=env["reader"])
    assert removed.status_code == 204

    assert _feed(env)["events"] == []
    listed = env["c"].get("/api/me/artifact-follows", headers=env["reader"]).json()
    assert listed["follows"] == []


def test_agent_credential_refused_on_reads(env):
    from app.auth.dependencies import get_current_user

    agent_user = {"id": OWNER_ID, "email": "analyst@test.com", "pat_kind": "agent_pat"}
    env["c"].app.dependency_overrides[get_current_user] = lambda: agent_user
    for path in ("/api/me/artifact-follows", "/api/me/artifact-events", "/api/me/artifact-updates/settings"):
        r = env["c"].get(path)
        assert r.status_code == 403, path
        assert r.json()["detail"]["error"] == "follow_requires_user_credential"


def test_feature_off_answers_409(env, switch):
    switch["on"] = False
    for path in ("/api/me/artifact-follows", "/api/me/artifact-events", "/api/me/artifact-updates/settings"):
        r = env["c"].get(path, headers=env["reader"])
        assert r.status_code == 409, path
        assert r.json()["detail"]["error"] == "personal_artifact_agent_disabled"


def test_person_outside_the_audience_answers_409_not_available(env, monkeypatch):
    from src.repositories import user_group_members_repo, user_groups_repo
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    pilot = user_groups_repo().create(name="Pilot", created_by="admin1")
    user_group_members_repo().add_member(OWNER_ID, pilot["id"], source="admin", added_by="admin1")
    setting_overrides(monkeypatch)["include_groups"] = ["Pilot"]
    pub = _create(env)

    for path in ("/api/me/artifact-follows", "/api/me/artifact-events", "/api/me/artifact-updates"):
        r = env["c"].get(path, headers=env["reader"])
        assert r.status_code == 409, path
        assert r.json()["detail"]["error"] == "personal_artifact_agent_not_available"
        assert r.json()["detail"]["reason"] == "audience"
    refused = env["c"].post("/api/me/artifact-follows", json={"artifact": pub["id"]}, headers=env["reader"])
    assert refused.status_code == 409
    assert env["c"].get("/api/me/artifact-follows", headers=env["owner"]).status_code == 200


def test_feed_does_not_show_hidden_thread_to_admin_follower(env, pg_engine):
    from src.artifacts.service import service

    pub = _create(env)
    _follow(env, pub, who="admin")
    _sql(pg_engine, "UPDATE artifacts SET comments_visible = FALSE WHERE id = :id", id=pub["id"])
    service().create_comment(actor={"id": OWNER_ID, "level": "owner"}, artifact_id=pub["id"], body="Private note")

    assert [e for e in _feed(env, who="admin")["events"] if e["kind"] == "comment"] == []


def test_missed_report_only_for_own_events(env, pg_engine):
    pub = _create(env)
    with pg_engine.connect() as conn:
        mine = conn.execute(
            sa.text("SELECT event_id FROM artifact_events WHERE artifact_id = :a ORDER BY id LIMIT 1"), {"a": pub["id"]}
        ).scalar_one()
    _sql(
        pg_engine,
        "INSERT INTO personal_agent_dispositions (id, user_id, batch_id, event_id, disposition) "
        "VALUES ('pds_1', :uid, 'pab_1', :eid, 'unimportant')",
        uid=READER_ID,
        eid=mine,
    )
    c = env["c"]

    stranger = c.post("/api/me/artifact-updates/missed", json={"event_id": mine}, headers=env["owner"])
    unknown = c.post("/api/me/artifact-updates/missed", json={"event_id": "evt_nope"}, headers=env["reader"])
    assert (stranger.status_code, unknown.status_code) == (404, 404)
    assert c.get("/api/me/artifact-updates", headers=env["reader"]).json()["missed_reports"] == 0

    first = c.post("/api/me/artifact-updates/missed", json={"event_id": mine}, headers=env["reader"])
    again = c.post("/api/me/artifact-updates/missed", json={"event_id": mine}, headers=env["reader"])
    assert (first.status_code, first.json()["already_reported"]) == (201, False)
    assert again.json()["already_reported"] is True
    assert c.get("/api/me/artifact-updates", headers=env["reader"]).json()["missed_reports"] == 1


def test_digest_schedule_inherits_the_instance_default_until_set_and_resets_with_null(env, monkeypatch):
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    setting_overrides(monkeypatch).update(default_digest_time="07:15", default_timezone="Europe/Prague")
    c, path = env["c"], "/api/me/artifact-updates/settings"

    inherited = c.get(path, headers=env["reader"]).json()
    assert (inherited["digest_local_time"], inherited["digest_local_time_source"]) == ("07:15", "instance_default")
    assert (inherited["timezone"], inherited["timezone_source"]) == ("Europe/Prague", "instance_default")

    own = c.patch(path, json={"digest_local_time": "11:00"}, headers=env["reader"]).json()
    assert (own["digest_local_time"], own["digest_local_time_source"]) == ("11:00", "personal")
    assert own["timezone_source"] == "instance_default"

    bad = c.patch(path, json={"digest_local_time": "24:00"}, headers=env["reader"])
    assert (bad.status_code, bad.json()["detail"]["error"]) == (400, "invalid_digest_time")

    reset = c.patch(path, json={"digest_local_time": None}, headers=env["reader"]).json()
    assert (reset["digest_local_time"], reset["digest_local_time_source"]) == ("07:15", "instance_default")
