from __future__ import annotations

from datetime import UTC, datetime

import pytest
import yaml

from tests.db_pg._issue_helpers import add_comment, auth, file_report
from tests.issue_connector.fake_connector import FakeConnector

pytestmark = pytest.mark.pg_only

ANA = {"user_id": "U1", "name": "Ana"}
BOT = {"user_id": "UB", "name": "The fake connector"}
MEMBER = {"user_id": "UM", "name": "Member", "email": "member@test.com"}


def _features(tmp_path, monkeypatch, **flags: bool) -> None:
    from app import instance_config

    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": flags}))
    monkeypatch.setattr(instance_config, "_instance_config", None)


@pytest.fixture
def env(seeded_app_both, tmp_path, monkeypatch):
    _features(tmp_path, monkeypatch, issue_connectors=True)
    s = seeded_app_both
    client, admin = s["client"], auth(s["admin_token"])
    body = {"name": "The fake connector", "opens_threads": True, "match_email_domains": ["test.com"]}
    created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
    assert created.status_code == 201, created.text
    return {
        **s,
        "admin": admin,
        "connector": created.json()["connector"],
        "fake": FakeConnector(client, created.json()["token"]["token"]),
        "flags": lambda **f: _features(tmp_path, monkeypatch, **f),
    }


def _comment(env, issue_id: str, body: str, as_: str = "analyst_token") -> None:
    add_comment(env["client"], issue_id, env[as_], body)


def _file_in_agnes(env, title: str) -> str:
    return str(file_report(env["client"], env["analyst_token"], title=title)["id"])


def _tracker_push(issue_id: str, *, status: str = "open", comments: tuple[str, ...] = ()) -> None:
    from src.repositories import issue_reports_repo

    now = datetime.now(UTC)
    issue_reports_repo().apply_external_change(
        issue_id,
        status=status,
        external_key="SUP-1",
        external_category="Bug",
        external_updated_at=now,
        comments=[
            {"id": f"c{i}", "author_kind": "support", "author_display_name": "Sam", "body": b, "created_at": now}
            for i, b in enumerate(comments)
        ],
    )


def _agnes_comments(env, issue_id: str) -> list[str]:
    r = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"])
    assert r.status_code == 200, r.text
    return [c["body"] for c in r.json()["comments"]]


def test_a_thread_files_talks_both_ways_hears_the_tracker_and_drops_its_echo(env):
    fake = env["fake"]
    thread = fake.file(ANA, "The table is empty")
    first = fake.send(thread, ANA, "Since this morning")
    assert first["replayed"] is False and first["comment_id"]
    _comment(env, thread.report_id, "Looking into it", as_="admin_token")
    _tracker_push(thread.report_id, comments=("Fixed upstream",))

    events = fake.poll()
    assert [e["type"] for e in events] == ["comment.created", "comment.created"]
    assert fake.bodies(thread) == ["The table is empty", "Since this morning", "Looking into it", "Fixed upstream"]
    assert [m.author for m in thread.messages[2:]] == ["Admin", "Sam"]

    posted = thread.messages[2]
    assert fake.send(thread, BOT, posted.body, posted.message_id)["echo"] is True
    replay = fake.send(thread, ANA, "Since this morning", thread.messages[1].message_id)
    assert replay["replayed"] is True and replay["comment_id"] == first["comment_id"]
    assert _agnes_comments(env, thread.report_id) == ["Since this morning", "Looking into it", "Fixed upstream"]
    assert fake.poll() == []


def test_a_thread_request_brings_its_comments_and_survives_an_expired_cursor(env):
    fake, client = env["fake"], env["client"]
    charts = _file_in_agnes(env, "Charts blank")
    _comment(env, charts, "Still blank")
    (request,) = fake.poll()
    assert request["type"] == "thread.requested" and request["thread_ref"] is None
    mirror = fake.thread_for(charts)
    assert fake.bodies(mirror) == ["Charts blank", "Still blank"]
    assert mirror.messages[0].author == "Analyst"
    _comment(env, charts, "Any news")
    fake.poll()
    assert fake.bodies(mirror) == ["Charts blank", "Still blank", "Any news"]

    resynced = client.post(f"/api/admin/issue-connectors/{env['connector']['id']}/resync", headers=env["admin"])
    assert resynced.status_code == 200, resynced.text
    _comment(env, charts, "Hello?")
    login = _file_in_agnes(env, "Login slow")
    _comment(env, login, "Since noon")
    assert fake.poll() == [] and fake.resyncs == 1
    assert fake.bodies(mirror) == ["Charts blank", "Still blank", "Any news", "Hello?"]
    opened = fake.thread_for(login)
    assert fake.bodies(opened) == ["Login slow", "Since noon"] and opened.status == "open"

    links = fake.links()
    assert links["thread_requests"] == [] and sorted(link["report"]["id"] for link in links["data"]) == sorted(
        [charts, login]
    )
    assert all(link["pending_comments"] == [] for link in links["data"])
    assert fake.poll() == []
    echo = fake.send(opened, BOT, "Since noon", opened.messages[1].message_id)
    assert echo["echo"] is True
    _comment(env, login, "Still slow")
    (event,) = fake.poll()
    assert event["thread_ref"] == opened.thread_ref and fake.bodies(opened)[-1] == "Still slow"
    assert _agnes_comments(env, login) == ["Since noon", "Still slow"]


def _responders_on(env, monkeypatch) -> None:
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    class _Picks:
        model = "instance-model"

        def extract_json(self, *_a, **_kw):
            return {"responder_id": "data", "confidence": 0.9, "reason": "fits"}

    def group(name: str, user_id: str) -> str:
        created = user_groups_repo().create(name=name, description="t", created_by="test")
        user_group_members_repo().add_member(user_id, created["id"], source="admin", added_by="test")
        return str(created["id"])

    users_repo().create(id="member1", email="member@test.com", name="Member")
    users_repo().create(id="coord1", email="coord@x.org", name="Coordinator")
    env["flags"](issue_connectors=True, issue_triage=True, issue_responders=True)
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", lambda *_a, **_kw: _Picks())
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)
    data = {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "group"}
    rubric = {
        "responders": [{**data, "group_id": group("data-team", "member1")}],
        "coordinators_group_id": group("coordinators", "coord1"),
        "enabled": True,
    }
    r = env["client"].put("/api/admin/issue-triage/rubric", json=rubric, headers=env["admin"])
    assert r.status_code == 200, r.text


def test_a_tracker_held_resolve_is_refused_and_the_tracker_sets_the_status(env, monkeypatch):
    from app.worker.kinds_issue_triage import run

    _responders_on(env, monkeypatch)
    fake = env["fake"]
    thread = fake.file(ANA, "The export fails")
    run({"issue_id": thread.report_id})
    assert [e["type"] for e in fake.poll()] == ["responder.changed"]
    assert fake.bodies(thread)[-1] == "Responder: Data team"
    _tracker_push(thread.report_id)

    held = fake.resolve(thread, MEMBER)
    assert held.status_code == 409 and held.json()["detail"]["error"] == "externally_managed", held.text
    assert fake.poll() == [] and thread.status == "open"

    _tracker_push(thread.report_id, status="resolved")
    (event,) = fake.poll()
    assert event["type"] == "status.changed" and event["data"]["from"] == "open"
    assert thread.status == "resolved" and fake.bodies(thread)[-1] == "Status: resolved"
