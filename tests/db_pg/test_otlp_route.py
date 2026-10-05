import asyncio
import gzip

import pytest
from fastapi.testclient import TestClient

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
    import app.api.otlp as otlp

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
    import app.api.otlp as otlp
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    def boom(*args, **kwargs):
        raise PoolTimeoutError("pool exhausted")

    monkeypatch.setattr(otlp, "ingest", boom)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"


def test_gzip_is_accepted(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, gzip.compress(body), telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 200


def test_status_codes(otlp_client, telemetry_token):
    assert (
        otlp_client.post("/api/otlp/v1/logs", content=b"", headers={"Content-Type": "application/x-protobuf"}).status_code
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
    import app.api.otlp as otlp

    monkeypatch.setattr(otlp, "_SLOT_WAIT_SECONDS", 0.05)
    otlp._slots = asyncio.Semaphore(0)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
