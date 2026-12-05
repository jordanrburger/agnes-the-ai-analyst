"""``POST /api/telemetry/web-journeys`` — client-side web-chat journey timing
ingest (#2951 phase 1).

``web_journey_samples`` is a PG-only table (A3 ratchet): the repo dependency
(``app.api.web_telemetry._web_journeys_pg_gate``) resolves before the body is
even validated, so a DuckDB-backed instance answers the typed
``501 requires_postgres_backend`` before pydantic ever sees the payload. This
file therefore proves the gate, the fail-clean 501 shape, body validation
(422 on an unknown journey / extra key / out-of-range value / too many
samples), the switch-off no-op, and the restricted-principal rejection —
exactly ``tests/test_chat_feedback_api.py``'s split for another PG-only,
``require_chat_access``-gated route. There is no Postgres-side sibling test
file: the repository's own record()/summary() behaviour is already proven
against real Postgres in ``tests/db_pg/test_web_journeys_pg.py``, and this
route is a thin, storage-agnostic wrapper over it.

Built exactly like ``tests/test_chat_feedback_api.py``: ``tests.test_chat_
api._make_app`` (imported, not duplicated) plus the telemetry router, so this
suite runs without a running DuckDB system.db.
"""

from __future__ import annotations

import pytest
from fastapi import Depends
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from src.repositories import RequiresPostgresBackend
from tests.test_chat_api import TEST_USER, _make_app

ENDPOINT = "/api/telemetry/web-journeys"


def _sample(**overrides) -> dict:
    body = {
        "journey": "chat_load",
        "duration_ms": 123.4,
        "long_tasks": 1,
        "long_task_ms": 60.0,
        "layout_shift": 0.01,
    }
    body.update(overrides)
    return body


def _client(**kwargs) -> TestClient:
    """``_make_app`` plus the telemetry router, plus the ``RequiresPostgres
    Backend`` -> 501 translation ``app/main.py`` normally registers globally
    (the minimal test app never goes through ``create_app()``, same as
    ``tests/test_chat_feedback_api.py::_feedback_client``)."""
    from app.api.web_telemetry import router as web_telemetry_router

    app = _make_app(**kwargs)
    app.include_router(web_telemetry_router)

    @app.exception_handler(RequiresPostgresBackend)
    async def _pg_required(request, exc):
        return JSONResponse(
            status_code=501,
            content={"detail": str(exc), "error": "requires_postgres_backend", "feature": exc.feature},
        )

    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return _client(chat_enabled=True)


# ---------------------------------------------------------------------------
# Fail-clean on the frozen DuckDB backend — resolved before body validation
# ---------------------------------------------------------------------------


def test_ingest_is_501_on_duckdb(client: TestClient):
    r = client.post(ENDPOINT, json={"samples": [_sample()]})
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_501_precedes_body_validation(client: TestClient):
    """A body pydantic would reject (unknown journey) still answers 501, not
    422, on a DuckDB-backed instance — the caller learns the REAL reason it
    cannot post telemetry rather than a red herring."""
    r = client.post(ENDPOINT, json={"samples": [_sample(journey="not-a-real-journey")]})
    assert r.status_code == 501, r.text


# ---------------------------------------------------------------------------
# Past the 501 gate: body validation, switch, restricted principal, storage
# ---------------------------------------------------------------------------


class _RecordingRepo:
    """A fake ``web_journeys_repo()`` — records every ``record()`` call."""

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    def record(self, samples: list[dict]) -> int:
        self.calls.append(samples)
        return len(samples)


@pytest.fixture
def fake_repo(client: TestClient, monkeypatch) -> _RecordingRepo:
    """Past the 501 gate (``use_pg`` faked True) with a fake repo standing in
    for the real Postgres one — the repo is called directly inside the
    handler (``web_journeys_repo().record(...)``), not injected as a FastAPI
    dependency, so it is faked at the module level it is imported into."""
    fake = _RecordingRepo()
    monkeypatch.setattr("app.api.web_telemetry.use_pg", lambda: True)
    monkeypatch.setattr("app.api.web_telemetry.web_journeys_repo", lambda: fake)
    return fake


def test_success_stores_the_batch_and_returns_204(client: TestClient, fake_repo: _RecordingRepo):
    r = client.post(ENDPOINT, json={"samples": [_sample(), _sample(journey="chat_new")]})
    assert r.status_code == 204, r.text
    assert r.content == b""
    assert len(fake_repo.calls) == 1
    assert len(fake_repo.calls[0]) == 2
    assert fake_repo.calls[0][0]["journey"] == "chat_load"


@pytest.mark.parametrize(
    "bad_sample",
    [
        _sample(journey="not_a_real_journey"),
        _sample(duration_ms=-1),
        _sample(duration_ms=600_001),
        _sample(long_tasks=-1),
        _sample(long_tasks=10_001),
        _sample(long_task_ms=600_001),
        _sample(layout_shift=-0.1),
        _sample(layout_shift=100.1),
    ],
)
def test_out_of_range_or_unknown_journey_is_422(client: TestClient, fake_repo: _RecordingRepo, bad_sample: dict):
    r = client.post(ENDPOINT, json={"samples": [bad_sample]})
    assert r.status_code == 422, r.text
    assert fake_repo.calls == []


def test_unknown_extra_key_is_422(client: TestClient, fake_repo: _RecordingRepo):
    """``extra="forbid"`` on the pydantic model — a client cannot smuggle an
    extra field (e.g. free-text content) through this endpoint."""
    r = client.post(ENDPOINT, json={"samples": [_sample(message="hello")]})
    assert r.status_code == 422, r.text
    assert fake_repo.calls == []


def test_more_than_twenty_samples_is_422(client: TestClient, fake_repo: _RecordingRepo):
    r = client.post(ENDPOINT, json={"samples": [_sample() for _ in range(21)]})
    assert r.status_code == 422, r.text
    assert fake_repo.calls == []


def test_zero_samples_is_422(client: TestClient, fake_repo: _RecordingRepo):
    r = client.post(ENDPOINT, json={"samples": []})
    assert r.status_code == 422, r.text
    assert fake_repo.calls == []


def test_switch_off_returns_204_and_stores_nothing(client: TestClient, fake_repo: _RecordingRepo, monkeypatch):
    """A tab that loaded before an admin flipped the switch off may still
    have an in-flight request; it must not error, just no-op."""
    monkeypatch.setattr("app.api.web_telemetry.switch_value", lambda name: False)
    r = client.post(ENDPOINT, json={"samples": [_sample()]})
    assert r.status_code == 204, r.text
    assert fake_repo.calls == []


def test_rejects_a_restricted_principal(client: TestClient, fake_repo: _RecordingRepo):
    """A co-session/agent-session caller has no single identity to record a
    journey timing under — 403, matching the sibling chat routes' guard,
    before the handler ever touches the repo."""
    from app.api.chat import require_chat_access
    from app.auth.session_principal import AgentPrincipal

    async def _restricted(_user: dict = Depends(get_current_user)):
        return AgentPrincipal(
            session_id="co_1",
            agent_id="agent-restricted",
            owner_user_id=str(TEST_USER["id"]),
            owner_email=str(TEST_USER["email"]),
            intersection={},
        )

    client.app.dependency_overrides[require_chat_access] = _restricted
    r = client.post(ENDPOINT, json={"samples": [_sample()]})
    assert r.status_code == 403, r.text
    assert fake_repo.calls == []


EVENTS = "/api/telemetry/web-events"


def _event(**overrides) -> dict:
    body = {
        "kind": "error",
        "path": "/chat",
        "visit": "abcdefgh12345678",
        "name": "fetch",
        "detail": "GET /api/x",
        "status": 500,
    }
    body.update(overrides)
    return body


def test_errors_are_logged_without_identity_and_stop_the_rest_on_duckdb(caplog):
    import logging

    client = _client()
    with caplog.at_level(logging.WARNING, logger="app.api.web_telemetry"):
        r = client.post(EVENTS, json={"events": [_event(path="/chat?q=secret#x"), _event(kind="pageview", name=None)]})
    assert r.status_code == 204
    assert r.headers["X-Agnes-Web-Events"] == "errors-only"
    recs = [x for x in caplog.records if getattr(x, "event", "") == "client_error"]
    assert len(recs) == 1
    assert recs[0].client_error_kind == "fetch"
    assert recs[0].client_error_status == 500
    assert recs[0].client_error_path == "/chat"
    assert TEST_USER["email"] not in caplog.text
    assert "abcdefgh12345678" not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        {"events": []},
        {"events": [_event(kind="other")]},
        {"events": [_event(extra="x")]},
        {"events": [_event(path="chat")]},
        {"events": [_event(visit="short")]},
        {"events": [_event(visit="bad visit id!")]},
        {"events": [_event()] * 51},
    ],
)
def test_web_events_reject_bad_bodies(body):
    assert _client().post(EVENTS, json=body).status_code == 422


def test_web_events_refuse_a_restricted_principal():
    from app.auth.session_principal import AgentPrincipal

    client = _client()

    async def _restricted():
        return AgentPrincipal(
            session_id="co_1",
            agent_id="agent-restricted",
            owner_user_id=str(TEST_USER["id"]),
            owner_email=str(TEST_USER["email"]),
            intersection={},
        )

    client.app.dependency_overrides[get_current_user] = _restricted
    assert client.post(EVENTS, json={"events": [_event()]}).status_code == 403


def test_a_named_page_is_one_route_whatever_its_slug():
    from app.api.web_telemetry import _route_for

    assert _route_for("/library/finance") == _route_for("/library/marketing")


def test_failed_request_details_carry_the_routed_path_and_client_errors_log_at_info(caplog):
    import logging

    slug = "0123456789abcdef0123"
    events = [
        _event(detail=f"GET https://agnes.example/api/catalog/profile/{slug}", path=f"/catalog/{slug}"),
        _event(detail=f"POST https://agnes.example/api/catalog/profile/{slug} failed: boom", status=None),
        _event(detail="GET /api/x", status=404, id="evt-abcdefgh1234"),
        _event(kind="pageview", name=None),
    ]
    with caplog.at_level(logging.INFO, logger="app.api.web_telemetry"):
        r = _client().post(EVENTS, json={"events": events})
    assert r.status_code == 204
    recs = [x for x in caplog.records if getattr(x, "event", "") == "client_error"]
    assert [x.client_error_message for x in recs] == [
        "GET /api/catalog/profile/:id",
        "POST /api/catalog/profile/:id failed: boom",
        "GET /api/x",
    ]
    assert [x.levelno for x in recs] == [logging.WARNING, logging.WARNING, logging.INFO]
    assert slug not in caplog.text


def test_malformed_request_url_in_a_detail_does_not_drop_the_batch(caplog):
    import logging

    events = [
        _event(detail="GET http://[::1/api/x", status=None),
        _event(kind="pageview", name=None),
    ]
    with caplog.at_level(logging.INFO, logger="app.api.web_telemetry"):
        r = _client().post(EVENTS, json={"events": events})
    assert r.status_code == 204
    recs = [x for x in caplog.records if getattr(x, "event", "") == "client_error"]
    assert len(recs) == 1


def _request(headers: dict, ip: str = "9.9.9.9"):
    from starlette.requests import Request

    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (ip, 1), "method": "POST", "path": "/"})


def test_web_events_limit_is_per_credential_not_per_ip():
    from slowapi.errors import RateLimitExceeded

    from app.auth.rate_limit import _rate_limit_exceeded_handler, limiter

    limiter.enabled = True
    limiter.reset()
    try:
        client = _client()
        client.app.state.limiter = limiter
        client.app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
        alice = {"Authorization": "Bearer token-of-alice"}
        bob = {"Authorization": "Bearer token-of-bob"}
        body = {"events": [_event()]}
        codes = [client.post(EVENTS, json=body, headers=alice).status_code for _ in range(31)]
        assert codes[:30] == [204] * 30
        assert codes[30] == 429
        assert client.post(EVENTS, json=body, headers=bob).status_code == 204
        assert client.post(EVENTS, json=body, headers=alice).status_code == 429
    finally:
        limiter.enabled = False
        limiter.reset()


def test_principal_key_hashes_the_credential_and_falls_back_to_ip():
    from app.auth.rate_limit import principal_or_ip_key

    key = principal_or_ip_key(_request({"Authorization": "Bearer token-of-alice"}))
    assert key.startswith("principal:")
    assert "token-of-alice" not in key
    assert principal_or_ip_key(_request({"Cookie": "access_token=token-of-alice"})) == key
    assert principal_or_ip_key(_request({})) == "9.9.9.9"
