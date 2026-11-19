from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token
from tests.artifacts.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def notified(monkeypatch):
    calls: dict[str, list] = {"owner": [], "declined": [], "grantees": []}
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_owner", lambda rid: calls["owner"].append(rid))
    monkeypatch.setattr(
        "src.artifacts.access_request_notify.notify_declined", lambda row: calls["declined"].append(row)
    )
    monkeypatch.setattr(
        "src.artifacts.share_notify.notify_new_grantees",
        lambda artifact, diff, *, sharer: calls["grantees"].append(artifact["id"]),
    )
    return calls


@pytest.fixture
def env(state_backend, seeded_app_both, notified):
    from src.repositories import users_repo

    tokens = {}
    for uid, name in (("req1", "Req One"), ("req2", "Req Two")):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=name)
        tokens[uid] = _auth(create_access_token(uid, f"{uid}@test.com"))
    c = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Secret Plan", "title": "Secret Plan"}, headers=owner).json()
    return {
        "c": c,
        "owner": owner,
        "admin": _auth(seeded_app_both["admin_token"]),
        "req": tokens,
        "pid": pub["id"],
        "sid": pub["share_id"],
    }


def _ask(env, who="req1", message="please", share_id=None):
    return env["c"].post(
        "/api/artifacts/access-requests",
        json={"share_id": share_id or env["sid"], "message": message},
        headers=env["req"][who],
    )


@pytest.mark.pg_only
def test_create_201_then_200_same_id(env, notified):
    first = _ask(env)
    assert first.status_code == 201, first.text
    assert set(first.json()) == {"id", "status", "created_at"} and first.json()["status"] == "pending"
    again = _ask(env, message="other")
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert notified["owner"] == [first.json()["id"]]


@pytest.mark.pg_only
def test_create_response_has_no_title_or_owner(env):
    body = _ask(env).text
    assert "Secret Plan" not in body and env["pid"] not in body and "analyst" not in body.lower()


@pytest.mark.pg_only
def test_create_404_for_no_artifact_trashed_rotated(env):
    assert _ask(env, share_id="nope-nope").status_code == 404
    c = env["c"]
    rotated = c.post(f"/api/artifacts/{env['pid']}/rotate-link", headers=env["owner"])
    assert rotated.status_code == 200, rotated.text
    assert _ask(env).status_code == 404
    fresh = c.get(f"/api/artifacts/{env['pid']}", headers=env["owner"]).json()["share_id"]
    assert _ask(env, share_id=fresh).status_code == 201
    other = c.post("/api/artifacts", json={"markdown": "# Two"}, headers=env["owner"]).json()
    assert c.delete(f"/api/artifacts/{other['id']}", headers=env["owner"]).status_code in (200, 204)
    assert _ask(env, share_id=other["share_id"]).status_code == 404


@pytest.mark.pg_only
def test_typed_errors_never_500(env):
    assert _ask(env, message="x" * 1001).status_code == 422
    assert _ask(env, message="x" * 1001).json()["detail"]["error"] == "message_too_long"
    created = _ask(env)
    rid = created.json()["id"]
    assert (
        env["c"]
        .post(f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "decline"}, headers=env["owner"])
        .status_code
        == 200
    )
    again = _ask(env)
    assert again.status_code == 409 and again.json()["detail"]["error"] == "request_declined_recently"
    closed = env["c"].post(
        f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "approve"}, headers=env["owner"]
    )
    assert closed.status_code == 409 and closed.json()["detail"]["error"] == "request_closed"


@pytest.mark.pg_only
def test_quota_is_typed_429(env, monkeypatch):
    monkeypatch.setattr("src.artifacts.access_requests.REQUESTER_DAILY_QUOTA", 0)
    r = _ask(env)
    assert r.status_code == 429 and r.json()["detail"]["error"] == "quota_exceeded"


@pytest.mark.pg_only
def test_agent_credential_rejected_403(env, seeded_app_both):
    from tests.helpers.auth import mint_mcp_oauth_token

    token = mint_mcp_oauth_token("req1", "req1@test.com")
    r = env["c"].post(
        "/api/artifacts/access-requests", json={"share_id": env["sid"], "message": ""}, headers=_auth(token)
    )
    assert r.status_code == 403
    assert env["c"].get("/api/artifacts/access-requests", headers=_auth(token)).status_code == 403
    assert (
        env["c"].get(f"/api/artifacts/access-requests/mine?share_id={env['sid']}", headers=_auth(token)).status_code
        == 403
    )


@pytest.mark.pg_only
def test_unauthenticated_rejected(env):
    assert env["c"].post("/api/artifacts/access-requests", json={"share_id": env["sid"]}).status_code == 401


@pytest.mark.pg_only
def test_view_as_cannot_request_or_decide(env, monkeypatch):
    rid = _ask(env).json()["id"]
    monkeypatch.setattr("app.auth.view_as.active_ticket", lambda: object())
    assert _ask(env, "req2").status_code == 404
    decided = env["c"].post(
        f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "approve"}, headers=env["owner"]
    )
    assert decided.status_code == 403
    assert env["c"].get("/api/artifacts/access-requests", headers=env["owner"]).status_code == 403
    assert (
        env["c"]
        .get(f"/api/artifacts/access-requests/mine?share_id={env['sid']}", headers=env["req"]["req1"])
        .status_code
        == 404
    )


@pytest.mark.pg_only
def test_disabled_feature_404(env, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    r = _ask(env)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifacts_disabled"
    assert env["c"].get("/api/artifacts/access-requests", headers=env["owner"]).status_code == 404


@pytest.mark.pg_only
def test_route_is_not_swallowed_by_artifact_id_route(env):
    r = env["c"].get("/api/artifacts/access-requests", headers=env["owner"])
    assert r.status_code == 200 and r.json() == {"items": []}


@pytest.mark.pg_only
def test_list_requires_owner_or_admin(env):
    rid = _ask(env).json()["id"]
    listing = env["c"].get("/api/artifacts/access-requests", headers=env["owner"])
    assert listing.status_code == 200
    (item,) = listing.json()["items"]
    assert item["id"] == rid and item["artifact_title"] == "Secret Plan" and item["message"] == "please"
    assert item["requester"] == {"id": "req1", "name": "Req One", "email": "req1@test.com"}
    assert env["c"].get("/api/artifacts/access-requests", headers=env["admin"]).json()["items"][0]["id"] == rid
    assert env["c"].get("/api/artifacts/access-requests", headers=env["req"]["req2"]).json() == {"items": []}
    scoped = env["c"].get(f"/api/artifacts/access-requests?artifact_id={env['pid']}", headers=env["req"]["req2"])
    assert scoped.status_code == 404


@pytest.mark.pg_only
def test_decide_by_stranger_is_404(env):
    rid = _ask(env).json()["id"]
    for verb in ("approve", "decline"):
        r = env["c"].post(
            f"/api/artifacts/access-requests/{rid}/decision", json={"decision": verb}, headers=env["req"]["req2"]
        )
        assert r.status_code == 404 and r.json()["detail"]["error"] == "not_found"
    assert (
        env["c"]
        .post("/api/artifacts/access-requests/nope/decision", json={"decision": "approve"}, headers=env["owner"])
        .status_code
        == 404
    )


@pytest.mark.pg_only
def test_decision_must_be_approve_or_decline(env):
    rid = _ask(env).json()["id"]
    for body in ({"decision": "delete"}, {}):
        r = env["c"].post(f"/api/artifacts/access-requests/{rid}/decision", json=body, headers=env["owner"])
        assert r.status_code == 422


@pytest.mark.pg_only
def test_approve_flow_then_requester_can_read(env, notified):
    c = env["c"]
    rid = _ask(env).json()["id"]
    assert c.get(f"/api/artifacts/{env['pid']}", headers=env["req"]["req1"]).status_code == 404
    approved = c.post(
        f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "approve"}, headers=env["owner"]
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved" and body["granted_level"] == "read" and body["artifact_id"] == env["pid"]
    assert c.get(f"/api/artifacts/{env['pid']}", headers=env["req"]["req1"]).status_code == 200
    assert c.get("/api/artifacts/access-requests", headers=env["owner"]).json() == {"items": []}
    mine = c.get(f"/api/artifacts/access-requests/mine?share_id={env['sid']}", headers=env["req"]["req1"])
    body = mine.json()
    assert body["state"] == "has_access" and body["request"] is None
    assert body["reader_url"].endswith(f"/p/{env['sid']}")
    assert notified["grantees"] == [env["pid"]]


@pytest.mark.pg_only
def test_decline_then_mine_state_declined(env, notified):
    c = env["c"]
    mine_url = f"/api/artifacts/access-requests/mine?share_id={env['sid']}"
    first = c.get(mine_url, headers=env["req"]["req1"])
    assert first.json() == {"state": "form", "request": None, "reader_url": None, "context": None}
    assert first.headers["cache-control"] == "no-store" and first.headers["referrer-policy"] == "no-referrer"
    rid = _ask(env).json()["id"]
    pending = c.get(mine_url, headers=env["req"]["req1"]).json()
    assert pending["state"] == "pending" and pending["request"]["id"] == rid
    declined = c.post(
        f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "decline"}, headers=env["owner"]
    )
    assert declined.status_code == 200 and declined.json()["status"] == "declined"
    after = c.get(mine_url, headers=env["req"]["req1"]).json()
    assert after["state"] == "declined" and after["request"]["id"] == rid
    assert [row["id"] for row in notified["declined"]] == [rid]
    assert c.get(f"/api/artifacts/{env['pid']}", headers=env["req"]["req1"]).status_code == 404


def _mine(env, who="req1"):
    return env["c"].get(f"/api/artifacts/access-requests/mine?share_id={env['sid']}", headers=env["req"][who])


@pytest.fixture
def context_on(env):
    saved = env["c"].post(
        "/api/admin/server-config",
        json={"sections": {"features": {"artifact_access_request_context": True}}},
        headers=env["admin"],
    )
    assert saved.status_code == 200, saved.text


def _owner_id(env):
    return env["c"].get(f"/api/artifacts/{env['pid']}", headers=env["owner"]).json()["owner_user_id"]


@pytest.mark.pg_only
def test_mine_context_null_while_switch_off(env, monkeypatch):
    def _no_lookup(artifact):
        raise AssertionError("owner looked up while the switch is off")

    monkeypatch.setattr("src.artifacts.access_requests.page_context", _no_lookup)
    assert _mine(env).json()["context"] is None


@pytest.mark.pg_only
def test_mine_context_names_owner_without_email(env, context_on):
    from src.repositories import users_repo

    oid = _owner_id(env)
    owner_email = users_repo().get_by_id(oid)["email"]
    users_repo().update(oid, name="  Olga Owner ")
    for state_call in (lambda: None, lambda: _ask(env)):
        state_call()
        response = _mine(env)
        context = response.json()["context"]
        assert context["owner_name"] == "Olga Owner" and context["recipient"] == "owner"
        assert context["updated_at"]
        assert owner_email not in response.text


@pytest.mark.pg_only
def test_mine_read_is_audited_without_link_or_owner_name(env, context_on):
    from src.repositories import audit_repo, users_repo

    users_repo().update(_owner_id(env), name="Olga Owner")
    assert _mine(env).status_code == 200
    rows, _ = audit_repo().query(action_prefix="artifact.access_request.view", limit=10)
    assert "artifact.access_request.view" in {r["action"] for r in rows}
    assert env["sid"] not in repr(rows) and "Olga Owner" not in repr(rows)


@pytest.mark.pg_only
@pytest.mark.parametrize("name", ["", "   ", "olga@example.com"])
def test_mine_context_hides_unusable_owner_name(env, context_on, name):
    from src.repositories import users_repo

    oid = _owner_id(env)
    users_repo().update(oid, name=name)
    response = _mine(env)
    assert response.json()["context"]["owner_name"] is None
    assert users_repo().get_by_id(oid)["email"] not in response.text


@pytest.mark.pg_only
def test_mine_context_recipient_is_admins_when_owner_cannot_decide(env, context_on):
    from src.repositories import users_repo

    oid = _owner_id(env)
    users_repo().update(oid, active=False)
    assert _mine(env).json()["context"]["recipient"] == "admins"
    users_repo().update(oid, active=True, email="scheduler@system.local")
    assert _mine(env).json()["context"]["recipient"] == "admins"


@pytest.mark.pg_only
def test_page_context_for_missing_owner(env):
    from src.artifacts import access_requests

    context = access_requests.page_context({"owner_user_id": "ghost-user", "updated_at": None})
    assert context["owner_name"] is None and context["recipient"] == "admins"


@pytest.mark.pg_only
def test_mine_404_for_unknown_or_rotated_link(env):
    c = env["c"]
    assert c.get("/api/artifacts/access-requests/mine?share_id=nope", headers=env["req"]["req1"]).status_code == 404
    assert c.get("/api/artifacts/access-requests/mine", headers=env["req"]["req1"]).status_code == 422


@pytest.mark.pg_only
def test_audit_rows_carry_ids_never_the_message(env):
    from src.repositories import audit_repo

    rid = _ask(env, message="very private words").json()["id"]
    env["c"].get("/api/artifacts/access-requests", headers=env["owner"])
    env["c"].post(f"/api/artifacts/access-requests/{rid}/decision", json={"decision": "decline"}, headers=env["owner"])
    rows, _ = audit_repo().query(action_prefix="artifact.access_request.", limit=50)
    actions = {r["action"] for r in rows}
    assert {
        "artifact.access_request.create",
        "artifact.access_request.decline",
        "artifact.access_request.list",
    } <= actions
    assert "very private words" not in repr(rows)


@pytest.mark.pg_only
def test_cookie_post_from_another_origin_is_rejected(env):
    c = env["c"]
    cookie_token = env["req"]["req1"]["Authorization"].split(" ", 1)[1]
    c.cookies.set("access_token", cookie_token)
    try:
        for path, body in (
            ("/api/artifacts/access-requests", {"share_id": env["sid"], "message": ""}),
            ("/api/artifacts/access-requests/any/decision", {"decision": "approve"}),
        ):
            for headers in (
                {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example.com"},
                {"Sec-Fetch-Site": "same-site", "Origin": "https://hub.agnes.example.com"},
            ):
                r = c.post(path, json=body, headers=headers) if body else c.post(path, headers=headers)
                assert r.status_code == 403, (path, headers, r.text)
                assert r.json() == {"detail": "cross-origin request blocked"}
    finally:
        c.cookies.clear()
    from src.repositories import artifact_access_requests_repo

    assert artifact_access_requests_repo().latest_for(env["pid"], "req1") is None


def test_duckdb_501(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")
    c, h = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for method, path, kwargs in (
        ("post", "/api/artifacts/access-requests", {"json": {"share_id": "abc"}}),
        ("get", "/api/artifacts/access-requests", {}),
        ("get", "/api/artifacts/access-requests/mine?share_id=abc", {}),
        ("post", "/api/artifacts/access-requests/x/decision", {"json": {"decision": "approve"}}),
    ):
        r = getattr(c, method)(path, headers=h, **kwargs)
        assert r.status_code == 501, (path, r.text)
        assert r.json()["error"] == "requires_postgres_backend"


@pytest.mark.pg_only
def test_mine_exposes_reader_url_only_for_has_access(env):
    mine_url = f"/api/artifacts/access-requests/mine?share_id={env['sid']}"
    form = env["c"].get(mine_url, headers=env["req"]["req1"])
    assert form.json() == {"state": "form", "request": None, "reader_url": None, "context": None}
    owner = env["c"].get(mine_url, headers=env["owner"]).json()
    assert owner["state"] == "has_access" and owner["reader_url"]
    assert "Secret Plan" not in str(owner) and "analyst" not in str(owner).lower().replace("reader_url", "")


@pytest.mark.pg_only
def test_quick_share_reads_request_and_approves_with_a_role(env, notified):
    c = env["c"]
    rid = _ask(env).json()["id"]
    url = f"/api/artifacts/access-requests/{rid}"
    as_commenter = {"decision": "approve", "level": "commenter"}
    assert c.get(url, headers=env["owner"]).status_code == 404
    refused = c.post(f"{url}/decision", json=as_commenter, headers=env["owner"])
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "level_not_available"
    saved = c.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"artifact_quick_share": True}}},
        headers=env["admin"],
    )
    assert saved.status_code == 200, saved.text
    assert c.get(url, headers=env["req"]["req2"]).status_code == 404
    shown = c.get(url, headers=env["owner"])
    assert shown.status_code == 200 and shown.headers["cache-control"] == "no-store"
    body = shown.json()
    assert body["status"] == "pending" and body["artifact_title"] == "Secret Plan"
    assert body["requester"]["email"] == "req1@test.com" and body["message"] == "please"
    bad = c.post(f"{url}/decision", json={"decision": "approve", "level": "owner"}, headers=env["owner"])
    assert bad.status_code == 422 and bad.json()["detail"]["error"] == "invalid_level"
    approved = c.post(f"{url}/decision", json=as_commenter, headers=env["owner"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["granted_level"] == "contribute"
    after = c.get(url, headers=env["owner"]).json()
    assert after["status"] == "approved" and after["granted_level"] == "contribute"
    grants = c.get(f"/api/sharing/artifact/{env['pid']}", headers=env["owner"]).json()
    assert {(u["email"], u["level"]) for u in grants["users"]} == {("req1@test.com", "contribute")}


@pytest.mark.pg_only
def test_quick_share_owner_email_links_each_role_and_decline(env, monkeypatch):
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr("src.artifacts.access_requests.quick_share_enabled", lambda: True)
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email", lambda user, subject, text, body: sent.append((text, body))
    )
    monkeypatch.setattr("src.artifacts.share_notify.send_user_chat", lambda *a, **k: None)
    rid = _ask(env, message="<b>hi</b>").json()["id"]
    from src.artifacts import access_request_notify

    access_request_notify._notify_owner(rid)
    [(text, body)] = sent
    for query in ("role=reader", "decision=decline"):
        assert f"/artifacts/access-requests/{rid}?{query}" in body and f"?{query}" in text
    assert f"/artifacts/{env['pid']}#pd-access" in body and "Commenter or Editor" in text
    assert "<b>hi</b>" not in body and "&lt;b&gt;hi&lt;/b&gt;" in body
