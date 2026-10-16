"""Tests for cloud-chat readiness — secret presence + live key probes + the
admin endpoints that surface/set them.

The readiness module never returns secret *values* — only presence — and the
live probes classify auth failures distinctly from connectivity errors.
"""

from __future__ import annotations

from types import SimpleNamespace

import duckdb
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.access import require_admin
from app.auth.dependencies import _get_db, get_current_user
from app.chat import readiness
from tests._system_db import migrated_system_db

TEST_ADMIN = {"id": "admin1", "email": "admin@test.com", "is_admin": True}


def _cfg(**kw):
    base = dict(enabled=True, provider="kai-agent", kai_agent_url="http://kai-agent:3000")
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# secret_status — presence only, required vs set
# ---------------------------------------------------------------------------


def test_secret_status_ready_when_all_present(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-xxx")
    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "kai-secret-xxx")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    s = readiness.secret_status(_cfg())
    assert s["ready"] is True
    assert s["missing"] == []
    assert s["secrets"]["kai_host_jwt_secret"]["set"] is True
    # No secret value is echoed back anywhere in the payload.
    assert "sk-ant-xxx" not in str(s)
    assert "kai-secret-xxx" not in str(s)


def test_secret_status_weak_jwt_is_not_set(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "short")  # < 32 bytes
    s = readiness.secret_status(_cfg())
    assert s["secrets"]["jwt_secret_key"]["set"] is False
    assert "jwt_secret_key" in s["missing"]


# ---------------------------------------------------------------------------
# Live probes — docker sandbox runner
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Live probes — Anthropic
# ---------------------------------------------------------------------------


def test_a_failed_probe_is_recorded_as_an_error_and_still_answers(monkeypatch):
    """The probe's own contract is "classify, never raise" — the wrap must
    not change that, and must not lose the failed call either."""
    import asyncio

    import anthropic

    records: list = []
    monkeypatch.setattr("src.observability.llm_tracing.record_call", records.append)

    class _AuthErr(Exception):
        status_code = 401

    class _Msgs:
        def create(self, **kw):
            raise _AuthErr("invalid x-api-key")

    class _FakeClient:
        def __init__(self, **kw):
            self.messages = _Msgs()

    monkeypatch.setattr(anthropic, "Anthropic", _FakeClient)
    r = asyncio.run(readiness.test_anthropic_key(api_key="sk-bad"))

    assert r["ok"] is False
    assert len(records) == 1
    assert records[0].status == "error"
    assert records[0].purpose == "probe"


# ---------------------------------------------------------------------------
# Vertex mode (chat.llm.provider: vertex)
# ---------------------------------------------------------------------------


def test_secret_status_non_vertex_never_probes_google(monkeypatch):
    """Non-vertex deployments must not pay ADC-resolution latency on an admin
    poll — the probe must not even be called."""
    from app.auth import vertex_gcp

    def _boom():
        raise AssertionError("credentials_resolvable must not run for non-vertex configs")

    monkeypatch.setattr(vertex_gcp, "credentials_resolvable", _boom)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    s = readiness.secret_status(_cfg())
    assert s["secrets"]["google_credentials"] == {"set": False, "required": False}


# ---------------------------------------------------------------------------
# classify_llm_failure — shared auth/credit/provider classifier (#884)
# ---------------------------------------------------------------------------


def test_classify_llm_failure_credit_wins_over_status():
    # A 400 whose body is the credit-balance error classifies as credit, not
    # a generic provider error — even though 400 is not an auth status.
    d = readiness.classify_llm_failure(400, "Your credit balance is too low to access the API.")
    assert d["reason"] == readiness.LLM_REASON_CREDIT
    assert "credit balance too low" in d["detail"]


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------


def _make_app(*, chat_enabled: bool = True) -> tuple[TestClient, duckdb.DuckDBPyConnection]:
    from app.api.admin_chat import router as admin_chat_router

    app = FastAPI()
    app.include_router(admin_chat_router)
    app.state.chat_config = SimpleNamespace(
        enabled=chat_enabled,
        provider="kai-agent",
        kai_agent_url="http://kai-agent:3000",
    )
    conn = migrated_system_db()
    app.dependency_overrides[require_admin] = lambda: TEST_ADMIN
    app.dependency_overrides[_get_db] = lambda: conn
    return TestClient(app), conn


def test_readiness_endpoint_returns_presence(monkeypatch):
    monkeypatch.delenv("KAI_HOST_JWT_SECRET", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    client, _ = _make_app()
    r = client.get("/admin/chat/readiness")
    assert r.status_code == 200
    body = r.json()
    assert body["secrets"]["kai_host_jwt_secret"]["set"] is False
    assert body["secrets"]["anthropic_api_key"]["set"] is True
    assert "kai_host_jwt_secret" in body["missing"]


def test_readiness_endpoint_surfaces_llm_runtime(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk")
    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "s")
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    client, _ = _make_app()
    # Healthy → null.
    assert client.get("/admin/chat/readiness").json()["llm_runtime"] is None
    # Broker records a runtime failure on app.state → endpoint surfaces it.
    readiness.record_llm_runtime_failure(client.app.state, 401, "invalid x-api-key")
    body = client.get("/admin/chat/readiness").json()
    assert body["llm_runtime"]["reason"] == readiness.LLM_REASON_AUTH
    assert "authentication failed" in body["llm_runtime"]["detail"]


def test_set_secrets_persists_only_provided(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.secrets.persist_overlay_token",
        lambda name, value: calls.append((name, value)),
    )
    client, _ = _make_app()
    r = client.post("/admin/chat/secrets", json={"anthropic_api_key": "sk-new"})
    assert r.status_code == 200
    body = r.json()
    assert body["changed"] == ["anthropic_api_key"]
    assert body["restart_required"] is True
    assert calls == [("ANTHROPIC_API_KEY", "sk-new")]


def test_set_secrets_rejects_the_removed_e2b_field():
    """The e2b provider is gone; its secret slot must not silently accept a
    write (the field left ChatSecretsBody, so an e2b-only payload is now the
    empty-payload 422)."""
    client, _ = _make_app()
    r = client.post("/admin/chat/secrets", json={"e2b_api_key": "e2b_new"})
    assert r.status_code == 422


def test_set_secrets_rejects_empty_payload():
    client, _ = _make_app()
    r = client.post("/admin/chat/secrets", json={})
    assert r.status_code == 422


def test_set_secrets_audits_without_value(monkeypatch, e2e_env):
    # The endpoint writes its audit row through the backend-aware
    # ``audit_repo()`` factory, which resolves to ``get_system_db()`` on
    # DuckDB — not the isolated ``conn`` this fixture wires up for the
    # request's own ``_get_db`` override. Read the row back from the same
    # system DB (``e2e_env`` gives it a fresh, test-scoped DATA_DIR).
    from src.db import get_system_db

    monkeypatch.setattr("app.secrets.persist_overlay_token", lambda name, value: None)
    client, _conn = _make_app()
    r = client.post("/admin/chat/secrets", json={"anthropic_api_key": "sk-secret-value"})
    assert r.status_code == 200
    sys_conn = get_system_db()
    row = sys_conn.execute("SELECT action, params FROM audit_log WHERE action = 'chat.secrets.update'").fetchone()
    sys_conn.close()
    assert row is not None
    # The secret value must never land in the audit row.
    assert "sk-secret-value" not in (row[1] or "")
    assert "anthropic_api_key" in (row[1] or "")


def test_secrets_endpoints_require_admin(monkeypatch):
    """Without the require_admin override, a non-admin is refused."""
    from app.api.admin_chat import router as admin_chat_router

    app = FastAPI()
    app.include_router(admin_chat_router)
    app.state.chat_config = SimpleNamespace(enabled=True, provider="kai-agent", kai_agent_url="http://kai-agent:3000")
    conn = migrated_system_db()
    # get_current_user returns a non-admin; require_admin runs for real and 403s.
    app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "email": "u@test.com"}
    app.dependency_overrides[_get_db] = lambda: conn
    client = TestClient(app)
    assert client.get("/admin/chat/readiness").status_code == 403
    assert client.post("/admin/chat/secrets", json={"anthropic_api_key": "x"}).status_code == 403
    assert client.post("/admin/chat/secrets/test").status_code == 403


# --- kai-agent: the two token-derived caps are metered here too ---


def _kai_cfg(**over):
    from types import SimpleNamespace

    base = dict(
        enabled=True,
        provider="kai-agent",
        kai_agent_url="http://kai-agent:3000",
        docker_image=None,
        daily_anthropic_spend_usd=20.0,
        max_session_tokens=200_000,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_readiness_no_longer_calls_the_engine_caps_unmetered(monkeypatch):
    """`daily_anthropic_spend_usd` and `max_session_tokens` are summed from
    `chat_messages` tokens, which the kai-agent stream never carried — so
    readiness used to list both as inert on that provider. Since 0.95.0 the
    broker's turn-usage counters hydrate every engine turn at persist and the
    caps DO trip (TCRD-291 was one tripping). Telling the operator the cap is
    "not enforced" while it refuses their users' messages sends them to the
    wrong component; the key stays for API compatibility and is empty.
    """
    from app.chat.readiness import secret_status

    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "s")
    out = secret_status(_kai_cfg())
    assert out["unmetered_caps"] == []
    # The old "0 means already off" carve-out is moot for the same reason.
    assert secret_status(_kai_cfg(daily_anthropic_spend_usd=0, max_session_tokens=0))["unmetered_caps"] == []


def test_openai_readiness_uses_vault_presence_without_an_anthropic_key(monkeypatch):
    from src import repositories

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("APPS_RUNNER_TOKEN", "runner-test")
    monkeypatch.setenv("JWT_SECRET_KEY", "j" * 40)
    monkeypatch.setattr(
        repositories, "system_secrets_repo", lambda: SimpleNamespace(has=lambda name: name == "chat/openai_api_key")
    )
    status = readiness.secret_status(_cfg(provider="docker", docker_image="sandbox:test", harness="openai-agents"))
    assert status["ready"] is True
    assert status["secrets"]["openai_api_key"] == {"set": True, "required": True}
    assert status["secrets"]["anthropic_api_key"]["required"] is False
