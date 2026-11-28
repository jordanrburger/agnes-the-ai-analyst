from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

API = "/api/issue-connector/v1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Issue Connectors need Postgres app-state")
    s = seeded_app_both
    client, admin = s["client"], _auth(s["admin_token"])
    body = {"name": "The fake connector", "opens_threads": True}
    created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
    assert created.status_code == 201, created.text
    return {
        **s,
        "admin": admin,
        "analyst": _auth(s["analyst_token"]),
        "token": _auth(created.json()["token"]["token"]),
        "connector": created.json()["connector"],
    }


def _file(env, thread="T1", message="M1") -> str:
    body = {"thread_ref": thread, "message_id": message, "poster": {"user_id": "U1", "name": "Ana"}, "body": "Empty"}
    r = env["client"].post(f"{API}/reports", json=body, headers=env["token"])
    assert r.status_code == 201, r.text
    return r.json()["report"]["id"]


def _say(env, message, thread="T1"):
    body = {"thread_ref": thread, "message_id": message, "poster": {"user_id": "U1", "name": "Ana"}, "body": "More"}
    r = env["client"].post(f"{API}/comments", json=body, headers=env["token"])
    assert r.status_code in (200, 201), r.text
    return r.json()


def _head(env) -> str:
    r = env["client"].get(f"{API}/feed", params={"from": "now"}, headers=env["token"])
    assert r.status_code == 200 and r.json()["events"] == [], r.text
    return r.json()["cursor"]


def _read(env, cursor: str, **params):
    r = env["client"].get(f"{API}/feed", params={"cursor": cursor, **params}, headers=env["token"])
    assert r.status_code == 200, r.text
    return r.json()["events"], r.json()["cursor"]


def _ack(env, *acks: dict) -> dict:
    r = env["client"].post(f"{API}/acks", json={"acks": list(acks)}, headers=env["token"])
    assert r.status_code == 200, r.text
    return r.json()


CARD_LINKS_AND_CONTEXT = {"page_url", "chat_session_id", "admin_url", "screenshot_url"}


def _admin_page(monkeypatch, available: bool) -> None:
    from app.services import issue_notifier

    monkeypatch.setattr(issue_notifier, "_issue_reporting_page_available", lambda: available)


def _engine():
    from src.repositories import issue_connectors_repo

    return issue_connectors_repo().engine


def _event_count() -> int:
    with _engine().connect() as conn:
        return int(conn.execute(sa.text("SELECT count(*) FROM issue_connector_events")).scalar_one())


def test_a_tracker_push_reaches_the_feed_and_a_connectors_own_comment_does_not(env):
    from src.repositories import issue_reports_repo

    issue_id = _file(env)
    cursor = _head(env)
    _say(env, "M2")
    issue_reports_repo().apply_external_change(
        issue_id,
        status="resolved",
        external_key="SUP-1",
        external_category="Bug",
        external_updated_at=datetime.now(UTC),
        comments=[
            {
                "id": "c1",
                "author_kind": "support",
                "author_display_name": "Sam",
                "body": "Fixed",
                "created_at": datetime.now(UTC),
            }
        ],
    )
    events, cursor = _read(env, cursor)
    by_type = {e["type"]: e for e in events}
    assert sorted(by_type) == ["comment.created", "status.changed"] and len(events) == 2
    comment, status = by_type["comment.created"], by_type["status.changed"]
    assert comment["thread_ref"] == "T1" and comment["report"]["id"] == issue_id
    assert comment["data"]["body"] == "Fixed" and comment["data"]["files"] == 0
    assert comment["data"]["author"] == {"kind": "support", "name": "Sam", "agnes_user_id": None}
    assert status["data"]["from"] == "open" and status["data"]["to"] == "resolved"
    assert status["data"]["by"] == {"name": "Support tracker", "kind": "support", "reporter": False}

    show = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert env["client"].get(show, headers=env["admin"]).json()["unacked_events"] == 2
    acked = _ack(env, {"event_id": comment["event_id"], "message_id": "M9"})
    assert acked["acked"] == 1 and acked["rejected"] == []
    again = _ack(
        env,
        {"event_id": comment["event_id"], "message_id": "M9"},
        {"event_id": comment["event_id"], "message_id": "M10"},
        {"event_id": "ice_unknown", "message_id": "M11"},
        {"event_id": status["event_id"], "message_id": "M2"},
    )
    assert again["acked"] == 1
    assert [(r["index"], r["error"]) for r in again["rejected"]] == [
        (1, "already_acked_differently"),
        (2, "unknown_event"),
        (3, "message_id_taken"),
    ]
    assert env["client"].get(show, headers=env["admin"]).json()["unacked_events"] == 1
    assert _say(env, "M9") == {"comment_id": None, "replayed": False, "echo": True, "verdict_applied": None}
    same = _ack(env, {"comment_id": comment["data"]["comment_id"], "message_id": "M9"})
    assert same["acked"] == 1 and same["rejected"] == []
    assert _read(env, cursor)[0] == []
    from src.repositories import audit_repo

    assert len(audit_repo().query(action="issue.connector_feed_read", limit=10)[0]) == 3


def test_a_late_committing_event_is_not_skipped(env):
    from src.repositories import issue_reports_repo

    slow, quick = _file(env), _file(env, thread="T2", message="M2")
    cursor = _head(env)
    late = _engine().connect()
    transaction = late.begin()
    late.execute(
        sa.text(
            "INSERT INTO issue_comments (id, issue_id, issue_owner_id, author_kind, body, created_at) "
            "VALUES ('isc_late', :i, 'x', 'admin', 'late', clock_timestamp())"
        ),
        {"i": slow},
    )
    issue_reports_repo().add_comment(quick, author_id="admin1", author_email=None, author_kind="admin", body="b")
    events, cursor = _read(env, cursor)
    assert [e["data"]["body"] for e in events] == ["b"]
    transaction.commit()
    late.close()
    events, _cursor = _read(env, cursor)
    assert [e["data"]["comment_id"] for e in events] == ["isc_late"]


def test_a_cursor_expires_after_a_resync_and_after_a_purge(env, monkeypatch):
    from src.issue_connector_feed import run_maintenance_job

    _admin_page(monkeypatch, False)

    issue_id = _file(env)
    stale = _head(env)
    client, token = env["client"], env["token"]
    assert client.get(f"{API}/feed", params={"cursor": "nope"}, headers=token).json()["detail"]["error"] == (
        "invalid_cursor"
    )
    resynced = client.post(f"/api/admin/issue-connectors/{env['connector']['id']}/resync", headers=env["admin"])
    assert resynced.status_code == 200
    expired = client.get(f"{API}/feed", params={"cursor": stale}, headers=token)
    assert expired.status_code == 410 and expired.json()["detail"]["resync"] is True

    cursor = _head(env)
    _say(env, "M2")
    from src.repositories import issue_reports_repo

    issue_reports_repo().add_comment(issue_id, author_id="admin1", author_email=None, author_kind="admin", body="b")
    assert len(_read(env, cursor)[0]) == 1
    filed = client.post("/api/issues", json={"title": "Charts blank"}, headers=env["analyst"])
    assert filed.status_code == 201, filed.text
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_connector_events SET positioned_at = now() - interval '8 days'"))
    assert run_maintenance_job({}) == {"sequenced": 1, "purged": 2}
    assert client.get(f"{API}/feed", params={"cursor": cursor}, headers=token).status_code == 410

    links = client.get(f"{API}/links", headers=token).json()
    (link,) = links["data"]
    assert links["has_more"] is False and link["thread_ref"] == "T1" and link["role"] == "origin"
    assert [c["body"] for c in link["pending_comments"]] == ["b"]
    (request,) = links["thread_requests"]
    assert request["report"]["id"] == filed.json()["id"] and request["data"]["title"] == "Charts blank"
    assert not CARD_LINKS_AND_CONTEXT & set(request["data"])
    acked = _ack(env, {"event_id": request["event_id"], "message_id": "R1", "thread_ref": "T7"})
    assert acked["acked"] == 1 and acked["links"][0]["status"] == "open"
    assert client.get(f"{API}/links", headers=token).json()["thread_requests"] == []


def test_a_mirror_ack_returns_the_comments_written_before_it(env, monkeypatch):
    _admin_page(monkeypatch, False)
    client = env["client"]
    cursor = _head(env)
    filed = client.post("/api/issues", json={"title": "Charts blank", "body": "Since today"}, headers=env["analyst"])
    assert filed.status_code == 201, filed.text
    issue_id = filed.json()["id"]
    early = client.post(f"/api/issues/{issue_id}/comments", json={"body": "Still blank"}, headers=env["analyst"])
    assert early.status_code == 201, early.text

    (request,), cursor = _read(env, cursor)
    assert request["type"] == "thread.requested" and request["thread_ref"] is None
    assert {k: request["data"][k] for k in ("title", "body", "reporter")} == {
        "title": "Charts blank",
        "body": "Since today",
        "reporter": {"name": "Analyst"},
    }
    assert not CARD_LINKS_AND_CONTEXT & set(request["data"])
    missing = _ack(env, {"event_id": request["event_id"], "message_id": "R1"})
    assert missing["rejected"] == [{"index": 0, "error": "thread_ref_required"}]
    bad = {"event_id": request["event_id"], "message_id": "R1", "thread_ref": "T9", "thread_url": "http://x.test/t"}
    refused = client.post(f"{API}/acks", json={"acks": [bad]}, headers=env["token"])
    assert refused.status_code == 400 and refused.json()["detail"]["error"] == "invalid_payload", refused.text
    acked = _ack(env, {**bad, "thread_url": "https://chat.example.com/t/9"})
    (link,) = acked["links"]
    assert link["report_id"] == issue_id and link["status"] == "open"
    (pending,) = link["pending_comments"]
    assert pending["body"] == "Still blank" and pending["author"]["kind"] == "reporter"
    assert _ack(env, {"comment_id": pending["comment_id"], "message_id": "P1"})["acked"] == 1
    assert client.get(f"{API}/links", headers=env["token"]).json()["data"][0]["pending_comments"] == []
    assert _say(env, "P1", thread="T9")["echo"] is True
    via = client.get(f"/api/issues/{issue_id}", headers=env["analyst"]).json()["via"]
    assert (via["name"], via["thread_url"]) == ("The fake connector", "https://chat.example.com/t/9")

    later = client.post(f"/api/issues/{issue_id}/comments", json={"body": "Any news"}, headers=env["analyst"])
    assert later.status_code == 201
    events, _cursor = _read(env, cursor)
    assert [(e["type"], e["thread_ref"], e["data"]["body"]) for e in events] == [("comment.created", "T9", "Any news")]


def test_responder_changed_carries_the_responder_and_the_move_but_no_reason_or_actor(env):
    from src.repositories.issue_triage_pg import insert_move

    issue_id = _file(env)
    cursor = _head(env)
    with _engine().begin() as conn:
        for move, to_id in (("triage", "data"), ("reassign", "default")):
            insert_move(
                conn,
                issue_id,
                move=move,
                from_responder_id=None,
                to_id=to_id,
                to_kind="group",
                confidence=None,
                reason="private reasoning",
                actor_id="admin1",
                actor_name="Admin",
            )
    events, _cursor = _read(env, cursor)
    assert [e["type"] for e in events] == ["responder.changed", "responder.changed"]
    assert events[1]["data"] == {
        "responder": {"id": "default", "name": "Coordinators", "kind": "group"},
        "move": "reassign",
    }
    assert events[0]["data"]["move"] == "triage"


def test_a_staff_resolve_names_the_resolver_and_whether_they_filed_it(env):
    client = env["client"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["test.com"]}, headers=env["admin"]).status_code == 200
    issue_id = _file(env)
    own = {"thread_ref": "T2", "message_id": "M2", "poster": {"user_id": "U2", "name": "Ad", "email": "admin@test.com"}}
    r = client.post(f"{API}/reports", json={**own, "body": "Mine"}, headers=env["token"])
    assert r.status_code == 201, r.text
    own_id = r.json()["report"]["id"]
    cursor = _head(env)
    for resolved in (issue_id, own_id):
        done = client.post(f"/api/admin/issues/{resolved}/resolve", json={}, headers=env["admin"])
        assert done.status_code == 200, done.text
    by = {e["report"]["id"]: e["data"]["by"] for e in _read(env, cursor)[0] if e["type"] == "status.changed"}
    assert by == {
        issue_id: {"name": "Admin", "kind": "staff", "reporter": False},
        own_id: {"name": "Admin", "kind": "staff", "reporter": True},
    }


def test_a_restricted_report_contributes_nothing(env):
    from src.repositories import issue_reports_repo

    client = env["client"]
    cursor = _head(env)
    body = {"title": "Session odd", "page_url": "https://agnes.test/admin/sessions/abc"}
    assert client.post("/api/issues", json=body, headers=env["admin"]).status_code == 201
    issue_id = _file(env)
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET page_url = '/admin/activity' WHERE id = :i"), {"i": issue_id})
    issue_reports_repo().add_comment(issue_id, author_id="admin1", author_email=None, author_kind="admin", body="b")
    assert _event_count() == 1
    assert _read(env, cursor)[0] == []
    assert client.get(f"{API}/links", headers=env["token"]).json()["data"] == []


def test_a_thread_request_carries_what_the_new_issue_card_shows(env, monkeypatch):
    from app.version import APP_VERSION

    _admin_page(monkeypatch, True)
    client = env["client"]
    cursor = _head(env)
    filed = client.post("/api/issues", json={"title": "Charts blank", "page_url": "/catalog"}, headers=env["analyst"])
    assert filed.status_code == 201, filed.text
    issue = filed.json()
    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE issue_reports SET screenshot_path = 'issues/x/screenshot.png', "
                "context_json = context_json || CAST(:c AS jsonb) WHERE id = :i"
            ),
            {"c": '{"app_commit": "abc123", "chat_session_id": "chat_1"}', "i": issue["id"]},
        )
    base = "http://testserver"
    expected = {
        "page_url": "/catalog",
        "app_version": APP_VERSION,
        "app_commit": "abc123",
        "chat_session_id": "chat_1",
        "admin_url": f"{base}/admin/issues?report={issue['number']}",
        "screenshot_url": f"{base}/api/issues/{issue['id']}/screenshot",
    }
    (event,), _cursor = _read(env, cursor)
    (request,) = client.get(f"{API}/links", headers=env["token"]).json()["thread_requests"]
    for data in (event["data"], request["data"]):
        assert {key: data.get(key) for key in expected} == expected


def test_a_thread_request_waits_for_a_promised_screenshot_and_its_answer_request_waits_with_it(env, monkeypatch):
    from src.issue_connectors import SCREENSHOT_WAIT_SECONDS
    from src.repositories import issue_connectors_repo

    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    client, connector_id = env["client"], env["connector"]["id"]
    cursor = _head(env)
    body = {"title": "Charts blank", "expect_screenshot": True}
    shot, late = (client.post("/api/issues", json=body, headers=env["analyst"]).json() for _ in range(2))
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET created_at = now() + interval '1 hour'"))
        conn.execute(
            sa.text(
                "INSERT INTO issue_answer_holds (issue_id, connector_id, state, answer_by) "
                "VALUES (:i, :c, 'answering', now() + interval '15 minutes')"
            ),
            {"i": shot["id"], "c": connector_id},
        )
        issue_connectors_repo().request_answer(conn, shot["id"], connector_id, datetime.now(UTC))

    links = client.get(f"{API}/links", headers=env["token"]).json()
    assert _read(env, cursor)[0] == []
    assert links["thread_requests"] == [] and links["answer_requests"] == []

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    headers = {**env["analyst"], "Content-Type": "image/png"}
    assert client.put(f"/api/issues/{shot['id']}/screenshot", content=png, headers=headers).status_code == 204
    events, cursor = _read(env, cursor)
    assert [(e["type"], e["report"]["id"]) for e in events] == [
        ("thread.requested", shot["id"]),
        ("answer.requested", shot["id"]),
    ]
    assert "screenshot_url" in events[0]["data"]
    links = client.get(f"{API}/links", headers=env["token"]).json()
    assert [r["report"]["id"] for r in links["thread_requests"]] == [shot["id"]]
    assert [r["report"]["id"] for r in links["answer_requests"]] == [shot["id"]]

    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET created_at = now() - make_interval(secs => :s) WHERE id = :i"),
            {"s": SCREENSHOT_WAIT_SECONDS, "i": late["id"]},
        )
    (event,), _cursor = _read(env, cursor)
    assert event["report"]["id"] == late["id"] and "screenshot_url" not in event["data"]
