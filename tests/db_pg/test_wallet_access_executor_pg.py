from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from mcp.types import REQUEST_TIMEOUT

from tests.wallet.fake_apify import FakeApify

TOKEN = "apify_executor_token_gen1_0123456789abcdef"
TOKEN2 = "apify_executor_token_gen2_fedcba9876543210"


class HookedApify(FakeApify):
    def __init__(self, **kwargs: Any) -> None:
        self.on_initialize = kwargs.pop("on_initialize", None)
        self.on_call = kwargs.pop("on_call", None)
        self.call_result = kwargs.pop("call_result", None)
        self.rpc_error = kwargs.pop("rpc_error", None)
        super().__init__(**kwargs)

    def _mcp(self, entry: dict[str, Any]) -> Any:
        message = json.loads(entry["body"])
        if self.rpc_error is not None and message.get("method") == "tools/call":
            from starlette.responses import Response

            from tests.wallet.fake_apify import sse_event

            reply = {"jsonrpc": "2.0", "id": message["id"], "error": self.rpc_error}
            headers = {"content-type": "text/event-stream", "mcp-session-id": self.session_id}
            return Response(sse_event(reply), status_code=200, headers=headers)
        return super()._mcp(entry)

    def _result(self, method: str | None, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize" and self.on_initialize is not None:
            self.on_initialize()
        if method == "tools/call":
            if self.on_call is not None:
                self.on_call()
            if self.call_result is not None:
                return self.call_result
        return super()._result(method, params)


def _search_result(text: str) -> dict[str, Any]:
    from tests.wallet.fake_apify import _fixture

    result = _fixture("search_actors_result.json")["result"]
    result["content"] = [{"type": "text", "text": text}]
    result["structuredContent"]["query"] = text
    return result


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo

    reset_rate_buckets_for_tests()
    for uid in ("ua", "ub", "uc"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    g1 = user_groups_repo().create(name="g1")["id"]
    g3 = user_groups_repo().create(name="g3")["id"]
    for uid in ("ua", "ub"):
        user_group_members_repo().add_member(uid, g1, source="admin")
        user_group_members_repo().add_member(uid, g3, source="admin")
    agents_repo().create(id="ag_x", owner_user_id="ua", name="X", slug="x")
    agents_repo().create(id="ag_y", owner_user_id="ub", name="Y", slug="y")
    yield {"g1": g1, "g3": g3, "engine": pg_engine}
    reset_rate_buckets_for_tests()


def _settings(monkeypatch, **overrides):
    from src.wallet import access_adapters

    real = access_adapters.get_value

    def fake(section, key, default=None):
        if section == "wallet" and key in overrides:
            return overrides[key]
        return real(section, key, default=default)

    monkeypatch.setattr(access_adapters, "get_value", fake)


def _activate(repo, cred, token):
    assert repo.store_credential(cred["id"], cred["operation_token"], token)
    assert repo.activate_credential(cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=10), None)


def _open(repo, *, everyone=False, groups=(), renew=None):
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id="ag_x",
        manager_user_id="ua",
        idempotency_key=uuid.uuid4().hex,
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=everyone,
        group_ids=list(groups),
        renew_access_id=renew,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    return cred


def _access(*, everyone=False, groups=(), token=TOKEN):
    from src.repositories import wallet_access_repo

    repo = wallet_access_repo()
    cred = _open(repo, everyone=everyone, groups=groups)
    _activate(repo, cred, token)
    return repo.get_access(cred["access_id"])


def _owner():
    return _caller("ua", "ag_x")


def _recipient():
    return _caller("ub", "ag_y")


def _caller(user_id, agent_id):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    return WalletCaller(
        user_id=user_id,
        agent_id=agent_id,
        spender_user_id=user_id,
        human=False,
        session_id="sess-1",
        turn_id="turn-1",
        credential_kind="agent_session",
        authority=CallerAuthority(user_id=user_id, agent_id=agent_id, restricted=True),
    )


def _run(coro, timeout=10):
    return asyncio.run(asyncio.wait_for(coro, timeout))


def _execute(tool, arguments, caller, fake, **kwargs):
    from src.wallet.access_executor import execute

    return _run(execute(tool, arguments, caller, inner=httpx2.ASGITransport(app=fake), **kwargs))


def _usage(engine, access_id=None):
    with engine.connect() as conn:
        if access_id is None:
            rows = conn.execute(sa.text("SELECT * FROM access_usage ORDER BY started_at")).mappings().all()
        else:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM access_usage WHERE access_id = :a ORDER BY started_at"), {"a": access_id}
                )
                .mappings()
                .all()
            )
    return [dict(r) for r in rows]


def _bearers(fake):
    return {r["headers"].get("authorization") for r in fake.requests}


SEARCH = {"keywords": "web scraper", "limit": 3}


def test_usage_row_exists_before_dispatch(env):
    access = _access()
    seen: list[list[dict]] = []
    fake = HookedApify(token=TOKEN, on_call=lambda: seen.append(_usage(env["engine"], access["id"])))
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.ok and result.error is None
    assert len(seen) == 1 and len(seen[0]) == 1
    assert seen[0][0]["state"] == "started" and seen[0][0]["outcome"] is None
    final = _usage(env["engine"], access["id"])
    assert len(final) == 1 and final[0]["state"] == "finished" and final[0]["outcome"] == "ok"
    assert final[0]["id"] == result.usage_id == seen[0][0]["id"]
    assert final[0]["tool"] == "apify_search_actors"
    assert final[0]["credential_kind"] == "agent_session"
    assert final[0]["session_id"] == "sess-1" and final[0]["turn_id"] == "turn-1"
    assert final[0]["mcp_source_id"] == access["mcp_source_id"]


def test_outcomes_ok_error_timeout_cancelled_too_large(env, monkeypatch):
    access = _access()
    ok = _execute("apify_search_actors", SEARCH, _owner(), FakeApify(token=TOKEN))
    assert ok.ok and ok.data is not None and ok.access_id == access["id"]

    erroring = HookedApify(token=TOKEN, call_result={**_search_result("boom"), "isError": True})
    err = _execute("apify_search_actors", SEARCH, _owner(), erroring)
    assert not err.ok and err.error == "upstream_error"

    _settings(monkeypatch, access_call_timeout_seconds=1)
    slow = FakeApify(token=TOKEN, delay_s=3)
    timed = _execute("apify_search_actors", SEARCH, _owner(), slow)
    assert not timed.ok and timed.error == "timeout"

    _settings(monkeypatch, access_call_timeout_seconds=30, access_max_receive_bytes=2048)
    big = FakeApify(token=TOKEN, oversize={"/": 50_000})
    large = _execute("apify_search_actors", SEARCH, _owner(), big)
    assert not large.ok and large.error == "response_too_large"

    from src.wallet.access_executor import execute

    hanging = FakeApify(token=TOKEN, delay_s=5)

    async def cancel_midway():
        reached = asyncio.Event()

        async def signalling(scope, receive, send):
            reached.set()
            await hanging(scope, receive, send)

        task = asyncio.create_task(
            execute("apify_search_actors", SEARCH, _owner(), inner=httpx2.ASGITransport(app=signalling))
        )
        await reached.wait()
        task.cancel()
        await task

    with pytest.raises(asyncio.CancelledError):
        _run(cancel_midway())

    rows = _usage(env["engine"], access["id"])
    assert [(r["outcome"], r["error_code"]) for r in rows] == [
        ("ok", None),
        ("upstream_error", "upstream_error"),
        ("timeout", "timeout"),
        ("upstream_error", "response_too_large"),
        ("cancelled", "cancelled"),
    ]
    assert all(r["state"] == "finished" and r["latency_ms"] is not None for r in rows)


def test_finance_test_refuses_mutating_tool_itself(env):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    access = _access()
    tester = WalletCaller(
        user_id="fin",
        agent_id=None,
        spender_user_id="fin",
        human=True,
        session_id=None,
        turn_id=None,
        credential_kind="admin_test",
        authority=CallerAuthority(user_id="fin", agent_id=None, restricted=False),
    )
    fake = HookedApify(token=TOKEN)
    arguments = {"actor": "apify/web-scraper", "input": {}}
    result = _execute("apify_call_actor", arguments, tester, fake, access_id=access["id"], finance_test=True)
    assert not result.ok and result.error == "access_tool_not_testable"
    assert fake.requests == []
    assert _usage(env["engine"], access["id"]) == []


def test_denied_call_recorded_with_code(env):
    access = _access()
    fake = FakeApify(token=TOKEN)
    result = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=access["id"])
    assert not result.ok and result.error == "access_not_found"
    assert result.text == "" and result.data is None
    assert result.access_id is None and result.usage_id is None
    assert fake.requests == []
    assert _usage(env["engine"], access["id"]) == []
    shared = _access(groups=[env["g1"]])
    from src.repositories import wallet_access_repo

    wallet_access_repo().revoke(shared["id"], "ua", "test")
    denied = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=shared["id"])
    assert denied.error == "access_revoked"
    rows = _usage(env["engine"], shared["id"])
    assert len(rows) == 1
    assert rows[0]["outcome"] == "denied" and rows[0]["error_code"] == "access_revoked"
    assert rows[0]["caller_user_id"] == "ub" and rows[0]["agent_id"] == "ag_y"

    none = _execute("apify_search_actors", SEARCH, _recipient(), fake)
    assert not none.ok and none.error == "no_purchased_access" and none.usage_id is None

    unknown = _execute("apify_abort_actor_run", {}, _owner(), fake)
    assert unknown.error == "access_tool_unknown"
    missing = _execute("apify_search_actors", SEARCH, _owner(), fake, access_id="nope")
    assert missing.error == "access_not_found"
    assert fake.requests == []


def _revoke(access, env):
    from src.repositories import wallet_access_repo

    wallet_access_repo().revoke(access["id"], "ua", "test")


def _expire(access, env):
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE purchased_access SET expires_at = :t WHERE id = :a"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "a": access["id"]},
        )


def _remove_group(access, env):
    from src.repositories import user_group_members_repo

    user_group_members_repo().remove_member("ub", env["g1"])


def _deactivate_funder(access, env):
    from src.repositories import users_repo

    users_repo().update("ua", active=False)


def _drop_scope(access, env):
    from src.repositories import agents_repo

    agents_repo().set_scope("ag_y", [])


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (_revoke, "access_revoked"),
        (_expire, "access_expired"),
        (_remove_group, "access_not_shared_with_you"),
        (_deactivate_funder, "access_not_active"),
        (_drop_scope, "connection_not_in_scope"),
    ],
)
def test_revalidated_right_before_tools_call(env, mutate, code):
    from src.repositories import agents_repo

    access = _access(groups=[env["g1"]])
    agents_repo().update("ag_y", connections_mode="selected")
    agents_repo().set_scope("ag_y", [("connection", access["mcp_source_id"])])
    fake = HookedApify(token=TOKEN, on_initialize=lambda: mutate(access, env))
    result = _execute("apify_search_actors", SEARCH, _recipient(), fake)
    assert "initialize" in fake.rpc_methods()
    assert "tools/call" not in fake.rpc_methods()
    assert not result.ok and result.error == code
    rows = _usage(env["engine"], access["id"])
    assert len(rows) == 1 and rows[0]["outcome"] == "denied" and rows[0]["error_code"] == code


def test_generation_change_before_tools_call_is_refused(env):
    from src.repositories import wallet_access_repo

    access = _access()
    repo = wallet_access_repo()

    def renew():
        _activate(repo, _open(repo, renew=access["id"]), TOKEN2)

    fake = HookedApify(token=TOKEN, on_initialize=renew)
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert "tools/call" not in fake.rpc_methods()
    assert result.error == "credential_unavailable"


def test_exact_credential_only(env):
    from src.repositories import wallet_access_repo

    access = _access()
    repo = wallet_access_repo()
    _activate(repo, _open(repo, renew=access["id"]), TOKEN2)
    _access(token="apify_other_access_token_000000000000")
    fake = FakeApify(token=TOKEN2)
    result = _execute("apify_search_actors", SEARCH, _owner(), fake, access_id=access["id"])
    assert result.ok
    assert _bearers(fake) == {f"Bearer {TOKEN2}"}
    row = _usage(env["engine"], access["id"])[0]
    assert row["credential_id"] == repo.active_credential(access["id"])["id"]


def test_result_scrubbed_with_snapshot_even_if_generation_deleted_mid_call(env):
    from src.repositories import system_secrets_repo, wallet_access_repo
    from src.repositories.wallet_access_pg import credential_secret_name

    access = _access()
    repo = wallet_access_repo()
    old = repo.active_credential(access["id"])
    _activate(repo, _open(repo, renew=access["id"]), TOKEN2)
    leak = f"old {TOKEN} new {TOKEN2}"
    fake = HookedApify(
        token=TOKEN2,
        on_call=lambda: system_secrets_repo().delete(credential_secret_name(old["id"])),
        call_result=_search_result(leak),
    )
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.ok
    blob = json.dumps({"text": result.text, "data": result.data})
    assert TOKEN not in blob and TOKEN2 not in blob
    assert "[credential removed]" in result.text


def test_tool_error_result_is_returned_scrubbed(env, caplog):
    access = _access()
    marker = "UPSTREAM-TOOL-MESSAGE"
    fake = HookedApify(
        token=TOKEN,
        call_result={**_search_result(f"{marker} {TOKEN}"), "isError": True},
    )
    with caplog.at_level(logging.DEBUG):
        result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert not result.ok and result.error == "upstream_error"
    assert marker in result.text and TOKEN not in result.text
    assert TOKEN not in repr(result) + json.dumps({"text": result.text, "data": result.data})
    row = _usage(env["engine"], access["id"])[0]
    assert (row["outcome"], row["error_code"]) == ("upstream_error", "upstream_error")
    assert marker not in json.dumps(row, default=str) and TOKEN not in json.dumps(row, default=str)
    assert marker not in caplog.text and TOKEN not in caplog.text


def test_rpc_error_detail_reaches_caller_without_token(env, caplog):
    access = _access()
    message = (
        f"Input validation error: /waitSecs: must be <= 45\x07 bearer {TOKEN} " + json.dumps(TOKEN) + " " + "y" * 900
    )
    fake = HookedApify(token=TOKEN, rpc_error={"code": -32602, "message": message})
    with caplog.at_level(logging.DEBUG):
        result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert not result.ok and result.error == "upstream_error"
    assert result.detail is not None
    assert "/waitSecs: must be <= 45" in result.detail
    assert TOKEN not in result.detail and "\x07" not in result.detail
    assert len(result.detail) <= 500
    assert result.text == "" and result.data is None
    row = _usage(env["engine"], access["id"])[0]
    dumped = json.dumps(row, default=str)
    assert row["error_code"] == "upstream_error" and "waitSecs" not in dumped and TOKEN not in dumped
    assert "waitSecs" not in caplog.text and TOKEN not in caplog.text


def test_transport_failure_stays_code_only(env, monkeypatch):
    _settings(monkeypatch, access_call_timeout_seconds=2)
    _access()
    marker = "BROKEN-INIT-MARKER"
    fake = FakeApify(token=TOKEN, raw_sse={"initialize": f"event: message\ndata: {marker} {TOKEN}\n\n".encode()})
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert not result.ok and result.error in ("upstream_error", "timeout")
    assert result.detail is None
    assert marker not in repr(result) and TOKEN not in repr(result)


def test_arguments_validated_against_pinned_schema(env):
    access = _access()
    fake = FakeApify(token=TOKEN)
    for bad in ({"keywords": "x", "limit": 99}, {"keywords": "x", "unexpected": 1}, {"keywords": 5}):
        result = _execute("apify_search_actors", bad, _owner(), fake)
        assert not result.ok and result.error == "invalid_arguments"
    missing = _execute("apify_fetch_actor_details", {}, _owner(), fake)
    assert missing.error == "invalid_arguments"
    assert fake.requests == [] and _usage(env["engine"]) == []

    with_id = _execute("apify_search_actors", {**SEARCH, "access_id": access["id"]}, _owner(), fake)
    assert with_id.ok and with_id.access_id == access["id"]
    sent = [json.loads(r["body"]) for r in fake.requests if r["rpc_method"] == "tools/call"]
    assert sent[0]["params"]["name"] == "search-actors"
    assert sent[0]["params"]["arguments"] == SEARCH


def test_ledger_has_no_arguments_or_bodies(env):
    access = _access()
    marker = "argument-marker-7f3a"
    body_marker = "body-marker-91c2"
    fake = HookedApify(token=TOKEN, call_result=_search_result(body_marker))
    result = _execute("apify_search_actors", {"keywords": marker}, _owner(), fake)
    assert result.ok and body_marker in result.text
    dumped = json.dumps(_usage(env["engine"], access["id"]), default=str)
    assert marker not in dumped and body_marker not in dumped and TOKEN not in dumped


def test_basis_records_overlapping_groups(env):
    access = _access(groups=[env["g1"], env["g3"]])
    result = _execute("apify_search_actors", SEARCH, _recipient(), FakeApify(token=TOKEN))
    assert result.ok
    basis = _usage(env["engine"], access["id"])[0]["authorization_basis"]
    assert basis == {"kind": "group", "group_ids": sorted([env["g1"], env["g3"]])}

    owner = _execute("apify_search_actors", SEARCH, _owner(), FakeApify(token=TOKEN))
    assert owner.ok
    assert _usage(env["engine"], access["id"])[1]["authorization_basis"] == {"kind": "owner", "group_ids": []}


def test_rate_limit_finite_and_keyed(env, monkeypatch):
    _settings(monkeypatch, access_rate_limit_per_minute=2)
    access = _access(groups=[env["g1"]])
    other = _access(groups=[env["g1"]])
    fake = FakeApify(token=TOKEN)
    results = [_execute("apify_search_actors", SEARCH, _owner(), fake, access_id=access["id"]) for _ in range(3)]
    assert [r.error for r in results] == [None, None, "rate_limited"]
    calls = fake.rpc_methods().count("tools/call")
    assert calls == 2
    rows = _usage(env["engine"], access["id"])
    assert rows[-1]["outcome"] == "denied" and rows[-1]["error_code"] == "rate_limited"

    assert _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=access["id"]).ok
    assert _execute("apify_search_actors", SEARCH, _owner(), fake, access_id=other["id"]).ok


def test_no_process_cache_of_purchased_access(env):
    access = _access()
    fake = FakeApify(token=TOKEN)
    first = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=access["id"])
    assert first.error == "access_not_found"
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("INSERT INTO purchased_access_groups (access_id, group_id, added_by) VALUES (:a, :g, 'ua')"),
            {"a": access["id"], "g": env["g1"]},
        )
    second = _execute("apify_search_actors", SEARCH, _recipient(), fake)
    assert second.ok and second.access_id == access["id"]


def test_result_cut_at_max_result_bytes(env, monkeypatch):
    _access()
    _settings(monkeypatch, access_max_result_bytes=64)
    text = "x" * 500
    fake = HookedApify(token=TOKEN, call_result=_search_result(text))
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.ok and result.truncated
    assert len(result.text.encode()) <= 64
    assert result.data is None or len(json.dumps(result.data).encode()) <= 64


def test_explicit_id_out_of_reach_looks_like_a_missing_one(env):
    from src.repositories import wallet_access_repo

    unshared = _access()
    shared = _access(groups=[env["g1"]])
    for access in (unshared, shared):
        wallet_access_repo().revoke(access["id"], "ua", "test")
    fake = FakeApify(token=TOKEN)
    hidden = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=unshared["id"])
    missing = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id="no-such-access")
    assert (hidden.error, hidden.access_id, hidden.usage_id) == (missing.error, missing.access_id, missing.usage_id)
    assert hidden.error == "access_not_found"
    assert _usage(env["engine"], unshared["id"]) == []
    visible = _execute("apify_search_actors", SEARCH, _recipient(), fake, access_id=shared["id"])
    assert visible.error == "access_revoked" and visible.usage_id is not None


def test_paid_result_survives_output_schema_mismatch(env):
    access = _access()
    drifted = _search_result("drifted")
    drifted["structuredContent"]["actors"] = "not-a-list"
    fake = HookedApify(token=TOKEN, call_result=drifted)
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.ok and result.error is None
    assert result.data is not None and result.data["actors"] == "not-a-list"
    assert _usage(env["engine"], access["id"])[0]["outcome"] == "ok"
    assert "tools/list" not in fake.rpc_methods()


def test_detail_strips_control_characters_before_scrubbing(env):
    _access()
    split = f"{TOKEN[:12]}\x01{TOKEN[12:]} and {TOKEN[:20]}\u200b{TOKEN[20:]}"
    fake = HookedApify(token=TOKEN, rpc_error={"code": -32602, "message": f"bad input {split}"})
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.error == "upstream_error" and result.detail is not None
    assert TOKEN not in result.detail and "bad input" in result.detail
    assert TOKEN[:12] not in result.detail and TOKEN[12:] not in result.detail


def test_rpc_error_carries_no_raw_context(env):
    import connectors.mcp.client as mcp_client
    from src.wallet.access_network import PinnedConnection, UpstreamRpcError

    fake = HookedApify(token=TOKEN, rpc_error={"code": -32602, "message": f"echo {TOKEN}"})
    conn = PinnedConnection("https://mcp.apify.com/?tools=search-actors", TOKEN, 5, 1 << 20)
    with pytest.raises(UpstreamRpcError) as exc:
        _run(mcp_client.call_tool_async({}, "search-actors", SEARCH, pinned=conn, inner=httpx2.ASGITransport(app=fake)))
    assert exc.value.__context__ is None and exc.value.__cause__ is None
    assert TOKEN not in repr(exc.value) and TOKEN not in str(exc.value)


@pytest.mark.parametrize(("code", "expected"), [(REQUEST_TIMEOUT, "timeout"), (-32000, "upstream_error")])
def test_sdk_transport_rpc_errors_stay_code_only(env, code, expected):
    _access()
    fake = HookedApify(token=TOKEN, rpc_error={"code": code, "message": "Connection closed or timed out"})
    result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.error == expected and result.detail is None


def test_cancel_during_prepare_finalizes_the_row(env, monkeypatch):
    import threading

    from src.wallet import access_executor

    access = _access()
    real = access_executor._purchase_id
    preparing = threading.Event()
    proceed = threading.Event()

    def held(credential_id):
        preparing.set()
        proceed.wait(10)
        return real(credential_id)

    monkeypatch.setattr(access_executor, "_purchase_id", held)
    fake = FakeApify(token=TOKEN)

    async def cancel_midway():
        task = asyncio.create_task(
            access_executor.execute("apify_search_actors", SEARCH, _owner(), inner=httpx2.ASGITransport(app=fake))
        )
        assert await asyncio.to_thread(preparing.wait, 10)
        task.cancel()
        proceed.set()
        await task

    with pytest.raises(asyncio.CancelledError):
        _run(cancel_midway())
    rows = _usage(env["engine"], access["id"])
    assert len(rows) == 1 and rows[0]["state"] == "finished" and rows[0]["outcome"] == "cancelled"
    assert fake.requests == []


def test_late_finalize_after_reconciler_is_logged(env, caplog):
    from src.repositories import wallet_access_repo

    access = _access()
    fake = HookedApify(
        token=TOKEN,
        on_call=lambda: wallet_access_repo().mark_stale_usage_unknown(datetime.now(UTC) + timedelta(hours=1)),
    )
    with caplog.at_level(logging.WARNING):
        result = _execute("apify_search_actors", SEARCH, _owner(), fake)
    assert result.ok
    assert _usage(env["engine"], access["id"])[0]["outcome"] == "unknown"
    assert "already closed by the reconciler" in caplog.text


def test_call_timeout_stays_below_the_unknown_threshold(env, monkeypatch):
    from src.wallet import access_executor

    _settings(monkeypatch, access_call_timeout_seconds=600, access_usage_unknown_after_seconds=300)
    assert access_executor._call_timeout() == 270
    _settings(monkeypatch, access_call_timeout_seconds=600, access_usage_unknown_after_seconds=60)
    assert access_executor._call_timeout() == 50
    _settings(monkeypatch, access_call_timeout_seconds=30, access_usage_unknown_after_seconds=300)
    assert access_executor._call_timeout() == 30
    _settings(monkeypatch, access_call_timeout_seconds=30, access_usage_unknown_after_seconds=5)
    assert access_executor._call_timeout() == 1


def test_inner_session_deadline_honours_the_shortened_timeout(env, monkeypatch):
    import time

    import connectors.mcp.client as mcp_client
    from src.wallet.access_adapters import APIFY
    from src.wallet.access_network import PinnedConnection

    _settings(monkeypatch, access_call_timeout_seconds=60)
    conn = PinnedConnection(APIFY.mcp_endpoint, TOKEN, 1, 1 << 20)
    slow = FakeApify(token=TOKEN, delay_s=4)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        _run(mcp_client.list_tools_async({}, pinned=conn, inner=httpx2.ASGITransport(app=slow)))
    assert time.monotonic() - started < 3


def test_pinned_tool_list_is_filtered_to_the_allowlist(env):
    import connectors.mcp.client as mcp_client
    from src.wallet.access_adapters import APIFY
    from src.wallet.access_network import PinnedConnection

    conn = PinnedConnection(APIFY.mcp_endpoint, TOKEN, 5, 1 << 20)
    tools = _run(mcp_client.list_tools_async({}, pinned=conn, inner=httpx2.ASGITransport(app=FakeApify(token=TOKEN))))
    assert {t.name for t in tools} == set(APIFY.upstream_names)
