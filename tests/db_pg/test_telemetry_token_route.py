import pytest

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.jwt import verify_token
from src.repositories import access_token_repo
from tests.db_pg._parity_sweep_util import build_seeded_client


@pytest.fixture
def seeded_app(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token

    return {
        "client": client,
        "admin_token": admin_token,
        "analyst_token": create_access_token("analyst1", "analyst@test.com"),
    }


def _revoked(minted):
    return access_token_repo().get_by_id(minted["id"])["revoked_at"] is not None


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _cli_login_pat(seeded_app):
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id="analyst1",
        email="analyst@test.com",
        token_id=token_id,
        typ="pat",
        extra_claims={"scope": "cli-login"},
    )
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="cli",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None,
        surface="all",
    )
    return jwt_token


def test_a_cli_login_token_mints_a_telemetry_token(seeded_app):
    pat = _cli_login_pat(seeded_app)
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=_bearer(pat))
    assert r.status_code == 201, r.text
    assert r.json()["expires_at"] is None
    assert r.json()["name"] == "telemetry · laptop"
    assert verify_token(r.json()["token"])["scope"] == "telemetry"


def test_minting_twice_for_one_device_replaces_the_token(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    first = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).json()
    second = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).json()
    assert _revoked(first)
    assert not _revoked(second)


def test_another_device_keeps_its_token(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    other = client.post("/auth/tokens/telemetry", json={"device": "desktop"}, headers=h).json()
    client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h)
    assert not _revoked(other)


def test_a_telemetry_token_cannot_mint_another(seeded_app):
    minted = mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="t", scope="telemetry", expires_in_days=None),
        allowed_scopes={"telemetry"},
    )
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}, headers=_bearer(minted.token))
    assert r.status_code == 401


def test_a_non_person_scope_token_cannot_mint_one(seeded_app):
    minted = mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="svc", scope="data-app-service:x"),
        allowed_scopes={"data-app-service:x"},
    )
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}, headers=_bearer(minted.token))
    assert r.status_code in (401, 403)


def test_unauthenticated_is_refused(seeded_app):
    assert seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}).status_code == 401


def test_the_device_is_validated(seeded_app):
    h = _bearer(seeded_app["analyst_token"])
    for bad in ("", "   ", "x" * 61, "tab\there", "m\u00e1c"):
        r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": bad}, headers=h)
        assert r.status_code == 422


@pytest.mark.parametrize(
    "extra, named",
    [
        ({"ttl_seconds": 3600}, "ttl_seconds"),
        ({"expires_in_days": 1}, "expires_in_days"),
        ({"expires_in_days": None}, "expires_in_days"),
        ({"lifetime": "1h"}, "lifetime"),
    ],
)
def test_a_requested_lifetime_is_refused_and_mints_nothing(seeded_app, extra, named):
    h = _bearer(seeded_app["analyst_token"])
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "laptop", **extra}, headers=h)
    assert r.status_code == 422, r.text
    assert named in r.text
    assert not [t for t in access_token_repo().list_for_user("analyst1") if t["name"] == "telemetry · laptop"]


def test_the_device_name_is_stripped(seeded_app):
    h = _bearer(seeded_app["analyst_token"])
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "  laptop  "}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "telemetry · laptop"


def test_a_service_account_pat_cannot_mint(seeded_app):
    from src.repositories import users_repo

    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    minted = mint_pat("svc1", "svc@test.com", CreateTokenRequest(name="svc", scope="general"))
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}, headers=_bearer(minted.token))
    assert r.status_code == 403
    assert [t for t in access_token_repo().list_for_user("svc1") if t["name"].startswith("telemetry")] == []


def _active_telemetry(user_id):
    return [
        t
        for t in access_token_repo().list_for_user(user_id, include_revoked=False)
        if t["name"].startswith("telemetry")
    ]


def test_a_person_is_capped_at_twenty_active_telemetry_tokens(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    for n in range(20):
        assert client.post("/auth/tokens/telemetry", json={"device": f"d{n}"}, headers=h).status_code == 201
    over = client.post("/auth/tokens/telemetry", json={"device": "one-too-many"}, headers=h)
    assert over.status_code == 409
    assert "too many active telemetry tokens" in over.json()["detail"]
    assert "agnes auth token revoke" in over.json()["detail"]
    assert len(_active_telemetry("analyst1")) == 20


def test_replacing_a_device_at_the_cap_still_works(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    for n in range(20):
        client.post("/auth/tokens/telemetry", json={"device": f"d{n}"}, headers=h)
    again = client.post("/auth/tokens/telemetry", json={"device": "d3"}, headers=h)
    assert again.status_code == 201
    assert len(_active_telemetry("analyst1")) == 20


def test_other_peoples_tokens_do_not_count_toward_the_cap(seeded_app):
    client = seeded_app["client"]
    for n in range(20):
        client.post("/auth/tokens/telemetry", json={"device": f"d{n}"}, headers=_bearer(seeded_app["analyst_token"]))
    r = client.post("/auth/tokens/telemetry", json={"device": "mine"}, headers=_bearer(seeded_app["admin_token"]))
    assert r.status_code == 201


def test_duckdb_answers_the_typed_501_and_mints_nothing(tmp_path, monkeypatch):
    from app.auth.jwt import create_access_token

    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, _ = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    h = _bearer(create_access_token("analyst1", "analyst@test.com"))
    r = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h)
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"
    assert [t for t in access_token_repo().list_for_user("analyst1") if t["name"].startswith("telemetry")] == []


def test_a_failed_mint_revokes_nothing(seeded_app, monkeypatch):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    first = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).json()

    def boom(*args, **kwargs):
        raise RuntimeError("mint failed")

    monkeypatch.setattr("app.api.tokens.mint_pat", boom)
    with pytest.raises(RuntimeError):
        client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h)
    assert not _revoked(first)


def test_a_general_token_with_a_telemetry_name_is_not_replaced_or_counted(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    general = mint_pat(
        "analyst1", "analyst@test.com", CreateTokenRequest(name="telemetry · laptop", expires_in_days=30)
    )
    assert client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).status_code == 201
    assert not _revoked({"id": general.id})
    for n in range(19):
        assert client.post("/auth/tokens/telemetry", json={"device": f"d{n}"}, headers=h).status_code == 201
    assert not _revoked({"id": general.id})


def test_parallel_mints_for_new_devices_respect_the_cap(seeded_app):
    from concurrent.futures import ThreadPoolExecutor

    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    for n in range(18):
        client.post("/auth/tokens/telemetry", json={"device": f"d{n}"}, headers=h)

    def _mint(n):
        return client.post("/auth/tokens/telemetry", json={"device": f"new{n}"}, headers=h).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(_mint, range(8)))

    assert codes.count(201) == 2, codes
    assert codes.count(409) == 6, codes
    assert len(_active_telemetry("analyst1")) == 20


def test_a_telemetry_token_ends_with_a_revoked_or_deleted_pat_but_not_an_expired_one(seeded_app):
    from datetime import UTC, datetime, timedelta

    client = seeded_app["client"]
    tokens = {}
    for how in ("revoke", "delete", "expire", "keep"):
        parent = mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name=f"p-{how}", expires_in_days=30))
        r = client.post("/auth/tokens/telemetry", json={"device": how}, headers=_bearer(parent.token))
        assert r.status_code == 201, r.text
        tokens[how] = (parent.id, r.json()["token"])
    repo = access_token_repo()
    repo.revoke(tokens["revoke"][0])
    repo.delete(tokens["delete"][0])
    row = repo.get_by_id(tokens["expire"][0])
    repo.delete(row["id"])
    repo.create(
        id=row["id"],
        user_id=row["user_id"],
        name=row["name"],
        token_hash=row["token_hash"],
        prefix=row["prefix"],
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        scopes=row["scopes"],
    )
    session = client.post(
        "/auth/tokens/telemetry", json={"device": "browser"}, headers=_bearer(seeded_app["analyst_token"])
    )

    def otlp(token):
        return client.post(
            "/api/otlp/v1/logs",
            content=b"",
            headers={**_bearer(token), "Content-Type": "application/x-protobuf"},
        ).status_code

    assert otlp(tokens["revoke"][1]) == 401
    assert otlp(tokens["delete"][1]) == 401
    assert otlp(tokens["expire"][1]) == 200
    assert otlp(tokens["keep"][1]) == 200
    assert otlp(session.json()["token"]) == 200


def test_a_telemetry_token_minted_by_a_successor_ends_with_the_first_pat(seeded_app):
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import PARENT_TOKEN_ID_CLAIM

    client = seeded_app["client"]
    first = _cli_login_pat(seeded_app)
    successor_id = str(uuid.uuid4())
    successor = create_access_token(
        user_id="analyst1",
        email="analyst@test.com",
        token_id=successor_id,
        typ="pat",
        extra_claims={"scope": "cli-login", PARENT_TOKEN_ID_CLAIM: verify_token(first)["jti"]},
    )
    access_token_repo().create(
        id=successor_id,
        user_id="analyst1",
        name="cli successor",
        token_hash=hashlib.sha256(successor.encode()).hexdigest(),
        prefix=successor_id.replace("-", "")[:8],
        surface="all",
    )
    r = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=_bearer(successor))
    assert r.status_code == 201, r.text

    access_token_repo().revoke(verify_token(first)["jti"])

    otlp = client.post(
        "/api/otlp/v1/logs",
        content=b"",
        headers={**_bearer(r.json()["token"]), "Content-Type": "application/x-protobuf"},
    )
    assert otlp.status_code == 401


def _resolve_everywhere(token):
    from starlette.requests import Request

    from app.auth.pat_resolver import resolve_token_to_user

    request = Request(
        {"type": "http", "method": "GET", "path": "/api/catalog/tables", "headers": [], "query_string": b""}
    )
    return resolve_token_to_user(
        None,
        token,
        request,
        allow_data_app_git_scope=True,
        allow_data_app_preview_scope=True,
        allow_telemetry_scope=True,
    )


@pytest.mark.parametrize(
    "scope",
    ["data-app-preview:demo", "data-app-git:demo", "data-app:demo", "chat", "mcp-oauth", "cli-login", "loadtest"],
)
def test_a_pat_stored_with_a_scope_no_route_issues_is_refused(seeded_app, scope):
    minted = mint_pat(
        "analyst1", "analyst@test.com", CreateTokenRequest(name="legacy", scope=scope), allowed_scopes={scope}
    )
    assert _resolve_everywhere(minted.token) == (None, "pat_scope_forbidden")
    assert seeded_app["client"].get("/api/catalog/tables", headers=_bearer(minted.token)).status_code == 401
    assert access_token_repo().get_by_id(minted.id)["revoked_at"] is None


def test_an_expiring_telemetry_pat_resolves_only_for_a_service_account(seeded_app):
    from src.repositories import users_repo

    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    person = mint_pat(
        "analyst1", "analyst@test.com", CreateTokenRequest(name="t", scope="telemetry"), allowed_scopes={"telemetry"}
    )
    service = mint_pat(
        "svc1", "svc@test.com", CreateTokenRequest(name="t", scope="telemetry"), allowed_scopes={"telemetry"}
    )
    device = mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="telemetry · old", scope="telemetry", expires_in_days=None),
        allowed_scopes={"telemetry"},
    )
    assert _resolve_everywhere(person.token) == (None, "pat_scope_forbidden")
    assert _resolve_everywhere(service.token)[0]["id"] == "svc1"
    assert _resolve_everywhere(device.token)[0]["id"] == "analyst1"
    for scope in ("general", "bootstrap-analyst"):
        minted = mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="g", scope=scope))
        assert _resolve_everywhere(minted.token)[0]["id"] == "analyst1"


def test_expired_legacy_telemetry_pats_leave_the_cap(seeded_app):
    from datetime import UTC, datetime, timedelta

    for n in range(20):
        access_token_repo().create(
            id=f"legacy-{n}",
            user_id="analyst1",
            name=f"telemetry · legacy-{n}",
            token_hash=f"h{n}",
            prefix=f"legacy{n:02d}",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            scopes="telemetry",
        )
    r = seeded_app["client"].post(
        "/auth/tokens/telemetry", json={"device": "new-laptop"}, headers=_bearer(seeded_app["analyst_token"])
    )
    assert r.status_code == 201, r.text


def _unscoped_row_pat(user_id, email, scope, expires_delta, **claims):
    import hashlib
    import uuid
    from datetime import UTC, datetime

    from app.auth.jwt import create_access_token

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id,
        email=email,
        token_id=token_id,
        typ="pat",
        expires_delta=expires_delta,
        omit_exp=expires_delta is None,
        extra_claims={"scope": scope, **claims},
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="legacy",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None if expires_delta is None else datetime.now(UTC) + expires_delta,
    )
    return jwt_token


def test_a_pat_with_no_stored_scope_is_judged_by_its_claim(seeded_app):
    from datetime import timedelta

    from src.repositories import data_apps_repo, users_repo

    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    data_apps_repo().create(slug="owned", name="Owned", owner_user_id="analyst1")
    data_apps_repo().create(slug="foreign", name="Foreign", owner_user_id="admin1")
    year, grant = timedelta(days=365), timedelta(seconds=1800)
    refused = [
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app-preview:demo", year),
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app-preview:demo", None),
        _unscoped_row_pat("analyst1", "analyst@test.com", "telemetry", timedelta(days=90)),
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app:foreign", year),
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app:missing", year),
    ]
    resolved = [
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app-preview:demo", grant),
        _unscoped_row_pat("analyst1", "analyst@test.com", "telemetry", None),
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app-git:demo", year),
        _unscoped_row_pat("svc1", "svc@test.com", "telemetry", timedelta(days=90)),
        _unscoped_row_pat("analyst1", "analyst@test.com", "data-app:owned", year),
    ]
    assert [_resolve_everywhere(t) for t in refused] == [(None, "pat_scope_forbidden")] * 5
    assert [_resolve_everywhere(t)[1] for t in resolved] == [None] * 5


def test_a_successor_of_a_pat_stored_with_a_scope_no_route_issues_is_refused(seeded_app):
    from app.auth.pat_resolver import PARENT_TOKEN_ID_CLAIM

    parent = mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="legacy", scope="cli-login"),
        allowed_scopes={"cli-login"},
    )
    successor = _unscoped_row_pat(
        "analyst1", "analyst@test.com", "telemetry", None, **{PARENT_TOKEN_ID_CLAIM: parent.id}
    )
    assert _resolve_everywhere(successor) == (None, "pat_scope_forbidden")
