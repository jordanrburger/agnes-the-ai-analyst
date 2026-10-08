"""Credential boundaries between the main origin and the artifacts reader host.

The reader host mints three JWTs of its own through the main signing key —
the viewer cookie (``pubview``), the unlock proof (``pubunlock``) and the
live-data token (``artdata``, handed to author JavaScript). Each is valid on
exactly one reader-host surface and nowhere else. These tests pin every
boundary in both directions, plus the account-state, session-binding,
origin and password-throttling rules that make a reader credential no more
powerful than the reader it was minted for.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import (
    CSRF_COOKIE,
    PASSWORD_HEADER,
    VIEWER_COOKIE,
    mint_data_token,
    note_view_as_change,
)
from app.artifacts.reader_auth import unlock_cookie_name as _unlock_cookie_base
from src.artifacts.secrets import hash_secret, mint_unlock_cookie, mint_viewer_cookie
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
CSRF_COOKIE = "__Host-" + CSRF_COOKIE
VIEWER_COOKIE = "__Host-" + VIEWER_COOKIE


def unlock_cookie_name(share_id):
    return "__Host-" + _unlock_cookie_base(share_id)


HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
SHARE = "sharE1"
ADMIN = "admin1"
ANALYST = "analyst1"
JSON = {"Accept": "application/json"}
HTML = {"Accept": "text/html,application/xhtml+xml"}
SAME_ORIGIN = {"Origin": BASE_URL}

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state


@pytest.fixture
def coordination_reset():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def reader(shared_app, seeded_app, artifacts_on, reader_state, coordination_reset) -> TestClient:
    return TestClient(shared_app, base_url=BASE_URL)


def _session(client: TestClient, user_id: str, **kwargs) -> TestClient:
    client.cookies.set(VIEWER_COOKIE, mint_viewer_cookie(user_id, HOST, **kwargs), domain=HOST)
    return client


def _reader_tokens(user_id: str) -> dict[str, str]:
    """One of every token the artifacts code mints, all for ``user_id``."""
    return {
        "artdata": mint_data_token(
            {"id": "pub_1", "share_generation": 0},
            user_id=user_id,
            queries_hash="",
            binding={"sb": "cookie", "sms": int(time.time() * 1000), "sadm": user_id},
        ),
        "pubview": mint_viewer_cookie(user_id, HOST),
        "pubview_view_as": mint_viewer_cookie(user_id, HOST, view_as=True, viewer_user_id=user_id),
        "pubunlock": mint_unlock_cookie(SHARE, 0),
    }


# -- #1: reader credentials are never main-origin credentials ------------------


@pytest.mark.parametrize("kind", ["artdata", "pubview", "pubview_view_as", "pubunlock"])
def test_a_reader_token_is_refused_by_the_general_resolver(seeded_app, kind):
    from app.auth.pat_resolver import resolve_token_to_user

    token = _reader_tokens(ADMIN)[kind]
    user, reason = resolve_token_to_user(None, token)
    assert user is None
    assert reason == "wrong_token_type"


@pytest.mark.parametrize("kind", ["artdata", "pubview", "pubview_view_as", "pubunlock"])
def test_a_reader_token_is_not_an_admin_bearer_on_the_main_origin(seeded_app, kind):
    client = seeded_app["client"]
    # Control: the admin's own session passes the same gate.
    assert client.get("/api/users", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).status_code == 200
    token = _reader_tokens(ADMIN)[kind]
    assert client.get("/api/users", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


@pytest.mark.parametrize("kind", ["artdata", "pubview"])
def test_a_reader_token_cannot_mint_a_durable_credential(seeded_app, kind):
    token = _reader_tokens(ADMIN)[kind]
    response = seeded_app["client"].post(
        "/auth/tokens", json={"name": "exfil"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401


@pytest.mark.parametrize("kind", ["artdata", "pubview"])
def test_a_reader_token_in_the_session_cookie_slot_is_refused(shared_app, seeded_app, kind):
    token = _reader_tokens(ADMIN)[kind]
    client = TestClient(shared_app, cookies={"access_token": token})
    assert client.get("/api/users").status_code == 401


def test_a_data_token_is_not_a_reader_host_bearer(reader, reader_state):
    """What the review reproduced: author script replaying its data token as
    the Bearer of a comment write. It carries no reader identity there."""
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    token = _reader_tokens(ANALYST)["artdata"]
    response = reader.post(
        f"/p/{SHARE}/comments",
        json={"body": "planted"},
        headers={**JSON, **SAME_ORIGIN, "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401
    assert reader_state["service"].comment_calls == []


def test_a_viewer_cookie_is_not_a_reader_host_bearer(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    token = mint_viewer_cookie(ANALYST, HOST)
    response = reader.get(f"/p/{SHARE}", headers={**JSON, "Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_a_main_session_jwt_is_not_a_reader_host_bearer(reader, reader_state, seeded_app):
    """Only a PAT is a machine credential on the reader host (module doc)."""
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    response = reader.get(f"/p/{SHARE}", headers={**JSON, "Authorization": f"Bearer {seeded_app['analyst_token']}"})
    assert response.status_code == 401


# -- #6: account state and session revocation on every reader identity path ----


def test_a_deactivated_readers_cookie_attests_nobody(reader, reader_state):
    from src.repositories import users_repo

    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 200
    users_repo().update(ANALYST, active=False)
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 401
    refused = client.post(f"/p/{SHARE}/comments", json={"body": "x"}, headers={**JSON, **SAME_ORIGIN})
    assert refused.status_code == 401
    assert reader_state["service"].comment_calls == []


def test_a_view_as_cookie_dies_with_the_admin_behind_it(reader, reader_state):
    from src.repositories import users_repo

    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST, view_as=True, viewer_user_id=ADMIN)
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 200
    users_repo().update(ADMIN, active=False)
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 401


def test_a_revoked_session_floor_kills_an_older_reader_cookie(reader, reader_state, monkeypatch):
    """``session_revoked_before`` (logout, password change, admin revoke) is
    PG-only; the rule is exercised here through the repo seam."""
    from src.repositories import users_repo

    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    real = users_repo()
    floor = datetime.now(UTC) + timedelta(seconds=2)

    class _Revoked:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_by_id(self, user_id):
            row = real.get_by_id(user_id)
            if row is not None and user_id == ANALYST:
                row = {**row, "session_revoked_before": floor}
            return row

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Revoked())
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 401


def test_an_embed_code_for_a_deactivated_user_opens_nothing(reader, reader_state):
    import json as _json

    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key
    from src.repositories import users_repo

    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    code = "embed-code-for-a-leaver"
    coordination().kv_set(
        embed_code_key(code),
        _json.dumps(
            {
                "artifact_id": "pub_1",
                "share_id": SHARE,
                "number": 1,
                "user_id": ANALYST,
                "host": HOST,
                "read_only": True,
            }
        ),
        ttl_s=60,
    )
    users_repo().update(ANALYST, active=False)
    response = reader.get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML)
    assert response.status_code == 401


# -- #10: a data token is bound to the reader session that minted it ----------


def _data_token_from_page(client: TestClient) -> str:
    import re

    page = client.get(f"/p/{SHARE}", headers=HTML)
    assert page.status_code == 200, page.text
    match = re.search(r'data-token="([^"]+)"', page.text)
    assert match, "the page carried no data token"
    return match.group(1)


@pytest.fixture
def live_reader(reader, reader_state, monkeypatch):
    from app.api import artifacts_reader

    class _Live:
        def manifest_for(self, artifact, *, viewer=None):
            return {"mode": "shared", "queries": [], "generation": 1, "viewer_id": (viewer or {}).get("id")}

    reader_state["artifact"].update(
        visibility="instance",
        owner_user_id=ANALYST,
        data_mode="shared",
        data_identity_user_id=ANALYST,
        share_generation=0,
        status="published",
    )
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda *a, **k: None)
    app = reader.app
    app.dependency_overrides[artifacts_reader.live_data_dependency] = lambda: _Live()
    try:
        yield reader
    finally:
        app.dependency_overrides.pop(artifacts_reader.live_data_dependency, None)


def test_a_data_token_from_a_live_session_reads(live_reader):
    client = _session(live_reader, ANALYST)
    token = _data_token_from_page(client)
    fresh = TestClient(live_reader.app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_a_data_token_dies_with_a_view_as_change(live_reader):
    client = _session(live_reader, ANALYST, view_as=True, viewer_user_id=ADMIN)
    token = _data_token_from_page(client)
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    fresh = TestClient(live_reader.app, base_url=BASE_URL)
    response = fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_an_admins_own_data_token_dies_when_they_start_view_as(live_reader, reader_state):
    reader_state["artifact"].update(owner_user_id=ADMIN)
    client = _session(live_reader, ADMIN)
    token = _data_token_from_page(client)
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    fresh = TestClient(live_reader.app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_a_data_token_never_outlives_its_session(live_reader):
    client = _session(live_reader, ANALYST, ttl_s=60)
    token = _data_token_from_page(client)
    from app.auth.jwt import verify_token

    claims = verify_token(token)
    assert claims["exp"] <= int(time.time()) + 61


def _sign_out(client: TestClient) -> None:
    client.get("/_signout", headers=HTML)
    done = client.post("/_signout", data={"csrf_token": client.cookies[CSRF_COOKIE]}, headers={**HTML, **SAME_ORIGIN})
    assert done.status_code == 200, done.text


def test_sign_out_revokes_the_cookie_server_side(reader, reader_state):
    """A replayed copy of the cookie is dead after sign-out, not just forgotten."""
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    captured = client.cookies[VIEWER_COOKIE]
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 200
    _sign_out(client)
    replay = TestClient(reader.app, base_url=BASE_URL)
    replay.cookies.set(VIEWER_COOKIE, captured, domain=HOST)
    assert replay.get(f"/p/{SHARE}", headers=JSON).status_code == 401


def test_sign_out_ends_only_that_reader_session(reader, reader_state):
    """Another reader session of the same user (another browser) is untouched."""
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    other = _session(TestClient(reader.app, base_url=BASE_URL), ANALYST)
    _sign_out(_session(reader, ANALYST))
    assert other.get(f"/p/{SHARE}", headers=JSON).status_code == 200


def test_a_data_token_dies_with_a_reader_sign_out(live_reader):
    client = _session(live_reader, ANALYST)
    token = _data_token_from_page(client)
    fresh = TestClient(live_reader.app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    _sign_out(client)
    response = fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_a_cookie_without_a_reader_session_id_attests_nobody(reader, reader_state):
    """Only a session sign-out can revoke is accepted."""
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import HOST_CLAIM, ISSUED_MS_CLAIM, VIEWER_TOKEN_TYPE

    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    legacy = create_access_token(
        ANALYST,
        "",
        timedelta(hours=1),
        typ=VIEWER_TOKEN_TYPE,
        extra_claims={HOST_CLAIM: HOST, ISSUED_MS_CLAIM: int(time.time() * 1000)},
    )
    reader.cookies.set(VIEWER_COOKIE, legacy, domain=HOST)
    assert reader.get(f"/p/{SHARE}", headers=JSON).status_code == 401


def test_an_unbound_data_token_is_refused(live_reader):
    token = mint_data_token({"id": "pub_1", "share_generation": 0}, user_id=ANALYST, queries_hash="")
    response = live_reader.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


# -- #11: cookie-authenticated writes need this host's own Origin -------------


@pytest.mark.parametrize(
    "origin",
    [None, "https://evil.agnes.example.com", "https://agnes.example.com", "http://hub.agnes.example.com.evil"],
)
def test_a_comment_write_needs_the_hosts_own_origin(reader, reader_state, origin):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    headers = dict(JSON)
    if origin:
        headers["Origin"] = origin
    response = client.post(f"/p/{SHARE}/comments", json={"body": "x"}, headers=headers)
    assert response.status_code == 403
    assert response.json()["error"] == "origin_not_allowed"
    assert reader_state["service"].comment_calls == []


def test_a_comment_write_from_the_host_itself_is_accepted(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    response = client.post(f"/p/{SHARE}/comments", json={"body": "x"}, headers={**JSON, **SAME_ORIGIN})
    assert response.status_code == 201, response.text


def test_a_delete_needs_the_hosts_own_origin(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    response = client.delete(f"/p/{SHARE}/comments/pct_1", headers={**JSON, "Origin": "https://evil.example"})
    assert response.status_code == 403
    assert reader_state["service"].comment_calls == []


def test_a_text_plain_comment_body_is_refused(reader, reader_state):
    """``text/plain`` is a CORS-simple type: no preflight, so it is exactly
    what a cross-origin form or ``fetch`` would send."""
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    response = client.post(
        f"/p/{SHARE}/comments",
        content=b'{"body": "x"}',
        headers={**JSON, **SAME_ORIGIN, "Content-Type": "text/plain"},
    )
    assert response.status_code == 415
    assert reader_state["service"].comment_calls == []


@pytest.mark.parametrize("origin", [None, "https://evil.agnes.example.com"])
def test_unlock_needs_the_hosts_own_origin(reader, reader_state, origin):
    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    reader.get(f"/p/{SHARE}", headers=HTML)
    headers = dict(HTML)
    if origin:
        headers["Origin"] = origin
    response = reader.post(
        f"/p/{SHARE}/unlock",
        data={"password": "partner-2027", "csrf_token": reader.cookies[CSRF_COOKIE]},
        headers=headers,
        follow_redirects=False,
    )
    assert response.status_code == 403


@pytest.mark.parametrize("origin", [None, "https://evil.agnes.example.com"])
def test_sign_out_needs_the_hosts_own_origin(reader, origin):
    client = _session(reader, ANALYST)
    client.get("/_signout", headers=HTML)
    headers = dict(HTML)
    if origin:
        headers["Origin"] = origin
    response = client.post("/_signout", data={"csrf_token": client.cookies[CSRF_COOKIE]}, headers=headers)
    assert response.status_code == 403
    assert VIEWER_COOKIE in client.cookies


# -- #12: every password check is charged to the same attempt budget ----------


def test_the_password_header_is_charged_to_the_artifact_budget(reader, reader_state, monkeypatch):
    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    monkeypatch.setattr("app.artifacts.reader_auth.UNLOCK_PER_ARTIFACT_PER_HOUR", 3)
    statuses = [reader.get(f"/p/{SHARE}", headers={**JSON, PASSWORD_HEADER: "wrong"}).status_code for _ in range(3)]
    assert statuses == [401, 401, 401]
    # The budget is spent: even the right password is not tried any more.
    spent = reader.get(f"/p/{SHARE}", headers={**JSON, PASSWORD_HEADER: "partner-2027"})
    assert spent.status_code == 429


def test_the_password_header_and_the_form_share_one_ip_budget(reader, reader_state, monkeypatch):
    from app.auth.rate_limit import limiter

    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr("app.artifacts.reader_auth.PASSWORD_GUESS_LIMIT", "3/hour")
    limiter.reset()
    try:
        for _ in range(2):
            assert reader.get(f"/p/{SHARE}", headers={**JSON, PASSWORD_HEADER: "wrong"}).status_code == 401
        reader.get(f"/p/{SHARE}", headers=HTML)
        form = reader.post(
            f"/p/{SHARE}/unlock",
            data={"password": "wrong", "csrf_token": reader.cookies[CSRF_COOKIE]},
            headers={**HTML, **SAME_ORIGIN},
            follow_redirects=False,
        )
        assert form.status_code == 401
        spent = reader.get(f"/p/{SHARE}", headers={**JSON, PASSWORD_HEADER: "partner-2027"})
        assert spent.status_code == 429
    finally:
        limiter.reset()


def test_a_valid_unlock_cookie_is_not_charged(reader, reader_state, monkeypatch):
    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    monkeypatch.setattr("app.artifacts.reader_auth.UNLOCK_PER_ARTIFACT_PER_HOUR", 1)
    reader.cookies.set(unlock_cookie_name(SHARE), mint_unlock_cookie(SHARE, 1), domain=HOST)
    for _ in range(3):
        assert reader.get(f"/p/{SHARE}", headers=JSON).status_code == 200
