import asyncio
import gzip

import pytest
import sqlalchemy as sa

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.pat_resolver import TELEMETRY_SCOPE
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.session_telemetry_fixtures import batches


@pytest.fixture
def otlp_client(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    return client


@pytest.fixture
def telemetry_token(otlp_client):
    return mint_pat(
        "analyst1", "analyst@test.com", CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None)
    ).token


@pytest.fixture
def general_token(otlp_client):
    return mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="gen", expires_in_days=30)).token


@pytest.fixture(autouse=True)
def _reset_slots():
    from app.api import otlp

    yield
    otlp._slots = asyncio.Semaphore(otlp._MAX_CONCURRENT)


def _post(client, signal, body, token, **headers):
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/x-protobuf", **headers}
    return client.post(f"/api/otlp/v1/{signal}", content=body, headers=h)


def _logs_body():
    return next(b for b in batches("codex_basic") if b[0] == "logs")


def test_a_logs_batch_is_accepted(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, body, telemetry_token)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-protobuf")


def test_content_type_match_ignores_case_and_parameters(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, body, telemetry_token, **{"Content-Type": "Application/X-Protobuf; charset=utf-8"})
    assert r.status_code == 200


def test_pool_exhaustion_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    from app.api import otlp

    def boom(*args, **kwargs):
        raise PoolTimeoutError("pool exhausted")

    monkeypatch.setattr(otlp, "ingest", boom)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_gzip_is_accepted(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, gzip.compress(body), telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 200


def test_status_codes(otlp_client, telemetry_token):
    assert (
        otlp_client.post(
            "/api/otlp/v1/logs", content=b"", headers={"Content-Type": "application/x-protobuf"}
        ).status_code
        == 401
    )
    assert _post(otlp_client, "logs", b"\xff\x00junk", telemetry_token).status_code == 400
    assert _post(otlp_client, "logs", b"x", telemetry_token, **{"Content-Type": "application/json"}).status_code == 415
    assert _post(otlp_client, "logs", b"\x00" * (8 * 1024 * 1024 + 1), telemetry_token).status_code == 413
    bomb = gzip.compress(b"\x00" * (9 * 1024 * 1024))
    assert _post(otlp_client, "logs", bomb, telemetry_token, **{"Content-Encoding": "gzip"}).status_code == 413
    assert _post(otlp_client, "nope", b"", telemetry_token).status_code == 404
    assert _post(otlp_client, "metrics", b"\x0a\x00", telemetry_token).status_code == 200


def test_a_general_token_is_also_accepted(otlp_client, general_token):
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, general_token).status_code == 200


def test_requests_beyond_the_slots_get_503(monkeypatch, otlp_client, telemetry_token):
    from app.api import otlp

    monkeypatch.setattr(otlp, "_SLOT_WAIT_SECONDS", 0.05)
    otlp._slots = asyncio.Semaphore(0)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_a_nul_character_in_event_text_is_dropped_not_fatal(otlp_client, telemetry_token):
    from src.repositories import client_sessions_repo
    from tests.session_telemetry_fixtures import claude_prompt_batch

    body = claude_prompt_batch("nul-1", "before\x00after", attrs={"user.id": "inst\x00all"})
    assert _post(otlp_client, "logs", body, telemetry_token).status_code == 200
    repo = client_sessions_repo()
    [event] = repo.events(repo.find("claude_code", "nul-1")["id"])
    assert event["content"] == "beforeafter"


def test_a_database_outage_during_authentication_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import OperationalError

    from app.api import otlp

    def down(*args, **kwargs):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(otlp, "resolve_token_to_user", down)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_a_session_removed_mid_ingest_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import NoResultFound

    from app.api import otlp

    def vanished(*args, **kwargs):
        raise NoResultFound("No row was found when one was required")

    monkeypatch.setattr(otlp, "ingest", vanished)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_skipped_sessions_are_logged_with_the_token_id(monkeypatch, caplog, otlp_client, telemetry_token):
    import logging

    from app.api import otlp
    from src.session_telemetry.ingest import IngestResult

    monkeypatch.setattr(otlp, "ingest", lambda *a, **k: IngestResult(0, 3, (), 2))
    with caplog.at_level(logging.WARNING, logger="app.api.otlp"):
        assert _post(otlp_client, "logs", b"\x0a\x00", telemetry_token).status_code == 200
    [record] = [r for r in caplog.records if r.name == "app.api.otlp"]
    assert record.args[1] == 2 and record.args[0] and telemetry_token not in record.getMessage()


def _jwt(user_id, email, typ, **claims):
    import uuid

    from app.auth.jwt import create_access_token

    return create_access_token(
        user_id=user_id, email=email, token_id=str(uuid.uuid4()), typ=typ, extra_claims=claims or None
    )


def test_an_interactive_session_token_is_accepted(otlp_client):
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, _jwt("analyst1", "analyst@test.com", "session")).status_code == 200


def test_a_service_account_pat_is_accepted(otlp_client):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-fleet", email="fleet@service.local", name="Fleet")
    token = mint_pat("svc-fleet", "fleet@service.local", CreateTokenRequest(name="fleet", expires_in_days=30)).token
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, token).status_code == 200


@pytest.mark.parametrize(
    ("typ", "claims"),
    [
        ("session", {"scope": "chat"}),
        ("session", {"scope": "mcp-oauth"}),
        ("session", {"chat_session_id": "s-1"}),
        ("agent_session", {"chat_session_id": "s-1"}),
        ("agent_pat", {"agent_id": "a-1"}),
    ],
)
def test_a_restricted_session_credential_is_refused(otlp_client, typ, claims):
    from tests.helpers.auth import mint_mcp_oauth_token

    if claims.get("scope") == "mcp-oauth":
        token = mint_mcp_oauth_token("analyst1", "analyst@test.com")
    else:
        token = _jwt("analyst1", "analyst@test.com", typ, **claims)
    assert _post(otlp_client, "logs", b"\x0a\x00", token).status_code == 401


@pytest.mark.parametrize("scope", ["chat", "data-app:x", "data-app-git:x", "data-app-preview:x", "data-app-viewer:x"])
def test_a_restricted_pat_is_refused(otlp_client, scope):
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    tid = str(uuid.uuid4())
    token = create_access_token(
        user_id="analyst1", email="analyst@test.com", token_id=tid, typ="pat", extra_claims={"scope": scope}
    )
    access_token_repo().create(
        id=tid, user_id="analyst1", name="r", token_hash=hashlib.sha256(token.encode()).hexdigest(), prefix=tid[:8]
    )
    assert _post(otlp_client, "logs", b"\x0a\x00", token).status_code == 401


def test_a_truncated_gzip_body_is_undecodable(otlp_client, telemetry_token):
    signal, body = _logs_body()
    truncated = gzip.compress(body)[:-6]
    r = _post(otlp_client, signal, truncated, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_batch_undecodable"


def test_concatenated_gzip_members_are_one_batch(otlp_client, telemetry_token):
    signal, body = _logs_body()
    half = len(body) // 2
    members = gzip.compress(body[:half]) + gzip.compress(body[half:])
    r = _post(otlp_client, signal, members, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 200


def test_the_size_cap_counts_every_gzip_member(otlp_client, telemetry_token):
    part = gzip.compress(b"\x00" * (5 * 1024 * 1024))
    r = _post(otlp_client, "logs", part + part, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 413


def test_trailing_data_after_the_gzip_member_is_undecodable(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, gzip.compress(body) + b"trailing", telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_batch_undecodable"


def _projection_jobs():
    from src.repositories import client_sessions_repo

    with client_sessions_repo().engine.connect() as conn:
        return conn.execute(sa.text("select count(*) from jobs where kind = 'client-session-projection'")).scalar()


def test_a_batch_that_changes_a_session_queues_one_projection(otlp_client, telemetry_token):
    for signal, body in batches("codex_basic"):
        assert _post(otlp_client, signal, body, telemetry_token).status_code == 200
    assert _projection_jobs() == 1


def test_a_failing_queue_never_fails_the_request(monkeypatch, otlp_client, telemetry_token):
    from app.worker import kinds_client_session_projection as projection

    def boom():
        raise RuntimeError("queue down")

    monkeypatch.setattr(projection, "jobs_repo", boom)
    for signal, body in batches("codex_basic"):
        assert _post(otlp_client, signal, body, telemetry_token).status_code == 200
    assert _projection_jobs() == 0


def test_a_client_that_leaves_mid_body_is_a_400_not_a_traceback(monkeypatch, caplog, otlp_client, telemetry_token):
    from starlette.requests import ClientDisconnect, Request

    async def _gone(self):
        raise ClientDisconnect()
        yield b""

    monkeypatch.setattr(Request, "stream", _gone)
    signal, body = _logs_body()
    with caplog.at_level("WARNING"):
        r = _post(otlp_client, signal, body, telemetry_token)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_client_disconnected"
    assert [rec.levelname for rec in caplog.records if "otlp ingest" in rec.getMessage()] == ["WARNING"]
