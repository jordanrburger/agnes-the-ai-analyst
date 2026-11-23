"""Server-side session revocation — issue #1676.

``app/auth/pat_resolver.resolve_token_to_user`` used to trust a
``typ="session"`` JWT off signature + ``exp`` alone: no DB-backed check ever
ran for it, so nothing short of deactivating the whole account could end an
individual session early. ``users.session_revoked_before`` (PG-only column,
A3 ratchet) is the fix — a per-user timestamp floor compared against the
token's ``iat``, bumped by ``users_repo().revoke_sessions(...)`` (what
``POST /auth/logout`` calls).

Runs on both backends via ``state_backend`` (mirrors
``test_parity_co_session_resolution.py``) so the DUCKDB SIDE OF THE
ASYMMETRY IS A CHECKED FACT, not an assumption: DuckDB has no such column
(frozen post-A3 schema) and ``revoke_sessions()`` is a documented no-op
there, so a revoked user's OLD token keeps resolving on that backend — the
tests assert both outcomes explicitly rather than skipping the DuckDB half.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from tests.helpers.auth import LINK_PAGE_CSRF_HEADERS

_SECRET = "test-secret-key-minimum-32-characters!!"


@pytest.fixture
def _env(state_backend, tmp_path, monkeypatch):
    """DATA_DIR + JWT secret + (DuckDB) fresh system DB, for either backend."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", _SECRET)
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)
    if state_backend == "duckdb":
        from src.db import close_system_db, get_system_db

        close_system_db()
        get_system_db()  # triggers _ensure_schema + _seed_system_groups
    return state_backend


def _clock_shifted(seconds: float) -> type[datetime]:
    class _Shifted(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=seconds)

    return _Shifted


def _token_issued_ago(user_id: str, email: str, seconds: float) -> str:
    from app.auth.jwt import create_access_token

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.auth.jwt.datetime", _clock_shifted(-seconds))
        return create_access_token(user_id, email)


def _revoke_sessions_ago(user_id: str, seconds: float) -> None:
    from src.repositories import users_repo

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("src.repositories.users_pg.datetime", _clock_shifted(-seconds))
        users_repo().revoke_sessions(user_id)


def _mint_and_seed_user(user_id: str = "u1", email: str = "u1@example.com", issued_ago: float = 0) -> str:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=email, name="U")
    return _token_issued_ago(user_id, email, issued_ago)


def test_live_session_token_resolves_on_both_backends(_env):
    from app.auth.pat_resolver import resolve_token_to_user

    tok = _mint_and_seed_user()
    user, reason = resolve_token_to_user(None, tok)
    assert reason is None, f"unexpected reject on {_env}: {reason}"
    assert user is not None
    assert user["id"] == "u1"


def test_revoke_sessions_effect_differs_by_backend(_env):
    """The whole point of the A3-ratchet trade-off, pinned as a fact: PG
    enforces the floor and refuses the old token; DuckDB has no revocation
    column and keeps accepting it (documented no-op, not silently wrong —
    see CHANGELOG.md and src/repositories/users.py::revoke_sessions)."""
    from app.auth.pat_resolver import resolve_token_to_user
    from src.repositories import users_repo

    tok = _mint_and_seed_user(issued_ago=2)
    user, reason = resolve_token_to_user(None, tok)
    assert reason is None and user is not None

    users_repo().revoke_sessions("u1")

    user2, reason2 = resolve_token_to_user(None, tok)
    if _env == "pg":
        assert user2 is None
        assert reason2 == "session_revoked"
    else:
        assert reason2 is None, "DuckDB has no revocation column — must stay a no-op, not error"
        assert user2 is not None


def test_a_fresh_login_after_revoke_still_works(_env):
    """The floor only blocks tokens minted BEFORE the revoke — a legitimate
    re-login (e.g. right after clicking Logout) must not be locked out."""
    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import resolve_token_to_user

    old_tok = _mint_and_seed_user(issued_ago=4)
    _revoke_sessions_ago("u1", 2)
    new_tok = create_access_token("u1", "u1@example.com")

    old_user, old_reason = resolve_token_to_user(None, old_tok)
    new_user, new_reason = resolve_token_to_user(None, new_tok)

    if _env == "pg":
        assert old_reason == "session_revoked"
        assert old_user is None
    else:
        assert old_reason is None  # DuckDB no-op

    assert new_reason is None, f"a fresh post-revoke login must still work on {_env}: {new_reason}"
    assert new_user is not None


def test_non_session_typ_tokens_are_unaffected_by_the_floor(_env):
    """PAT / agent_pat run their OWN DB-backed validity chain
    (`personal_access_tokens.revoked_at`); the session floor must not touch
    them — `resolve_token_to_user` should not even read
    ``session_revoked_before`` for a `typ="pat"` token."""
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import resolve_token_to_user
    from src.repositories import access_token_repo, users_repo

    users_repo().create(id="u2", email="u2@example.com", name="U2")
    users_repo().revoke_sessions("u2")  # bump the floor to "now" first

    tid = str(uuid.uuid4())
    pat = create_access_token("u2", "u2@example.com", token_id=tid, typ="pat", omit_exp=True)
    access_token_repo().create(
        id=tid,
        user_id="u2",
        name="t",
        token_hash=hashlib.sha256(pat.encode()).hexdigest(),
        prefix=tid[:8],
    )

    user, reason = resolve_token_to_user(None, pat)
    assert reason is None, f"a PAT minted after the session floor must not be caught by it on {_env}: {reason}"
    assert user is not None


# ---------------------------------------------------------------------------
# Password change / reset also bump the floor (issue #1676 remainder) —
# exercised end-to-end through the real HTTP endpoints (CSRF + cookie
# exchange included), unlike the lower-level tests above.
# ---------------------------------------------------------------------------


def _client():
    """Fresh TestClient over the app the ``_env``/``state_backend`` fixture
    just configured. Mirrors the app-construction tail of
    ``tests/db_pg/_parity_sweep_util.build_seeded_client`` without its
    admin/analyst seeding, which these tests don't need."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests._backend_pin import reregister_requires_pg_handler

    app = create_app()
    reregister_requires_pg_handler(app)
    return TestClient(app)


def _seed_password_user(user_id: str, email: str, password: str) -> None:
    from argon2 import PasswordHasher
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=email, name="U", password_hash=PasswordHasher().hash(password))


def _csrf_token(client, session_token: str) -> str:
    resp = client.get("/auth/password/change", headers={"Authorization": f"Bearer {session_token}"})
    assert resp.status_code == 200, resp.text
    token = client.cookies.get("web_csrf")
    assert token, resp.headers
    return token


def test_password_change_revokes_other_sessions_but_mints_a_working_one(_env):
    """``POST /auth/password/change`` bumps the same floor ``POST
    /auth/logout`` does, so an OLD copy of the caller's session token (a
    second device, a synced browser profile) stops working on PG — but the
    CURRENT caller must not be locked out by their own request: the response
    mints a fresh session cookie, created after the floor, that keeps
    working on both backends."""
    client = _client()
    _seed_password_user("pw-change-1", "pwchange@example.com", "orig-password-123")

    old_token = _token_issued_ago("pw-change-1", "pwchange@example.com", 2)

    csrf = _csrf_token(client, old_token)
    resp = client.post(
        "/auth/password/change",
        json={"current_password": "orig-password-123", "new_password": "brand-new-password-456"},
        headers={"Authorization": f"Bearer {old_token}", "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200, resp.text

    # The response mints a fresh `access_token` cookie for the SAME caller —
    # the TestClient persists it, so the next call authenticates with no
    # header at all, on EITHER backend.
    assert client.cookies.get("access_token"), "password change must mint a fresh session cookie"
    cookie_auth = client.get("/auth/password/change")
    assert cookie_auth.status_code == 200, cookie_auth.text

    # The OLD token is a different story per backend.
    old_reused = client.get("/auth/password/change", headers={"Authorization": f"Bearer {old_token}"})
    if _env == "pg":
        assert old_reused.status_code == 401, old_reused.text
    else:
        assert old_reused.status_code == 200, "DuckDB has no revocation column — must stay a no-op"


def test_reset_confirm_revokes_prior_sessions(_env):
    """Completing a password RESET also bumps the floor. The account was
    not "logged in" through this flow, so there is no current session to
    preserve — the resetting browser just gets an ordinary fresh login
    cookie, same as before this change — but every OTHER copy of an old
    session token for the account is cut on PG."""
    from datetime import datetime, timezone

    from app.auth.token_hash import hash_token
    from src.repositories import users_repo

    client = _client()
    _seed_password_user("pw-reset-1", "pwreset@example.com", "orig-password-123")

    old_token = _token_issued_ago("pw-reset-1", "pwreset@example.com", 2)

    users_repo().update(
        id="pw-reset-1",
        reset_token=hash_token("reset-tok-plain"),
        reset_token_created=datetime.now(timezone.utc),
    )

    resp = client.post(
        "/auth/password/reset/confirm",
        data={
            "email": "pwreset@example.com",
            "token": "reset-tok-plain",
            "password": "reset-new-password-1",
            "confirm_password": "reset-new-password-1",
        },
        headers=LINK_PAGE_CSRF_HEADERS,
    )
    assert resp.status_code == 200, resp.text  # followed the redirect to /login/password
    assert client.cookies.get("access_token"), "a completed reset must sign the user in"

    old_reused = client.get("/auth/password/change", headers={"Authorization": f"Bearer {old_token}"})
    if _env == "pg":
        assert old_reused.status_code == 401, old_reused.text
    else:
        assert old_reused.status_code == 200, "DuckDB has no revocation column — must stay a no-op"


def test_session_floor_ends_mcp_connector_access_and_refresh(_env):
    import asyncio
    import time
    from datetime import timedelta
    from types import SimpleNamespace

    from app.auth.jwt import create_access_token
    from app.auth.mcp_oauth import AgnesMCPOAuthProvider
    from app.auth.pat_resolver import resolve_token_to_user
    from src.repositories import oauth_clients_repo, users_repo

    users_repo().create(id="u1", email="u1@example.com", name="U")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.auth.jwt.datetime", _clock_shifted(-10))
        access = create_access_token(
            "u1", "u1@example.com", expires_delta=timedelta(hours=8), typ="session", extra_claims={"scope": "mcp-oauth"}
        )
    now = int(time.time())
    oauth_clients_repo().save_token_pair(
        client_id="connector",
        subject="u1",
        scopes=["read"],
        resource=None,
        access_token=access,
        access_expires_at=now + 3600,
        refresh_token="refresh-1",
        refresh_expires_at=now + 86400,
    )
    provider = AgnesMCPOAuthProvider()
    client = SimpleNamespace(client_id="connector", scope="read")

    assert asyncio.run(provider.load_access_token(access)) is not None
    assert asyncio.run(provider.load_refresh_token(client, "refresh-1")) is not None

    _revoke_sessions_ago("u1", -5)

    rest_user, rest_reason = resolve_token_to_user(None, access)
    mcp_access = asyncio.run(provider.load_access_token(access))
    mcp_refresh = asyncio.run(provider.load_refresh_token(client, "refresh-1"))
    if _env == "pg":
        assert rest_reason == "session_revoked" and rest_user is None
        assert mcp_access is None
        assert mcp_refresh is None
    else:
        assert rest_reason is None and rest_user is not None
        assert mcp_access is not None
        assert mcp_refresh is not None
