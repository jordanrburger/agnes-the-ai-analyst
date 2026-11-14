from __future__ import annotations

import pytest
import yaml

pytestmark = pytest.mark.pg_only

REPORTS = "/api/issue-connector/v1/reports"
COMMENTS = "/api/issue-connector/v1/comments"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _features(tmp_path, monkeypatch, **flags: bool) -> None:
    from app import instance_config

    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": flags}))
    monkeypatch.setattr(instance_config, "_instance_config", None)


@pytest.fixture
def env(state_backend, seeded_app_both, tmp_path, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Issue Connectors need Postgres app-state")
    _features(tmp_path, monkeypatch, issue_connectors=True, issue_participants=True)
    s = seeded_app_both
    client, admin = s["client"], _auth(s["admin_token"])
    body = {"name": "The fake connector", "match_email_domains": ["test.com"]}
    created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
    assert created.status_code == 201, created.text
    return {
        **s,
        "admin": admin,
        "token": _auth(created.json()["token"]["token"]),
        "connector": created.json()["connector"],
        "flags": lambda **f: _features(tmp_path, monkeypatch, **f),
    }


def _file(env, thread="T1", message="M1", poster=None, **extra):
    poster = poster or {"user_id": "U1", "name": "Ana Outside"}
    body = {"thread_ref": thread, "message_id": message, "poster": poster, "body": "The table is empty", **extra}
    return env["client"].post(REPORTS, json=body, headers=env["token"])


def _say(env, message, poster, thread="T1", text="Still broken"):
    body = {"thread_ref": thread, "message_id": message, "poster": poster, "body": text}
    return env["client"].post(COMMENTS, json=body, headers=env["token"])


def _detail(env, issue_id):
    r = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def test_an_external_reporter_files_and_replays_return_the_first_result(env, monkeypatch):
    import app.services.support_sender as sender
    from src.repositories import issue_reports_repo

    first = _file(env, context={"channel": "help", "connector": "spoofed"})
    assert first.status_code == 201, first.text
    report = first.json()["report"]
    again = _file(env, message="M1b", title="different")
    assert again.status_code == 200 and again.json()["replayed"] is True, again.text
    assert again.json()["report"]["id"] == report["id"] and again.json()["link_id"] == first.json()["link_id"]

    row = issue_reports_repo().get(report["id"])
    assert row["created_by"] == env["connector"]["service_account_id"] and row["created_by_email"] is None
    assert row["title"] == "The table is empty" and row["source_surface"] == "connector"
    sent: list[dict] = []
    monkeypatch.setattr(sender, "_post", lambda payload, *, op: sent.append(payload) or {"issue_key": "SUP-1"})
    assert sender.post_file(row).ok
    assert sent[0]["reporter"] == {"email": None}
    assert sent[0]["context"]["connector"] == "The fake connector" and sent[0]["context"]["channel"] == "help"

    said = _say(env, "M2", {"user_id": "U1", "name": "Ana Outside"})
    assert said.status_code == 201, said.text
    replay = _say(env, "M2", {"user_id": "U1", "name": "Ana Outside"}, text="edited")
    assert replay.status_code == 200 and replay.json() == {
        "comment_id": said.json()["comment_id"],
        "replayed": True,
        "echo": False,
    }

    detail = _detail(env, report["id"])
    assert detail["via"]["name"] == "The fake connector"
    assert detail["external_reporter"] == {"name": "Ana Outside"}
    (comment,) = detail["comments"]
    assert comment["author_kind"] == "reporter" and comment["author_id"] is None
    assert comment["author_display_name"] == "Ana Outside" and comment["via"] == {"name": "The fake connector"}


def test_each_poster_gets_the_identity_the_table_names(env, monkeypatch):
    import app.api.issues as issues_api
    from src.repositories import users_repo

    users_repo().create(id="viewer1", email="viewer@test.com", name="Viewer")

    filed = _file(env, thread="T2", poster={"user_id": "UA", "name": "Analyst", "email": "Analyst@TEST.com"})
    assert filed.status_code == 201, filed.text
    issue_id = filed.json()["report"]["id"]
    detail = _detail(env, issue_id)
    assert detail["created_by"] == "analyst1" and detail["created_by_email"] == "analyst@test.com"
    assert detail["external_reporter"] is None

    monkeypatch.setattr(issues_api, "_responds_to", lambda row, user: user.get("id") == "viewer1")
    cases = [
        ({"user_id": "UA", "name": "Analyst", "email": "analyst@test.com"}, "reporter", "analyst1", None),
        ({"user_id": "UV", "name": "Viewer", "email": "viewer@test.com"}, "admin", "viewer1", None),
        ({"user_id": "UB", "name": "Bo Outside"}, "participant", None, "Bo Outside"),
        ({"user_id": "UM", "name": "Admin", "email": "admin@test.com"}, "participant", None, "Admin"),
        ({"user_id": "UX", "name": "Elsewhere", "email": "x@elsewhere.org"}, "participant", None, "Elsewhere"),
    ]
    for index, (poster, kind, author_id, shown) in enumerate(cases):
        r = _say(env, f"C{index}", poster, thread="T2")
        assert r.status_code == 201, (poster, r.text)
    monkeypatch.setattr(issues_api, "_responds_to", lambda row, user: False)
    other = _say(env, "C9", {"user_id": "UV", "name": "Viewer", "email": "viewer@test.com"}, thread="T2")
    assert other.status_code == 201, other.text

    comments = _detail(env, issue_id)["comments"]
    got = [(c["author_kind"], c["author_id"], c["author_display_name"]) for c in comments]
    assert got == [(kind, author_id, shown) for _, kind, author_id, shown in cases] + [("participant", "viewer1", None)]
    people = _detail(env, issue_id)["participants"]["people"]
    assert [p["user_id"] for p in people] == ["viewer1"]

    by_id = _say(env, "C10", {"user_id": "UB", "name": "Bo"}, thread=None)
    assert by_id.status_code == 400 and by_id.json()["detail"]["error"] == "invalid_payload", by_id.text
    body = {"report_id": issue_id, "message_id": "C10", "poster": {"user_id": "UB", "name": "Bo"}, "body": "hi"}
    assert env["client"].post(COMMENTS, json=body, headers=env["token"]).status_code == 201
    unknown = _say(env, "C11", {"user_id": "UB", "name": "Bo"}, thread="T-none")
    assert unknown.status_code == 404 and unknown.json()["detail"]["error"] == "unknown_thread", unknown.text


def test_an_echo_is_answered_and_not_stored(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    issue_id = _file(env).json()["report"]["id"]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_messages (connector_id, external_message_id, issue_id, direction) "
                "VALUES (:c, 'OUT1', :i, 'out')"
            ),
            {"c": env["connector"]["id"], "i": issue_id},
        )
    echo = _say(env, "OUT1", {"user_id": "U1", "name": "Ana"})
    assert echo.status_code == 200 and echo.json()["echo"] is True, echo.text
    assert _detail(env, issue_id)["comments"] == []


def test_a_bad_payload_is_refused_with_the_connector_envelope(env):
    page = _file(env, page_url="https://example.com/x")
    assert page.status_code == 400 and page.json()["detail"]["error"] == "invalid_payload", page.text
    text = env["client"].post(REPORTS, content=b"thread_ref=T1", headers={**env["token"], "Content-Type": "text/plain"})
    assert text.status_code == 415, text.text
    taken = _file(env, thread="T9", message="M1")
    assert _file(env, thread="T10", message="M1").json()["detail"]["error"] == "message_id_taken", taken.text


def test_over_the_filing_cap_then_the_breaker(env):
    client, admin, connector_id = env["client"], env["admin"], env["connector"]["id"]
    patched = client.patch(
        f"/api/admin/issue-connectors/{connector_id}",
        json={"filing_cap_per_min": 1, "comment_cap_per_min": 1},
        headers=admin,
    )
    assert patched.status_code == 200, patched.text
    assert _file(env, thread="A", message="A").status_code == 201
    capped = _file(env, thread="B", message="B")
    assert capped.status_code == 429 and capped.json()["detail"]["error"] == "rate_limited", capped.text
    assert 1 <= int(capped.headers["Retry-After"]) <= 61
    assert client.get(f"/api/admin/issue-connectors/{connector_id}", headers=admin).json()["filing_paused_at"] is None
    assert _file(env, thread="C", message="C").status_code == 429
    paused = client.get(f"/api/admin/issue-connectors/{connector_id}", headers=admin).json()
    assert paused["filing_paused_at"] is not None
    held = _file(env, thread="D", message="D")
    assert held.status_code == 409 and held.json()["detail"]["error"] == "filing_paused", held.text
    assert _file(env, thread="A", message="A").status_code == 200

    assert _say(env, "X1", {"user_id": "U1", "name": "Ana"}, thread="A").status_code == 201
    over = _say(env, "X2", {"user_id": "U1", "name": "Ana"}, thread="A")
    assert over.status_code == 429 and "Retry-After" in over.headers, over.text

    resumed = client.patch(f"/api/admin/issue-connectors/{connector_id}", json={"resume_filing": True}, headers=admin)
    assert resumed.json()["filing_paused_at"] is None


def test_switched_off_every_new_route_answers_404(env):
    issue_id = _file(env).json()["report"]["id"]
    env["flags"](issue_connectors=False)
    assert _file(env, thread="T5", message="M5").status_code == 404
    assert _say(env, "M6", {"user_id": "U1", "name": "Ana"}).status_code == 404
    detail = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"]).json()
    assert detail["via"] is None and detail["external_reporter"] is None
