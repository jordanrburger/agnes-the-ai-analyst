from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository

ANALYST = {"id": "analyst1", "email": "analyst1@example.com"}
ADMIN = {"id": "admin1", "email": "admin1@example.com"}


def _seed(
    *,
    source_id: str = "src_reader",
    name: str = "reader-up",
    scope: str = "per_user",
    mutating: bool = False,
    pii_fields: list[str] | None = None,
    rate_limit_pm: int | None = None,
    grant: bool = True,
    url: str = "https://upstream.example/mcp",
) -> dict:
    conn = get_system_db()
    if scope == "per_user":
        MCPSourceRepository(conn).upsert(
            id=source_id,
            name=name,
            transport="http",
            url=url,
            auth_method="bearer",
            auth_secret_env="READER_UP_SHARED_TOKEN",
            scope="per_user",
        )
    else:
        MCPSourceRepository(conn).upsert(id=source_id, name=name, transport="stdio", command="/bin/true", args=[])
    tools = ToolRegistryRepository(conn)
    tool_id = f"{name}.search"
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="search",
        exposed_name="search",
        mode=PASSTHROUGH,
        mutating=mutating,
        pii_fields=pii_fields,
        rate_limit_pm=rate_limit_pm,
    )
    group = UserGroupsRepository(conn).create(name=f"{name}-grp", description=None)
    if grant:
        tools.add_grant(tool_id, group["id"], allow_mutating=True if mutating else None)
    UserGroupMembersRepository(conn).add_member("analyst1", group["id"], source="system_seed")
    conn.close()
    return {"tool_id": tool_id, "source_id": source_id, "group_id": group["id"]}


def _connect(monkeypatch, source_id: str, user_id: str = "analyst1") -> None:
    from cryptography.fernet import Fernet

    from src.repositories import per_user_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    per_user_secrets_repo().upsert(source_id, user_id, f"token-of-{user_id}")


def _result(text: str = '{"items": []}', data=None, is_error: bool = False):
    from connectors.mcp.client import ToolCallResult

    return ToolCallResult(text=text, data={"items": []} if data is None else data, is_error=is_error)


def _upstream(**kwargs):
    return patch("app.services.passthrough_call.call_tool_async", new=AsyncMock(**kwargs))


def _ctx(principal=ANALYST, **kwargs):
    from app.services.passthrough_call import Attribution, reader_context

    return reader_context(principal, Attribution("art1", 3, "run1"), **kwargs)


def _call(tool_id: str, arguments=None, ctx=None):
    from app.services.passthrough_call import call_passthrough

    return asyncio.run(call_passthrough(tool_id, arguments or {}, ctx or _ctx()))


def test_a_per_user_source_with_only_a_shared_secret_needs_a_connection(seeded_app, monkeypatch):
    monkeypatch.setenv("READER_UP_SHARED_TOKEN", "shared-secret")
    seed = _seed()
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"])
    assert outcome.kind == "needs_connection"
    assert outcome.source_id == seed["source_id"]
    upstream.assert_not_called()


def test_a_reader_call_rides_only_the_readers_own_credential(seeded_app, monkeypatch):
    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"], {"user_id": "admin1", "caller_user_id": "admin1"})
    assert outcome.kind == "ok"
    kwargs = upstream.await_args.kwargs
    assert kwargs["reader_credential_only"] is True
    assert kwargs["caller_user_id"] == "analyst1"
    assert kwargs["caller_agent_id"] is None


def test_a_principal_that_is_not_a_person_is_refused(seeded_app):
    seed = _seed()
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"], ctx=_ctx(principal="analyst1"))
    assert (outcome.kind, outcome.reason) == ("forbidden", "no_owner")
    upstream.assert_not_called()


def test_a_shared_source_is_refused_for_a_reader_call(seeded_app):
    seed = _seed(scope="shared", source_id="src_reader_shared", name="reader-shared")
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"], ctx=_ctx(principal=ADMIN))
    assert (outcome.kind, outcome.reason) == ("forbidden", "source_not_per_user")
    upstream.assert_not_called()


def test_a_tool_that_writes_is_refused_even_for_an_admin(seeded_app, monkeypatch):
    seed = _seed(mutating=True, source_id="src_reader_w", name="reader-w")
    _connect(monkeypatch, seed["source_id"], "admin1")
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"], ctx=_ctx(principal=ADMIN))
    assert (outcome.kind, outcome.reason) == ("forbidden", "mutating_tool")
    upstream.assert_not_called()


def test_no_grant_is_forbidden(seeded_app):
    seed = _seed(grant=False, source_id="src_reader_ng", name="reader-ng")
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("forbidden", "grant_denied")
    upstream.assert_not_called()


def test_an_unknown_tool_is_unavailable(seeded_app):
    outcome = _call("nope.search")
    assert (outcome.kind, outcome.reason) == ("unavailable", "tool_not_found")


def test_a_tool_error_is_an_upstream_error(seeded_app, monkeypatch):
    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    with _upstream(return_value=_result(text="rate limited upstream", data=None, is_error=True)):
        outcome = _call(seed["tool_id"])
    assert outcome.kind == "upstream_error"
    assert outcome.reason == "tool_error"


def test_audit_params_name_the_attributed_run_and_keep_artifact_and_plain_calls_unchanged(seeded_app, monkeypatch):
    import json

    from app.api.mcp_policy import caller_authority
    from app.services.passthrough_call import PassthroughContext, RunAttribution, reader_context
    from src.repositories import audit_repo

    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    plain = PassthroughContext(authority=caller_authority(ANALYST))
    run = reader_context(ANALYST, RunAttribution("certified_query:q1", "check", "a certified query"))
    with _upstream(return_value=_result()):
        for ctx in (plain, _ctx(), run):
            assert _call(seed["tool_id"], ctx=ctx).kind == "ok"
    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=3)
    params = [
        {
            key: value
            for key, value in (r["params"] if isinstance(r["params"], dict) else json.loads(r["params"])).items()
            if not key.endswith("_ms")
        }
        for r in rows
    ]
    base = {"tool_id": seed["tool_id"], "is_error": False, "credential": "user"}
    assert sorted(params, key=json.dumps) == sorted(
        [
            base,
            {**base, "artifact_id": "art1", "artifact_version": 3, "run_id": "run1"},
            {**base, "via": "certified_query:q1", "run_kind": "check"},
        ],
        key=json.dumps,
    )


def test_a_fetch_run_records_how_long_each_step_of_its_call_took(seeded_app, monkeypatch, caplog):
    import json
    import logging

    from app.services.passthrough_call import Attribution
    from src.artifacts.mcp_fetch import run_fetches
    from src.repositories import audit_repo
    from tests._mcp_status_stub import stub_server

    fetch = {
        "name": "issues",
        "source": "reader-tm",
        "tool": "search",
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    }
    caplog.set_level(logging.INFO, logger="src.artifacts.mcp_fetch")
    with stub_server() as base:
        seed = _seed(source_id="src_reader_tm", name="reader-tm", url=f"{base}/rows")
        _connect(monkeypatch, seed["source_id"])
        started = time.monotonic()
        run = asyncio.run(
            run_fetches(
                [fetch],
                ANALYST,
                run_date=date(2026, 11, 28),
                deadline=time.monotonic() + 30,
                attribution=Attribution("art1", 1, "run1"),
                budget=lambda artifact_id, cap: True,
                admit=lambda fetch: None,
            )
        )
        wall_ms = int((time.monotonic() - started) * 1000)
    assert run.fetches["issues"].kind == "ok", run.fetches["issues"]
    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=1)
    params = rows[0]["params"] if isinstance(rows[0]["params"], dict) else json.loads(rows[0]["params"])
    steps = (
        "queue_ms",
        "gate_ms",
        "credential_ms",
        "session_ms",
        "call_ms",
        "list_tools_ms",
        "schema_wait_ms",
        "schema_ms",
        "normalize_ms",
        "thread_cpu_ms",
    )
    for key in steps:
        assert isinstance(params[key], int) and params[key] >= 0, key
    assert "follower_wait_ms" not in params
    assert params["session_new"] == 1
    assert params["credential_ms"] <= params["session_ms"]
    assert params["gate_ms"] + params["session_ms"] + params["call_ms"] + params["list_tools_ms"] <= wall_ms
    assert params["schema_wait_ms"] + params["schema_ms"] + params["normalize_ms"] <= wall_ms
    closed = [record for record in caplog.records if record.getMessage() == "mcp run sessions closed"]
    assert [record.sessions_opened for record in closed] == [1]
    assert 0 <= closed[0].close_ms <= closed[0].run_ms <= wall_ms


def test_a_missing_reader_credential_at_forward_needs_a_connection(seeded_app, monkeypatch):
    from connectors.mcp.client import ReaderCredentialRequired

    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    with _upstream(side_effect=ReaderCredentialRequired(seed["source_id"])):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("needs_connection", "credential_missing")


def test_a_rejected_personal_sign_in_upstream_needs_a_connection(seeded_app, monkeypatch):
    from src import mcp_source_health

    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    failure = RuntimeError("401")
    diag = mcp_source_health.Diag(
        outcome="auth_rejected",
        phase="connect",
        error_class="HTTPStatusError",
        http_status=401,
        personal_credential=True,
    )
    setattr(failure, "mcp_diagnosis", diag)
    with _upstream(side_effect=failure):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("needs_connection", "upstream_auth_rejected")


def test_a_probe_drops_the_retry_after_of_a_429_once_a_later_post_succeeds():
    import httpx2

    from connectors.mcp.client import _Probe

    def answer(method: str, status: int, headers: dict[str, str] | None = None) -> httpx2.Response:
        return httpx2.Response(status, headers=headers, request=httpx2.Request(method, "https://source.test/mcp"))

    probe = _Probe()
    asyncio.run(probe.on_response(answer("POST", 429, {"Retry-After": "7"})))
    assert (probe.http_status, probe.retry_after) == (429, "7")
    asyncio.run(probe.on_response(answer("GET", 200)))
    assert probe.retry_after == "7"
    asyncio.run(probe.on_response(answer("POST", 202)))
    assert (probe.http_status, probe.retry_after) == (429, None)


@pytest.mark.parametrize(
    ("header", "retry_after"),
    [
        ("7", 7.0),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
        ("soon", None),
        ("Mon, 1 Jan 99999999999999 00:00:00 GMT", None),
        (None, None),
    ],
)
def test_an_upstream_429_is_throttled_with_its_retry_after_and_still_a_502_on_rest(
    seeded_app, monkeypatch, header, retry_after
):
    from app.api.mcp_passthrough import _rest_refusal
    from src import mcp_source_health

    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    failure = RuntimeError("429")
    diag = mcp_source_health.diagnose(
        failure, "call", http_status=429, retry_after=mcp_source_health.parse_retry_after(header)
    )
    setattr(failure, "mcp_diagnosis", diag)
    with _upstream(side_effect=failure):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason, outcome.retry_after) == ("throttled", "upstream_rate_limited", retry_after)
    refusal = _rest_refusal(outcome)
    assert (refusal.status_code, refusal.headers) == (502, None)


def test_a_retry_after_of_another_status_is_not_carried(seeded_app):
    from src import mcp_source_health

    diag = mcp_source_health.diagnose(RuntimeError("503"), "call", http_status=503, retry_after=9.0)
    assert diag is not None and diag.retry_after is None
    later = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    assert mcp_source_health.parse_retry_after("Thu, 01 Jan 2026 00:00:30 GMT", now=later) == 30.0


def test_a_transport_failure_is_an_upstream_error(seeded_app, monkeypatch):
    seed = _seed()
    _connect(monkeypatch, seed["source_id"])
    with _upstream(side_effect=RuntimeError("connection reset")):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("upstream_error", "upstream_failed")


def test_a_rate_limited_call_is_throttled_and_a_check_spends_no_token(seeded_app, monkeypatch):
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.services.passthrough_call import check_passthrough

    reset_rate_buckets_for_tests()
    seed = _seed(rate_limit_pm=1, source_id="src_reader_rl", name="reader-rl")
    _connect(monkeypatch, seed["source_id"])
    for _ in range(3):
        assert check_passthrough(seed["tool_id"], {}, _ctx()).reason == "admitted"
    with _upstream(return_value=_result()):
        assert _call(seed["tool_id"]).kind == "ok"
        throttled = _call(seed["tool_id"])
    assert throttled.kind == "throttled"
    assert throttled.retry_after is not None
    reset_rate_buckets_for_tests()


def test_pii_is_masked_before_the_answer_leaves_the_service(seeded_app, monkeypatch):
    seed = _seed(pii_fields=["email"], source_id="src_reader_pii", name="reader-pii")
    _connect(monkeypatch, seed["source_id"])
    data = {"items": [{"email": "a@x.example", "login": "alice"}]}
    with _upstream(return_value=_result(text='{"items": [{"email": "a@x.example", "login": "alice"}]}', data=data)):
        outcome = _call(seed["tool_id"])
    assert outcome.data == {"items": [{"email": "[REDACTED]", "login": "alice"}]}
    assert "a@x.example" not in outcome.text


def test_an_answer_whose_pii_cannot_be_masked_is_refused(seeded_app, monkeypatch):
    from connectors.mcp.client import ToolCallResult

    seed = _seed(pii_fields=["email"], source_id="src_reader_pii2", name="reader-pii2")
    _connect(monkeypatch, seed["source_id"])
    with _upstream(return_value=ToolCallResult(text="email: a@x.example", data=None, is_error=False)):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("upstream_error", "pii_unredactable")
    assert "a@x.example" not in outcome.text and outcome.data is None


def test_an_oversized_answer_is_refused_before_it_is_redacted(seeded_app, monkeypatch):
    seed = _seed(pii_fields=["email"], source_id="src_reader_big", name="reader-big")
    _connect(monkeypatch, seed["source_id"])
    text = '{"items": [' + ",".join(['{"email": "a@x.example"}'] * 200) + "]}"
    with (
        _upstream(return_value=_result(text=text, data={"items": [{"email": "a@x.example"}] * 200})),
        patch("app.services.passthrough_call.redact_response") as redact,
    ):
        outcome = _call(seed["tool_id"], ctx=_ctx(max_response_bytes=100))
    assert (outcome.kind, outcome.reason) == ("too_large", "response_too_large")
    redact.assert_not_called()
    assert outcome.data is None


def test_a_grant_revoked_between_pages_fails_the_whole_fetch(seeded_app, monkeypatch):
    from src.artifacts.mcp_fetch import run_fetches
    from src.repositories import tool_registry_repo
    from app.services.passthrough_call import Attribution

    seed = _seed(source_id="src_reader_rv", name="reader-rv")
    _connect(monkeypatch, seed["source_id"])
    pages = [
        _result(data={"items": [{"id": 1}], "next": "c2"}),
        _result(data={"items": [{"id": 2}], "next": None}),
    ]

    async def upstream(*args, **kwargs):
        page = pages.pop(0)
        tool_registry_repo().remove_grant(seed["tool_id"], seed["group_id"])
        return page

    fetch = {
        "name": "issues",
        "source": "reader-rv",
        "tool": "search",
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
        "paging": {"cursor_arg": "cursor", "next_cursor_path": "next"},
        "max_pages": 5,
    }
    with patch("app.services.passthrough_call.call_tool_async", new=upstream):
        run = asyncio.run(
            run_fetches(
                [fetch],
                ANALYST,
                run_date=date(2026, 11, 11),
                deadline=time.monotonic() + 30,
                attribution=Attribution("art1", 1, "run1"),
                budget=lambda artifact_id, cap: True,
                admit=lambda fetch: None,
            )
        )
    result = run.fetches["issues"]
    assert (result.kind, result.reason) == ("forbidden", "grant_denied")
    assert result.rows == ()
    assert result.pages == 1


def _error_result(document: str):
    from connectors.mcp.client import ToolCallResult

    return ToolCallResult(
        text=document,
        data=None,
        is_error=True,
        error_text=document[:300],
        error_document=document,
    )


def test_a_tool_error_on_a_pii_tool_masks_personal_fields_in_its_message(seeded_app, monkeypatch):
    seed = _seed(pii_fields=["email"], source_id="src_reader_pe", name="reader-pe")
    _connect(monkeypatch, seed["source_id"])
    document = '{"error": "no access", "email": "a@x.example"}'
    with _upstream(return_value=_error_result(document)):
        outcome = _call(seed["tool_id"])
    assert (outcome.kind, outcome.reason) == ("upstream_error", "tool_error")
    assert "a@x.example" not in outcome.message
    assert "a@x.example" not in outcome.text
    assert "no access" in outcome.message


def test_a_non_json_tool_error_on_a_pii_tool_is_withheld(seeded_app, monkeypatch):
    from app.services.passthrough_call import PII_ERROR_WITHHELD

    seed = _seed(pii_fields=["email"], source_id="src_reader_pe2", name="reader-pe2")
    _connect(monkeypatch, seed["source_id"])
    with _upstream(return_value=_error_result("user a@x.example has no access")):
        outcome = _call(seed["tool_id"])
    assert "a@x.example" not in outcome.message and "a@x.example" not in outcome.text
    assert PII_ERROR_WITHHELD in outcome.message


def test_the_fetch_executor_never_surfaces_pii_from_a_tool_error(seeded_app, monkeypatch):
    from app.services.passthrough_call import Attribution
    from src.artifacts.mcp_fetch import run_fetches

    seed = _seed(pii_fields=["email"], source_id="src_reader_pe3", name="reader-pe3")
    _connect(monkeypatch, seed["source_id"])
    fetch = {
        "name": "people",
        "source": "reader-pe3",
        "tool": "search",
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    }
    with _upstream(return_value=_error_result('{"email": "a@x.example"}')):
        run = asyncio.run(
            run_fetches(
                [fetch],
                ANALYST,
                run_date=date(2026, 11, 11),
                deadline=time.monotonic() + 30,
                attribution=Attribution("art1", 1, "run1"),
                budget=lambda artifact_id, cap: True,
                admit=lambda fetch: None,
            )
        )
    result = run.fetches["people"]
    assert result.kind == "upstream_error"
    assert "a@x.example" not in result.message


@pytest.mark.parametrize("flag", [None, True, 1])
def test_a_reader_call_refuses_any_tool_not_recorded_as_read_only(seeded_app, monkeypatch, flag):
    import app.services.passthrough_call as service

    seed = _seed(source_id=f"src_reader_m{flag}", name=f"reader-m{flag}")
    real = service.tool_registry_repo()
    row = dict(real.get(seed["tool_id"]), mutating=flag)

    class Repo:
        def get(self, tool_id):
            return row

    monkeypatch.setattr(service, "tool_registry_repo", lambda: Repo())
    with _upstream(return_value=_result()) as upstream:
        outcome = _call(seed["tool_id"], ctx=_ctx(principal=ADMIN))
    assert (outcome.kind, outcome.reason) == ("forbidden", "mutating_tool")
    upstream.assert_not_called()


def test_a_reader_call_hands_the_byte_cap_to_the_client(seeded_app, monkeypatch):
    from connectors.mcp.client import ToolCallResult

    seed = _seed(source_id="src_reader_cap", name="reader-cap")
    _connect(monkeypatch, seed["source_id"])
    flagged = ToolCallResult(text="", data=None, is_error=False, response_bytes=5000, too_large=True)
    with _upstream(return_value=flagged) as upstream:
        outcome = _call(seed["tool_id"], ctx=_ctx(max_response_bytes=1000))
    assert upstream.await_args.kwargs["max_text_bytes"] == 1000
    assert (outcome.kind, outcome.reason, outcome.response_bytes) == ("too_large", "response_too_large", 5000)


def test_the_client_refuses_oversized_text_before_parsing_it(monkeypatch):
    import connectors.mcp.client as client

    def no_parse(text):
        raise AssertionError("parsed an oversized answer")

    monkeypatch.setattr(client, "_parse_json", no_parse)

    class Block:
        type = "text"

        def __init__(self, text):
            self.text = text

    result = client._to_call_result([Block('{"rows": "' + "x" * 500 + '"}')], max_text_bytes=100)
    assert result.too_large and result.data is None and result.text == ""
    assert (result.response_bytes or 0) > 100


def test_the_client_measures_the_larger_channel_not_the_sum():
    import connectors.mcp.client as client

    class Block:
        type = "text"
        text = "ok"

    structured = {"a": "xxxxxx"}
    result = client._to_call_result([Block()], structured=structured, max_text_bytes=16)
    assert not result.too_large
    assert result.response_bytes == 15
    assert result.data == structured


def test_a_refused_call_spends_no_budget(seeded_app, monkeypatch):
    from app.services.passthrough_call import Attribution
    from src.artifacts.mcp_fetch import run_fetches

    seed = _seed(source_id="src_reader_nb", name="reader-nb")
    reserved = []
    fetch = {
        "name": "issues",
        "source": "reader-nb",
        "tool": "search",
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    }
    with _upstream(return_value=_result()) as upstream:
        run = asyncio.run(
            run_fetches(
                [fetch],
                ANALYST,
                run_date=date(2026, 11, 11),
                deadline=time.monotonic() + 30,
                attribution=Attribution("art1", 1, "run1"),
                budget=lambda artifact_id, cap: reserved.append(artifact_id) or True,
                admit=lambda fetch: None,
            )
        )
    assert run.fetches["issues"].kind == "needs_connection"
    assert reserved == []
    upstream.assert_not_called()
    assert seed["source_id"]


def test_a_source_grant_revoked_between_pages_is_seen_inside_an_active_request_memo(seeded_app, monkeypatch):
    from app.services.passthrough_call import Attribution
    from src.artifacts.mcp_fetch import run_fetches
    from src.repositories import resource_grants_repo
    from src.request_memo import request_memo

    seed = _seed(source_id="src_reader_memo", name="reader-memo")
    _connect(monkeypatch, seed["source_id"])
    conn = get_system_db()
    other = UserGroupsRepository(conn).create(name="reader-memo-other", description=None)
    conn.close()
    pages = [
        _result(data={"items": [{"id": 1}], "next": "c2"}),
        _result(data={"items": [{"id": 2}], "next": None}),
    ]

    async def upstream(*args, **kwargs):
        page = pages.pop(0)
        resource_grants_repo().ensure_grant(
            group_id=other["id"], resource_type="mcp_source", resource_id=seed["source_id"]
        )
        return page

    fetch = {
        "name": "issues",
        "source": "reader-memo",
        "tool": "search",
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
        "paging": {"cursor_arg": "cursor", "next_cursor_path": "next"},
        "max_pages": 5,
    }
    with request_memo(), patch("app.services.passthrough_call.call_tool_async", new=upstream):
        run = asyncio.run(
            run_fetches(
                [fetch],
                ANALYST,
                run_date=date(2026, 11, 11),
                deadline=time.monotonic() + 30,
                attribution=Attribution("art1", 1, "run1"),
                budget=lambda artifact_id, cap: True,
                admit=lambda fetch: None,
            )
        )
    result = run.fetches["issues"]
    assert (result.kind, result.reason, result.pages) == ("forbidden", "grant_denied", 1)


def test_a_huge_scalar_is_refused_without_being_encoded(monkeypatch):
    import json

    import connectors.mcp.client as client

    def refuse(*args, **kwargs):
        raise AssertionError("encoded a payload that was already over the cap")

    monkeypatch.setattr(json.JSONEncoder, "iterencode", refuse)
    size = client.response_size("", {"blob": "x" * 8_000_000}, limit=1024)
    assert size > 1024
