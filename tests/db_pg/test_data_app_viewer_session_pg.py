from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import yaml

from app.chat.types import Surface
from tests.helpers.analytics_catalog import GateCatalog
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.test_query_passthrough import _BoomClientBqAccess, _RecordingAnalytics, _UserRunner

SLUG = "viewer-app"
TABLE_ID = "bq.fin.ue"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _Body(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"hello from app"

    async def aclose(self) -> None:
        pass


class _Upstream:
    def __init__(self):
        self.requests: list[httpx.Request] = []

    def client(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(200, headers={"content-type": "text/plain"}, stream=_Body())

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    import app.api.data_apps_proxy as proxy_api
    import connectors.bigquery.delegated as sa_bq
    from app.auth.jwt import create_access_token
    from app.coordination.factory import reset_coordination_for_tests
    from src.repositories import data_apps_repo, table_registry_repo, users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", "Z3Vlc3Mtd2hhdC10aGlzLWlzLWEtZmVybmV0LWtleS0wMDE=")
    client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True, "allow_same_origin": True}}))
    from app import instance_config

    instance_config._instance_config = None
    reset_coordination_for_tests()

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    repo = data_apps_repo()
    app_id = repo.create(slug=SLUG, name="Viewer app", owner_user_id="owner1")
    repo.set_state(app_id, "running")
    repo.update(app_id, service_token_id="svc-1")
    repo.set_data_identity(SLUG, "viewer")
    table_registry_repo().register(
        id=TABLE_ID, name="ue", source_type="bigquery", bucket="fin", source_table="ue", query_mode="remote"
    )

    monkeypatch.setattr(
        "src.grant_intersection.compute_viewer_intersection",
        lambda owner_id, viewer_id, conn=None: {"table": frozenset({TABLE_ID}), "data_app": frozenset({SLUG})},
    )
    set_bigquery_connection_mode("passthrough")
    service = _BoomClientBqAccess()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: service)
    monkeypatch.setattr(sa_bq, "get_valid_access_token", lambda user_id, *, connection_key: (f"tok-{user_id}", 1))
    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(_RecordingAnalytics()), raising=False
    )
    runner = _UserRunner()
    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", runner)
    upstream = _Upstream()
    monkeypatch.setattr(proxy_api, "_upstream_client", upstream.client)
    return SimpleNamespace(
        client=client,
        runner=runner,
        upstream=upstream,
        browser_token=create_access_token("owner1", "owner@test.com"),
        pg_engine=pg_engine,
        monkeypatch=monkeypatch,
    )


def _session(origin: str) -> str:
    from src.repositories import chat_session_repo

    surface = Surface.API if origin == "agent_pat" else Surface.WEB
    agent_id = "agent-1" if origin == "agent_pat" else None
    return (
        chat_session_repo()
        .create_session(user_email="owner@test.com", surface=surface, agent_id=agent_id, origin=origin)
        .id
    )


def _sandbox_token(session_id: str) -> str:
    from app.auth.access import mint_session_jwt

    return mint_session_jwt("owner@test.com", session_id)


def _viewer_token_via_preview(world, token: str) -> str:
    from app.auth.data_app_viewer import VIEWER_TOKEN_HEADER

    grant = world.client.post(f"/api/data-apps/{SLUG}/preview-grant", headers=_auth(token))
    assert grant.status_code == 200, grant.text
    cookie = grant.json()["preview_cookie"].split(";", 1)[0]
    served = world.client.get(f"/apps/{SLUG}/hello", headers={"cookie": cookie})
    assert served.status_code == 200, served.text
    return world.upstream.requests[-1].headers[VIEWER_TOKEN_HEADER]


def _query(world, viewer_token: str):
    return world.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(viewer_token))


def test_a_refused_session_gets_no_preview_grant(world):
    r = world.client.post(f"/api/data-apps/{SLUG}/preview-grant", headers=_auth(_sandbox_token(_session("agent_pat"))))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"
    assert "set-cookie" not in r.headers


def test_a_refused_session_gets_no_viewer_data_token_from_the_proxy(world):
    r = world.client.get(f"/apps/{SLUG}/hello", headers=_auth(_sandbox_token(_session("agent_pat"))))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"
    assert world.upstream.requests == []


def test_a_person_session_previews_and_reads(world):
    viewer_token = _viewer_token_via_preview(world, _sandbox_token(_session("session")))

    r = _query(world, viewer_token)

    assert r.status_code == 200, r.text
    assert [call["bq"].user_id for call in world.runner.calls] == ["owner1"]


def test_a_session_escalated_after_minting_is_refused_at_read_time(world):
    from src.source_access.session_origin import mark_driven_by_agent_pat

    session_id = _session("session")
    viewer_token = _viewer_token_via_preview(world, _sandbox_token(session_id))
    mark_driven_by_agent_pat(session_id)

    r = _query(world, viewer_token)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"
    assert world.runner.calls == []


def test_a_browser_viewer_previews_and_reads(world):
    viewer_token = _viewer_token_via_preview(world, world.browser_token)

    r = _query(world, viewer_token)

    assert r.status_code == 200, r.text
    assert [call["bq"].user_id for call in world.runner.calls] == ["owner1"]


def test_a_refused_session_gets_no_viewer_data_token_on_a_websocket(world, monkeypatch):
    import websockets
    from starlette.websockets import WebSocketDisconnect

    connected: list[dict] = []
    monkeypatch.setattr(websockets, "connect", lambda url, **kw: connected.append(kw))

    with (
        pytest.raises(WebSocketDisconnect) as exc,
        world.client.websocket_connect(f"/apps/{SLUG}/ws", headers=_auth(_sandbox_token(_session("agent_pat")))) as ws,
    ):
        ws.receive_text()

    assert exc.value.code == 4403
    assert connected == []


def _pat(name: str, extra_claims: dict | None = None) -> tuple[str, str]:
    import hashlib
    import uuid
    from datetime import UTC, datetime, timedelta

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token("owner1", "owner@test.com", token_id=token_id, typ="pat", extra_claims=extra_claims)
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name=name,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    return token_id, token


def _viewer_token_via_bearer(world, token: str) -> str:
    from app.auth.data_app_viewer import VIEWER_TOKEN_HEADER

    served = world.client.get(f"/apps/{SLUG}/hello", headers=_auth(token))
    assert served.status_code == 200, served.text
    return world.upstream.requests[-1].headers[VIEWER_TOKEN_HEADER]


@pytest.mark.parametrize("rescoped", [False, True], ids=["pat", "rescoped"])
@pytest.mark.parametrize("mint", [_viewer_token_via_bearer, _viewer_token_via_preview], ids=["direct", "preview"])
def test_a_viewer_token_dies_with_the_pat_it_was_minted_from(world, mint, rescoped):
    from src.repositories import access_token_repo

    pat_id, pat = _pat("cli")
    if rescoped:
        _, pat = _pat("cli-admin", {"scope": "cli-login", "parent_token_id": pat_id})
    viewer_token = mint(world, pat)
    assert _query(world, viewer_token).status_code == 200

    access_token_repo().revoke(pat_id)

    r = _query(world, viewer_token)
    assert r.status_code == 401, r.text
    assert world.runner.calls[1:] == []


def _browser_session(world) -> tuple[str, object]:
    import sqlalchemy as sa

    def revoke() -> None:
        with world.pg_engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE users SET session_revoked_before = now() + interval '1 minute' WHERE id = 'owner1'")
            )

    return world.browser_token, revoke


def _expiring_browser_session(world) -> tuple[str, object]:
    from datetime import UTC, datetime, timedelta

    from app.auth import pat_resolver
    from app.auth.jwt import create_access_token

    token = create_access_token("owner1", "owner@test.com", expires_delta=timedelta(minutes=1))

    class _AfterSessionExpiry(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz or UTC) + timedelta(minutes=2)

    return token, lambda: world.monkeypatch.setattr(pat_resolver, "datetime", _AfterSessionExpiry)


def _mcp_oauth(world) -> tuple[str, object]:
    import time

    from app.auth.jwt import create_access_token
    from src.repositories import oauth_clients_repo

    token = create_access_token("owner1", "owner@test.com", extra_claims={"scope": "mcp-oauth"})
    oauth_clients_repo().save_access_token(
        token=token, client_id="test-connector", scopes=[], expires_at=int(time.time()) + 3600, subject="owner1"
    )
    return token, lambda: oauth_clients_repo().revoke_access_token(token)


@pytest.mark.parametrize(
    "credential",
    [_browser_session, _expiring_browser_session, _mcp_oauth],
    ids=["session", "expired-session", "mcp-oauth"],
)
@pytest.mark.parametrize("mint", [_viewer_token_via_bearer, _viewer_token_via_preview], ids=["direct", "preview"])
def test_a_viewer_token_dies_with_the_session_or_connector_token_it_was_minted_from(world, mint, credential):
    token, revoke = credential(world)
    viewer_token = mint(world, token)
    assert _query(world, viewer_token).status_code == 200

    revoke()

    r = _query(world, viewer_token)
    assert r.status_code == 401, r.text
    assert world.runner.calls[1:] == []


def test_a_viewer_app_stops_serving_data_when_its_owner_is_deactivated(world):
    from app.auth.jwt import create_access_token
    from src.auth_error_literals import AUTH_DETAIL_BY_REASON
    from src.repositories import data_app_collaborators_repo, data_apps_repo, users_repo

    app_id = data_apps_repo().get_by_slug(SLUG)["id"]
    data_app_collaborators_repo().replace_for_app(app_id, [("user", "analyst1")], "owner1")
    viewer_token = _viewer_token_via_preview(world, create_access_token("analyst1", "analyst@test.com"))
    assert _query(world, viewer_token).status_code == 200
    served = len(world.runner.calls)

    users_repo().update(id="owner1", active=False)
    r = _query(world, viewer_token)

    assert r.status_code == 401, r.text
    assert r.json()["detail"] == AUTH_DETAIL_BY_REASON["data_app_owner_deactivated"]
    assert len(world.runner.calls) == served
