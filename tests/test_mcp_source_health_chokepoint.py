from __future__ import annotations

import asyncio
import threading
import time

import httpx2
import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client
from src import mcp_source_health
from tests import _mcp_status_stub
from tests._mcp_status_stub import refused_url, stub_server

TOKEN = "s3cr3t-token-value-0123456789"


class _FakeStatusRepo:
    def __init__(self, delay: float = 0.0):
        self.observations: list[dict] = []
        self.delay = delay

    def record_observation(
        self, source_id, fingerprint, observed_at, outcome, diag=None, *, started_at=None, timeout_ms=None
    ):
        if self.delay:
            time.sleep(self.delay)
        self.observations.append(
            {
                "source_id": source_id,
                "fingerprint": fingerprint,
                "outcome": outcome,
                "diag": diag,
                "timeout": timeout_ms,
            }
        )


@pytest.fixture
def status(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "0")
    monkeypatch.setattr(mcp_client, "_STREAMABLE_HTTP_TIMEOUT", httpx2.Timeout(5.0, read=0.5))
    repo = _FakeStatusRepo()
    monkeypatch.setattr(mcp_source_health, "_status_repo", lambda: repo)
    return repo


def _observed(repo: _FakeStatusRepo) -> list[dict]:
    mcp_source_health.wait_for_pending(5.0)
    return repo.observations


def _source(url: str, **extra) -> dict:
    return {"id": "src_stub", "name": "stub", "transport": "http", "url": url, "auth_method": "none", **extra}


def _call(source: dict, **kwargs):
    return asyncio.run(mcp_client.call_tool_async(source, "probe", {}, **kwargs))


def _fails(source: dict, **kwargs) -> BaseException:
    with pytest.raises(BaseException) as failure:
        _call(source, **kwargs)
    return failure.value


def test_an_unresolvable_host_is_unreachable_in_the_connect_phase(status):
    exc = _fails(_source("http://agnes-status-check.invalid/mcp"))
    [obs] = _observed(status)
    assert obs["outcome"] == "unreachable"
    assert obs["diag"]["phase"] == "connect"
    assert obs["diag"]["error_class"] in ("ConnectError", "gaierror")
    assert exc.mcp_diagnosis.outcome == "unreachable"


def test_a_refused_port_is_unreachable(status):
    source = _source(refused_url())
    _fails(source)
    [obs] = _observed(status)
    assert obs["outcome"] == "unreachable"
    assert obs["fingerprint"] == mcp_source_health.fingerprint(source)


def test_a_server_that_accepts_and_never_answers_is_a_timeout_not_unreachable(status):
    with stub_server() as base:
        _fails(_source(f"{base}/hang"))
    [obs] = _observed(status)
    assert obs["outcome"] == "timeout"
    assert obs["diag"]["error_class"] == "ReadTimeout"


def test_a_500_at_initialize_is_an_endpoint_error_with_its_status(status):
    with stub_server() as base:
        _fails(_source(f"{base}/status500"))
    [obs] = _observed(status)
    assert obs["outcome"] == "endpoint_error"
    assert obs["diag"]["http_status"] == 500


def test_a_401_on_the_shared_credential_is_auth_rejected(status, monkeypatch):
    monkeypatch.setenv("STUB_MCP_TOKEN", TOKEN)
    with stub_server() as base:
        exc = _fails(_source(f"{base}/status401", auth_method="bearer", auth_secret_env="STUB_MCP_TOKEN"))
    [obs] = _observed(status)
    assert obs["outcome"] == "auth_rejected"
    assert obs["diag"]["http_status"] == 401
    assert TOKEN not in str(obs) and TOKEN not in str(exc.mcp_diagnosis)


def test_a_401_on_a_personal_credential_is_not_recorded(status, monkeypatch):
    from cryptography.fernet import Fernet

    from src.repositories import per_user_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    with stub_server() as base:
        source = _source(f"{base}/status401", auth_method="bearer", scope="per_user")
        per_user_secrets_repo().upsert(source["id"], "analyst1", TOKEN)
        exc = _fails(source, caller_user_id="analyst1")
    assert _observed(status) == []
    assert exc.mcp_diagnosis.personal_credential is True


def test_a_401_on_an_agent_credential_is_not_recorded(status, monkeypatch):
    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent_id, source_id: TOKEN)
    with stub_server() as base:
        _fails(_source(f"{base}/status401", auth_method="bearer"), caller_agent_id="agent-1")
    assert _observed(status) == []


@pytest.mark.parametrize("auth_method", ["oauth", "bearer"])
def test_a_401_on_an_agent_credential_names_it_instead_of_the_owners_sign_in(status, monkeypatch, auth_method):
    from dataclasses import replace
    from datetime import datetime, timezone

    from app.api.mcp_policy import (
        agent_credential_refused,
        connection_error_text,
        tool_error_text,
        upstream_failure_text,
    )
    from app.services.passthrough_call import UNAVAILABLE, _failure
    from app.services.slack_mcp import SLACK_ENDPOINT

    class Tokens:
        def get(self, source_id, user_id):
            return {"access_token": "owner-oauth", "refresh_token": "r", "updated_at": datetime.now(timezone.utc)}

    monkeypatch.setattr("src.repositories.mcp_user_oauth_tokens_repo", lambda: Tokens())
    monkeypatch.setattr("src.repositories.per_user_secrets_repo", lambda: type("S", (), {"get": lambda *a: "own"})())
    monkeypatch.setattr("src.agent_credentials.agent_mcp_credential", lambda agent_id, source_id: TOKEN)
    with stub_server() as base:
        source = _source(f"{base}/status401", auth_method=auth_method, scope="per_user")
        exc = _fails(source, caller_user_id="owner1", caller_agent_id="agent-1")
    assert exc.mcp_diagnosis.agent_credential is True
    assert _failure(exc)[0] == UNAVAILABLE
    slack = {"id": "src_stub", "name": "Slack", "url": SLACK_ENDPOINT, "auth_method": auth_method, "scope": "per_user"}
    slack_refusal = Exception()
    slack_refusal.mcp_diagnosis = replace(exc.mcp_diagnosis, message="invalid_auth")
    texts = [
        connection_error_text(source, exc.mcp_diagnosis, (False, None), is_admin=False),
        upstream_failure_text(slack_refusal, slack, is_admin=False),
        tool_error_text(
            slack,
            "probe",
            "invalid_auth",
            is_admin=False,
            agent_credential=asyncio.run(agent_credential_refused(slack, "agent-1", True)),
        ),
    ]
    for text in texts:
        assert "agnes agent credential remove <agent> --mcp-source src_stub" in text
        assert ("agnes agent credential set" in text) is (auth_method != "oauth")
        assert "/settings/connections" not in text
    shared = connection_error_text(source, exc.mcp_diagnosis, (False, None), is_admin=False, owner_view=False)
    assert "agnes agent credential" not in shared and "/settings/connections" not in shared


def test_a_json_rpc_error_is_an_endpoint_error_whose_message_is_not_stored(status, monkeypatch):
    monkeypatch.setenv("STUB_MCP_TOKEN", TOKEN)
    with stub_server() as base:
        exc = _fails(_source(f"{base}/rpcerror", auth_method="bearer", auth_secret_env="STUB_MCP_TOKEN"))
    [obs] = _observed(status)
    assert obs["outcome"] == "endpoint_error"
    assert obs["diag"]["error_class"] == "MCPError"
    assert obs["diag"]["message"] is None
    assert exc.mcp_diagnosis.mcp_code == -32602
    assert TOKEN not in (exc.mcp_diagnosis.message or "")
    assert "rejected" in exc.mcp_diagnosis.message


def test_a_tool_result_marked_as_error_is_reachable(status):
    with stub_server() as base:
        result = _call(_source(f"{base}/iserror"))
    assert result.is_error
    [obs] = _observed(status)
    assert obs["outcome"] == "reachable"
    assert obs["diag"] is None


def test_a_tool_error_text_is_scrubbed_of_the_resolved_credential(status, monkeypatch):
    monkeypatch.setenv("STUB_MCP_TOKEN", TOKEN)
    with stub_server() as base:
        result = _call(_source(f"{base}/iserror", auth_method="bearer", auth_secret_env="STUB_MCP_TOKEN"))
    assert result.is_error
    assert TOKEN in result.text
    assert TOKEN not in result.error_text
    assert result.error_text.startswith("tool says no to")


def test_a_stdio_spawn_failure_never_carries_an_env_value(status):
    secret_value = "env-secret-value-42"
    source = {
        "id": "src_stdio",
        "name": "stdio",
        "transport": "stdio",
        "command": f"/nonexistent/agnes-mcp-{secret_value}",
        "env": {"CRM_TOKEN": secret_value},
    }
    exc = _fails(source)
    assert exc.mcp_diagnosis.outcome == "unreachable"
    assert secret_value not in (exc.mcp_diagnosis.message or "")
    [obs] = _observed(status)
    assert secret_value not in str(obs)


def test_an_oauth_credential_failure_before_dialing_is_transient_and_not_recorded(status, monkeypatch):
    async def _broken(source, caller_user_id):
        raise RuntimeError("oauth refresh lease unavailable")

    monkeypatch.setattr(mcp_client, "_resolve_oauth_access_token", _broken)
    with stub_server() as base:
        exc = _fails(_source(f"{base}/ok", auth_method="oauth", scope="per_user"), caller_user_id="analyst1")
    assert exc.mcp_diagnosis.credential_unavailable is True
    assert exc.mcp_diagnosis.personal_credential is False
    assert exc.mcp_diagnosis.outcome is None
    assert _observed(status) == []


def test_a_local_parse_failure_after_a_valid_reply_is_reachable(status):
    with stub_server() as base:
        exc = _fails(_source(f"{base}/badshape"))
    [obs] = _observed(status)
    assert obs["outcome"] == "reachable"
    assert exc.mcp_diagnosis.phase == "response"


def test_list_tools_success_is_reachable(status):
    with stub_server() as base:
        tools = asyncio.run(mcp_client.list_tools_async(_source(f"{base}/ok")))
    assert [t.name for t in tools] == ["probe"]
    assert [o["outcome"] for o in _observed(status)] == ["reachable"]


@pytest.mark.parametrize("url", ["http://169.254.169.254/mcp", ""])
def test_a_refused_or_missing_url_is_not_recorded(status, url):
    _fails(_source(url))
    assert _observed(status) == []


def test_a_call_cancelled_mid_flight_is_not_recorded(status, monkeypatch):
    arrived = threading.Event()
    serve = _mcp_status_stub._Handler.do_POST

    def _observed_post(handler):
        if handler.path.strip("/").startswith("hang"):
            arrived.set()
        serve(handler)

    monkeypatch.setattr(_mcp_status_stub._Handler, "do_POST", _observed_post)

    async def _cancel(url):
        task = asyncio.create_task(mcp_client.call_tool_async(_source(url), "probe", {}))
        assert await asyncio.to_thread(arrived.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with stub_server() as base:
        asyncio.run(_cancel(f"{base}/hang"))
    assert _observed(status) == []


def test_a_caller_abort_from_before_call_is_not_recorded(status):
    async def _refuse():
        raise PermissionError("access revoked")

    with stub_server() as base, pytest.raises(PermissionError):
        _call(_source(f"{base}/ok"), before_call=_refuse)
    assert _observed(status) == []


def test_a_caller_wait_for_timeout_is_not_recorded(status):
    async def _bounded(url):
        await asyncio.wait_for(mcp_client.call_tool_async(_source(url), "probe", {}), 0.2)

    with stub_server() as base, pytest.raises(TimeoutError):
        asyncio.run(_bounded(f"{base}/hang"))
    assert _observed(status) == []


def test_a_pinned_purchased_call_is_recorded_against_its_id_with_the_current_config():
    from src.wallet.access_network import UpstreamFailure

    probe = mcp_client._Probe(phase="handshake")
    exc = UpstreamFailure("ConnectError")
    repo = _FakeStatusRepo()
    original = mcp_source_health._status_repo
    mcp_source_health._status_repo = lambda: repo
    try:
        asyncio.run(
            mcp_client._observe_failure(
                {"id": "src_purchased"}, probe, exc, caller_user_id=None, caller_agent_id=None, pinned=object()
            )
        )
        mcp_source_health.wait_for_pending(5.0)
    finally:
        mcp_source_health._status_repo = original
    [obs] = repo.observations
    assert (obs["source_id"], obs["fingerprint"], obs["outcome"]) == ("src_purchased", None, "unreachable")


def test_a_source_without_an_id_records_nothing(status):
    with stub_server() as base:
        source = _source(f"{base}/ok")
        source.pop("id")
        _call(source)
    assert _observed(status) == []


def test_on_the_duckdb_backend_the_call_succeeds_and_nothing_is_raised(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    with stub_server() as base:
        result = _call(_source(f"{base}/ok"))
    assert result.text == "tool says no"
    assert mcp_source_health._status_repo() is None


def test_a_slow_store_does_not_slow_the_call(status, caplog):
    status.delay = 2.0
    with stub_server() as base:
        _call(_source(f"{base}/ok"))
        started = time.monotonic()
        _call(_source(f"{base}/ok"))
        elapsed = time.monotonic() - started
    assert elapsed < 1.5
    assert all(obs["timeout"] == mcp_source_health.RECORD_TIMEOUT_MS for obs in _observed(status))


def test_a_failing_store_is_swallowed_with_a_warning(monkeypatch, tmp_path, caplog):
    class _Broken:
        def record_observation(self, *args, **kwargs):
            raise RuntimeError("insert or update violates foreign key constraint")

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(mcp_source_health, "_status_repo", lambda: _Broken())
    with stub_server() as base:
        result = _call(_source(f"{base}/ok"))
    mcp_source_health.wait_for_pending(5.0)
    assert result.text == "tool says no"
    assert any("could not record the last check" in r.getMessage() for r in caplog.records)


def test_a_401_after_the_session_refreshed_the_personal_token_leaves_the_sign_in_alone(status, monkeypatch):
    from datetime import datetime, timezone

    rows: dict[str, dict] = {"row": {"refresh_token": "r0", "updated_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}}
    marked: list[str] = []

    class Tokens:
        def get(self, source_id, user_id):
            return dict(rows["row"])

        def mark_expired(self, source_id, user_id, *, written_before=None):
            marked.append("expired")
            return True

        def mark_rejected(self, source_id, user_id, *, written_before=None):
            if rows["row"]["updated_at"] <= written_before:
                marked.append("rejected")
            return True

    async def refreshing_headers(source, *, caller_user_id=None, caller_agent_id=None):
        rows["row"] = {"refresh_token": "r1", "updated_at": datetime.now(timezone.utc)}
        return {"Authorization": f"Bearer {TOKEN}"}

    monkeypatch.setattr("src.repositories.mcp_user_oauth_tokens_repo", lambda: Tokens())
    monkeypatch.setattr(mcp_client, "credential_origin", lambda *a, **k: "user")
    monkeypatch.setattr(mcp_client, "_resolve_http_headers_async", refreshing_headers)
    with stub_server() as base:
        exc = _fails(_source(f"{base}/status401", auth_method="oauth", scope="per_user"), caller_user_id="analyst1")
    assert marked == []
    from app.api.mcp_policy import connection_error_text

    from app.services.passthrough_call import UNAVAILABLE, _failure
    from src.artifacts.fetch_live import AUTHORIZATION_KINDS

    assert exc.mcp_diagnosis.fresh_credential_refused is True
    assert _failure(exc)[0] == UNAVAILABLE
    assert UNAVAILABLE in AUTHORIZATION_KINDS
    text = connection_error_text({"id": "s1", "name": "gmail"}, exc.mcp_diagnosis, (False, None), is_admin=False)
    assert "/settings/connections" not in text
