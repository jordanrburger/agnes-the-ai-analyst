from __future__ import annotations

import base64
import hashlib
import json
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from app.auth.jwt import create_access_token
from app.secrets_vault import _reset_ephemeral_key_for_tests

BASE = "/api/knowledge-imports"
SITE = "acme.atlassian.net"
SECRETS = ("AT1", "RT1", "AT2", "RT2", "client-secret-value", "api-token-value")
EMAIL = "admin@example.test"


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from app import instance_config, switches
    from src.knowledge_import import atlassian
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.test")

    flags = {"confluence_import": True}
    real_switch = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real_switch(name))

    cfg: dict[tuple, object] = {
        ("knowledge_import", "confluence", "client_id"): "client-id",
        ("knowledge_import", "confluence", "allowed_site"): SITE,
    }
    real_get = instance_config.get_value
    monkeypatch.setattr(
        instance_config,
        "get_value",
        lambda *keys, default=None: cfg[keys] if keys in cfg else real_get(*keys, default=default),
    )

    world = SimpleNamespace(
        resources=[{"id": "cloud-1", "url": f"https://{SITE}", "name": "acme"}],
        refresh="ok",
        calls=[],
        scope="read:me offline_access",
    )

    def fake_send(method, url, *, headers, body=None):
        world.calls.append((method, url, body))
        if url == atlassian.TOKEN_URL:
            if body["grant_type"] == "authorization_code":
                data = {"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600, "scope": world.scope}
                return 200, json.dumps(data).encode()
            if world.refresh == "invalid_grant":
                return 403, json.dumps({"error": "invalid_grant", "error_description": "Unknown RT1"}).encode()
            data = {"access_token": "AT2", "refresh_token": "RT2", "expires_in": 3600, "scope": world.scope}
            return 200, json.dumps(data).encode()
        if url == atlassian.RESOURCES_URL:
            return 200, json.dumps(world.resources).encode()
        if url == atlassian.ME_URL:
            return 200, json.dumps({"account_id": "acc-1", "email": EMAIL}).encode()
        if url.endswith("/wiki/rest/api/user/current"):
            expected = "Basic " + base64.b64encode(f"{EMAIL}:api-token-value".encode()).decode()
            if headers.get("Authorization") != expected:
                return 401, b"{}"
            return 200, json.dumps({"accountId": "acc-1"}).encode()
        if url.endswith("/_edge/tenant_info"):
            return 200, json.dumps({"cloudId": "cloud-1"}).encode()
        raise AssertionError(f"unexpected outbound call {url}")

    monkeypatch.setattr(atlassian, "_send", fake_send)

    from src.repositories import system_secrets_repo

    system_secrets_repo().upsert("confluence_import/client_secret", "client-secret-value")

    with pg_engine.begin() as conn:
        gid = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Admin'")).scalar()
    from src.repositories import user_group_members_repo, users_repo

    users_repo().create(id="admin2", email="admin2@test.com", name="Admin Two")
    user_group_members_repo().add_member("admin2", gid, source="system_seed")

    return SimpleNamespace(
        client=client,
        admin={"Authorization": f"Bearer {admin_token}"},
        engine=pg_engine,
        flags=flags,
        cfg=cfg,
        world=world,
    )


def _session(user_id: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


def _pat(user_id: str, email: str, surface: str = "all") -> dict:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return {"Authorization": f"Bearer {token}"}


def _start(env, headers=None) -> tuple[str, str]:
    r = env.client.post(BASE, headers=headers or env.admin)
    assert r.status_code == 202, r.text
    url = r.json()["authorize_url"]
    return url, parse_qs(urlsplit(url).query)["state"][0]


def _callback(env, state, headers=None, **params):
    query = {"state": state, **params}
    return env.client.get(
        f"{BASE}/confluence/callback", params=query, headers=headers or env.admin, follow_redirects=False
    )


def _outcome(response) -> str:
    assert response.status_code == 303, response.text
    return parse_qs(urlsplit(response.headers["location"]).query)["knowledge_import"][0]


def _row(env) -> dict:
    with env.engine.connect() as conn:
        row = (
            conn.execute(sa.text("SELECT * FROM knowledge_imports ORDER BY created_at DESC LIMIT 1")).mappings().first()
        )
    return dict(row) if row else {}


def _connect_oauth(env) -> dict:
    _, state = _start(env)
    assert _outcome(_callback(env, state, code="the-code")) == "connected"
    return _row(env)


def _connect_token(env, **overrides):
    body = {"site": f"https://{SITE}", "email": EMAIL, "api_token": "api-token-value", **overrides}
    return env.client.post(f"{BASE}/token", json=body, headers=env.admin)


def _leak_blob(env, *responses) -> str:
    with env.engine.connect() as conn:
        audit = conn.execute(sa.text("SELECT action, resource, CAST(params AS TEXT) FROM audit_log")).fetchall()
        imports = conn.execute(
            sa.text(
                "SELECT CAST(progress AS TEXT), CAST(report AS TEXT), error, site_url, connected_account FROM knowledge_imports"
            )
        ).fetchall()
    return str(audit) + str(imports) + "".join(r.text for r in responses)


def test_oauth_connect_encrypts_tokens_and_leaks_nothing(env):
    url, state = _start(env)
    query = parse_qs(urlsplit(url).query)
    assert url.startswith("https://auth.atlassian.com/authorize?")
    assert query["audience"] == ["api.atlassian.com"]
    assert query["prompt"] == ["consent"]
    assert query["response_type"] == ["code"]
    assert "offline_access" in query["scope"][0].split()
    assert query["redirect_uri"] == ["https://agnes.example.test/api/knowledge-imports/confluence/callback"]
    assert "code_challenge" not in query

    assert _outcome(_callback(env, state, code="the-code")) == "connected"
    row = _row(env)
    assert row["state"] == "connected" and row["auth_kind"] == "oauth" and row["cloud_id"] == "cloud-1"
    assert row["account_id"] == "acc-1" and row["site_url"] == f"https://{SITE}"
    assert bytes(row["access_token_enc"]) != b"AT1" and b"AT1" not in bytes(row["access_token_enc"])
    listing = env.client.get(BASE, headers=env.admin)
    one = env.client.get(f"{BASE}/{row['id']}", headers=env.admin)
    assert listing.status_code == 200 and one.status_code == 200
    assert listing.json()["setup"] == {
        "allowed_site": SITE,
        "allowed_site_set": True,
        "client_id_set": True,
        "client_secret_set": True,
        "public_url_set": True,
    }
    assert one.json()["connected_account"] == EMAIL
    blob = _leak_blob(env, listing, one)
    assert not [s for s in SECRETS if s in blob]


def test_forged_state_is_refused(env):
    assert _outcome(_callback(env, "not-a-state", code="c")) == "state_invalid"
    _, state = _start(env)
    assert _outcome(_callback(env, state[:-2] + "xx", code="c")) == "state_invalid"
    assert _row(env)["state"] == "connecting"
    assert not [c for c in env.world.calls if c[1].endswith("/oauth/token")]


def test_replayed_state_is_refused(env):
    _, state = _start(env)
    assert _outcome(_callback(env, state, code="c")) == "connected"
    before = _row(env)
    assert _outcome(_callback(env, state, code="c")) == "flow_consumed"
    assert _row(env)["token_generation"] == before["token_generation"]


def test_state_of_another_admin_or_session_is_refused(env):
    _, state = _start(env)
    other_admin = _session("admin2", "admin2@test.com")
    assert _outcome(_callback(env, state, headers=other_admin, code="c")) == "session_mismatch"
    assert _row(env)["access_token_enc"] is None
    other_session = _session("admin1", "admin@test.com")
    assert _outcome(_callback(env, state, headers=other_session, code="c")) == "session_mismatch"
    assert _row(env)["access_token_enc"] is None
    assert _outcome(_callback(env, state, code="c")) == "flow_consumed"


def test_state_of_an_old_generation_is_refused(env):
    _, state = _start(env)
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET generation = generation + 1"))
    assert _outcome(_callback(env, state, code="c")) == "import_changed"
    assert _row(env)["access_token_enc"] is None

    _, newer = _start(env)
    assert _connect_token(env).status_code == 200
    assert _outcome(_callback(env, newer, code="c")) == "flow_consumed"
    assert _row(env)["auth_kind"] == "token"


def test_pat_cannot_start_connect_or_use_token_path(env):
    for surface in ("all", "stack"):
        pat = _pat("admin1", "admin@test.com", surface)
        assert env.client.post(BASE, headers=pat).status_code == 403
        r = env.client.post(
            f"{BASE}/token", headers=pat, json={"site": SITE, "email": EMAIL, "api_token": "api-token-value"}
        )
        assert r.status_code == 403
    analyst = _session("analyst1", "analyst@test.com")
    assert env.client.post(BASE, headers=analyst).status_code == 403
    assert _row(env) == {}


def test_allowed_site_is_enforced_for_oauth_and_token(env):
    env.world.resources = [{"id": "cloud-9", "url": "https://other.atlassian.net", "name": "other"}]
    _, state = _start(env)
    assert _outcome(_callback(env, state, code="c")) == "site_not_allowed"
    assert _row(env)["access_token_enc"] is None

    assert _connect_token(env, site="https://other.atlassian.net").status_code == 409
    assert _connect_token(env, site="https://acme.atlassian.net:8443").status_code == 409
    assert _connect_token(env, site="http://acme.atlassian.net").status_code == 409
    assert _connect_token(env, site="https://acme.atlassian.net.evil.test").status_code == 409
    assert _row(env)["access_token_enc"] is None

    env.cfg[("knowledge_import", "confluence", "allowed_site")] = ""
    refused = env.client.post(BASE, headers=env.admin)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "allowed_site_missing"
    refused = _connect_token(env)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "allowed_site_missing"


def test_missing_client_id_and_secret_are_named(env):
    env.cfg[("knowledge_import", "confluence", "client_id")] = ""
    r = env.client.post(BASE, headers=env.admin)
    assert r.json()["detail"]["error"] == "client_id_missing"
    env.cfg[("knowledge_import", "confluence", "client_id")] = "client-id"
    assert env.client.delete(f"{BASE}/confluence/client-secret", headers=env.admin).status_code == 204
    r = env.client.post(BASE, headers=env.admin)
    assert r.json()["detail"]["error"] == "client_secret_missing"
    assert _connect_token(env).status_code == 200


def test_denied_callback_with_valid_state_leaves_no_tokens(env):
    _, state = _start(env)
    assert _outcome(_callback(env, state, error="access_denied", error_description="AT1 secret text")) == "denied"
    row = _row(env)
    assert row["state"] == "connecting" and row["access_token_enc"] is None and row["refresh_token_enc"] is None
    assert not [c for c in env.world.calls if c[1].endswith("/oauth/token")]
    assert _outcome(_callback(env, state, code="c")) == "flow_consumed"


def test_close_wipes_tokens_and_a_late_callback_cannot_restore_them(env):
    connected = _connect_token(env)
    assert connected.status_code == 200
    import_id = connected.json()["id"]
    _, state = _start(env)
    closed = env.client.post(f"{BASE}/{import_id}/close", headers=env.admin)
    assert closed.status_code == 200 and closed.json()["state"] == "closed"
    row = _row(env)
    assert row["access_token_enc"] is None and row["refresh_token_enc"] is None and row["closed_at"] is not None
    assert _outcome(_callback(env, state, code="c")) == "flow_consumed"
    assert _row(env)["access_token_enc"] is None
    again = env.client.post(f"{BASE}/{import_id}/close", headers=env.admin)
    assert again.status_code == 200 and again.json()["state"] == "closed"

    from src.repositories import knowledge_imports_repo

    assert (
        knowledge_imports_repo().store_connection(
            import_id=import_id,
            expected_generation=1,
            user_id="admin1",
            auth_kind="oauth",
            cloud_id="cloud-1",
            site_url=f"https://{SITE}",
            account_id="acc-1",
            connected_account=None,
            scopes=None,
            access_token="AT1",
            refresh_token=None,
            expires_at=None,
        )
        is None
    )
    assert _row(env)["access_token_enc"] is None


def test_close_works_with_the_switch_off_and_other_routes_404(env):
    import_id = _connect_token(env).json()["id"]
    env.flags["confluence_import"] = False
    assert env.client.get(BASE, headers=env.admin).status_code == 404
    assert env.client.get(f"{BASE}/{import_id}", headers=env.admin).status_code == 404
    assert env.client.post(BASE, headers=env.admin).status_code == 404
    assert _connect_token(env).status_code == 404
    assert env.client.get(f"{BASE}/confluence/client-secret", headers=env.admin).status_code == 404
    assert env.client.put(f"{BASE}/confluence/client-secret", headers=env.admin, json={"value": "x"}).status_code == 404
    callback = env.client.get(
        f"{BASE}/confluence/callback", params={"state": "s"}, headers=env.admin, follow_redirects=False
    )
    assert callback.status_code == 404
    closed = env.client.post(f"{BASE}/{import_id}/close", headers=env.admin)
    assert closed.status_code == 200 and closed.json()["state"] == "closed"
    assert _row(env)["access_token_enc"] is None


def test_one_open_import_per_instance(env):
    _start(env)
    _start(env)
    assert len(env.client.get(BASE, headers=env.admin).json()["imports"]) == 1
    with pytest.raises(sa.exc.IntegrityError), env.engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO knowledge_imports (id, source, state) VALUES (:i, 'confluence', 'connecting')"),
            {"i": str(uuid.uuid4())},
        )
    import_id = _row(env)["id"]
    env.client.post(f"{BASE}/{import_id}/close", headers=env.admin)
    _start(env)
    assert len(env.client.get(BASE, headers=env.admin).json()["imports"]) == 2


def test_refresh_persists_the_rotated_pair_with_a_generation_compare(env):
    from src.knowledge_import import service
    from src.repositories import knowledge_imports_repo

    row = _connect_oauth(env)
    import_id, generation = str(row["id"]), row["generation"]
    assert service.ensure_access_token(import_id, generation) == "AT1"
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET token_expires_at = now() - interval '1 minute'"))
    before = _row(env)
    assert service.ensure_access_token(import_id, generation) == "AT2"
    after = _row(env)
    assert after["token_generation"] == before["token_generation"] + 1
    creds = knowledge_imports_repo().credentials(import_id, generation)
    assert creds["access_token"] == "AT2" and creds["refresh_token"] == "RT2"

    stale = knowledge_imports_repo().rotate_tokens(
        import_id,
        expected_generation=generation,
        expected_token_generation=before["token_generation"],
        access_token="AT-stale",
        refresh_token="RT-stale",
        expires_at=None,
    )
    assert stale is False
    assert knowledge_imports_repo().credentials(import_id, generation)["access_token"] == "AT2"
    assert knowledge_imports_repo().credentials(import_id, generation + 1) is None


def test_invalid_grant_moves_the_import_to_needs_reconnect(env):
    from src.knowledge_import import service

    row = _connect_oauth(env)
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET token_expires_at = now() - interval '1 minute'"))
    env.world.refresh = "invalid_grant"
    with pytest.raises(service.ConnectError) as excinfo:
        service.ensure_access_token(str(row["id"]), row["generation"])
    assert excinfo.value.code == "reconnect_required"
    after = _row(env)
    assert after["state"] == "needs_reconnect" and after["error"] == "reconnect_required"
    assert after["access_token_enc"] is None and after["refresh_token_enc"] is None
    assert after["generation"] == row["generation"] + 1
    with env.engine.connect() as conn:
        actions = [r[0] for r in conn.execute(sa.text("SELECT action FROM audit_log"))]
    assert "knowledge_import.reconnect_required" in actions
    assert not [s for s in SECRETS if s in _leak_blob(env)]
    assert _connect_token(env).status_code == 200
    assert _row(env)["state"] == "connected" and _row(env)["id"] == row["id"]


def test_credential_deadline_sweep_closes_a_stale_import_regardless_of_activity(env):
    from src.knowledge_import import service

    stale = _connect_token(env).json()["id"]
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE knowledge_imports SET connected_at = now() - interval '15 days', updated_at = now()")
        )
    assert service.run_sweep() == {"closed": 1, "purged": 0, "orphaned": 0}
    row = _row(env)
    assert str(row["id"]) == stale and row["state"] == "closed" and row["access_token_enc"] is None
    with env.engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT resource, CAST(params AS TEXT) FROM audit_log WHERE action = 'knowledge_import.close'")
        ).all()
    assert rows and "credential_deadline" in rows[0][1]

    fresh = _connect_token(env).json()["id"]
    assert service.run_sweep() == {"closed": 0, "purged": 0, "orphaned": 0}
    assert _row(env)["state"] == "connected" and str(_row(env)["id"]) == fresh

    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE knowledge_imports SET closed_at = now() - interval '91 days' WHERE id = :i"), {"i": stale}
        )
    assert service.run_sweep()["purged"] == 1


def test_client_secret_is_write_only(env):
    r = env.client.put(f"{BASE}/confluence/client-secret", headers=env.admin, json={"value": "client-secret-value-2"})
    assert r.status_code == 204 and r.text == ""
    got = env.client.get(f"{BASE}/confluence/client-secret", headers=env.admin)
    assert got.json() == {"is_set": True}
    from src.repositories import system_secrets_repo

    assert system_secrets_repo().get("confluence_import/client_secret") == "client-secret-value-2"
    assert "client-secret-value-2" not in _leak_blob(env, got, r)
    analyst = _session("analyst1", "analyst@test.com")
    assert env.client.put(f"{BASE}/confluence/client-secret", headers=analyst, json={"value": "x"}).status_code == 403
    with env.engine.connect() as conn:
        actions = {r[0] for r in conn.execute(sa.text("SELECT action FROM audit_log"))}
    assert "knowledge_import.secret.set" in actions


def test_close_during_token_verification_stores_nothing_and_creates_no_import(env, monkeypatch):
    from src.knowledge_import import atlassian

    real_verify = atlassian.verify_api_token

    def close_then_verify(site, email, token):
        import_id = str(_row(env)["id"])
        assert env.client.post(f"{BASE}/{import_id}/close", headers=env.admin).status_code == 200
        return real_verify(site, email, token)

    monkeypatch.setattr(atlassian, "verify_api_token", close_then_verify)
    refused = _connect_token(env)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "import_changed"
    with env.engine.connect() as conn:
        open_rows = conn.execute(sa.text("SELECT count(*) FROM knowledge_imports WHERE state <> 'closed'")).scalar()
        total = conn.execute(sa.text("SELECT count(*) FROM knowledge_imports")).scalar()
    assert open_rows == 0 and total == 1
    assert _row(env)["access_token_enc"] is None


def test_superseded_oauth_callback_is_rejected_and_the_newer_attempt_stays_usable(env):
    from src.knowledge_import import service

    _, state_a = _start(env)
    flow_a = service.claim_flow(
        state=state_a,
        user_id="admin1",
        session_hash=hashlib.sha256(
            __import__("app.auth.jwt", fromlist=["verify_token_allow_expired"])
            .verify_token_allow_expired(env.admin["Authorization"].split()[1])["jti"]
            .encode()
        ).hexdigest(),
    )
    _, state_b = _start(env)
    with pytest.raises(service.ConnectError) as excinfo:
        service.complete_oauth(flow=flow_a, code="code-a")
    assert excinfo.value.code == "import_changed"
    assert _row(env)["access_token_enc"] is None
    assert _outcome(_callback(env, state_b, code="code-b")) == "connected"
    assert _row(env)["state"] == "connected"
