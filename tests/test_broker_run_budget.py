"""Per-run USD budget at the LLM broker (agent execution profile, §E of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

`anthropic_proxy` refuses a completion with `429 run_budget_exhausted` once the
session's priced spend has REACHED its agent's `run_budget_usd` — never
before, and never on an instance that cannot hold a profile (DuckDB app-state
backend: the check must be a silent no-op, not a crash).

These run on the default (DuckDB) harness with `run_budget_state` stubbed so
the HTTP wiring is what is under test; the ledger arithmetic itself runs on a
real Postgres in `tests/db_pg/test_agent_execution_profiles_pg.py`.
"""

from __future__ import annotations

import asyncio
import json

import httpx

from tests.test_broker_routes import (  # noqa: F401 — fixtures
    _StubResponseClient,
    broker_agent_session,
    broker_app,
)


def _call(app, tok):
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(
                "/api/broker/anthropic/v1/messages",
                headers={"Authorization": f"Bearer {tok}"},
                json={"model": "claude-opus-4-7", "messages": []},
            )

    return asyncio.run(_run())


def _stub_upstream(monkeypatch):
    import app.api.broker as broker_mod

    _StubResponseClient.status_code = 200
    _StubResponseClient.body = json.dumps(
        {"id": "m1", "model": "claude-opus-4-7", "usage": {"input_tokens": 1, "output_tokens": 1}}
    ).encode()
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _StubResponseClient)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-static")
    monkeypatch.delenv("LLM_DISPATCHER_URL", raising=False)


def test_spend_at_the_budget_is_refused_before_any_upstream_call(broker_app, broker_agent_session, monkeypatch):  # noqa: F811
    import app.api.broker as broker_mod

    ctx = broker_agent_session()
    seen: list[tuple] = []

    def _state(agent_id, session_id, session=None):
        seen.append((agent_id, session_id))
        return (2.0, 2.0)

    monkeypatch.setattr(broker_mod, "run_budget_state", _state)

    class _Boom(_StubResponseClient):
        async def request(self, *a, **k):  # pragma: no cover - must not be reached
            if self._real:
                return await self._real.request(*a, **k)
            raise AssertionError("upstream must not be called once the run budget is spent")

    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _Boom)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-static")

    r = _call(broker_app, ctx["tok"])
    assert r.status_code == 429, r.text
    assert r.json()["detail"]["code"] == "run_budget_exhausted"
    # An SDK must not auto-retry an exhaustion.
    assert "retry-after" not in {k.lower() for k in r.headers}
    assert r.headers["x-agnes-run-budget-usd"] == "2.0000"
    assert r.headers["x-agnes-run-spent-usd"] == "2.0000"
    # Keyed on the TICKET's session and the session's agent — never on
    # anything the sandbox's request body could shape.
    assert seen == [(ctx["agent_id"], ctx["session_id"])]


def test_the_refusal_tells_an_sdk_not_to_retry_and_leaves_a_marker_for_the_engine_provider(
    broker_app,  # noqa: F811
    broker_agent_session,  # noqa: F811
    monkeypatch,
):
    import app.api.broker as broker_mod
    from app.api.broker_agent_policy import consume_budget_refusal
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    ctx = broker_agent_session()
    monkeypatch.setattr(broker_mod, "run_budget_state", lambda a, s, session=None: (2.0, 2.0))

    r = _call(broker_app, ctx["tok"])

    assert r.status_code == 429, r.text
    assert r.headers["x-should-retry"] == "false"
    assert r.headers["x-agnes-budget-refusal"] == "run_budget_exhausted"
    assert consume_budget_refusal(ctx["session_id"]) == "run_budget_exhausted"
    assert consume_budget_refusal(ctx["session_id"]) is None
    reset_coordination_for_tests()


def test_an_allowed_completion_leaves_no_marker(broker_app, broker_agent_session, monkeypatch):  # noqa: F811
    import app.api.broker as broker_mod
    from app.api.broker_agent_policy import consume_budget_refusal
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    ctx = broker_agent_session()
    monkeypatch.setattr(broker_mod, "run_budget_state", lambda a, s, session=None: (2.0, 1.0))
    _stub_upstream(monkeypatch)

    r = _call(broker_app, ctx["tok"])

    assert r.status_code == 200, r.text
    assert consume_budget_refusal(ctx["session_id"]) is None
    reset_coordination_for_tests()


def test_spend_below_the_budget_is_forwarded(broker_app, broker_agent_session, monkeypatch):  # noqa: F811
    import app.api.broker as broker_mod

    ctx = broker_agent_session()
    monkeypatch.setattr(broker_mod, "run_budget_state", lambda a, s, session=None: (2.0, 1.9))
    _stub_upstream(monkeypatch)

    r = _call(broker_app, ctx["tok"])
    assert r.status_code == 200, r.text


def test_a_remainder_too_small_for_one_answer_is_refused(broker_app, broker_agent_session, monkeypatch):  # noqa: F811
    import app.api.broker as broker_mod

    ctx = broker_agent_session()
    monkeypatch.setattr(broker_mod, "run_budget_state", lambda a, s, session=None: (2.0, 1.9999))
    _stub_upstream(monkeypatch)

    r = _call(broker_app, ctx["tok"])
    assert r.status_code == 429, r.text
    assert r.json()["detail"]["code"] == "run_budget_exhausted"
    assert r.headers["x-should-retry"] == "false"


def test_no_profile_on_the_duckdb_backend_is_a_silent_no_op(broker_app, broker_agent_session, monkeypatch):  # noqa: F811
    """The real `run_budget_state` on the DuckDB harness: the profile table is
    Postgres-only, so the check answers "no budget" and the call proceeds."""
    from app.api.broker_agent_policy import run_budget_state

    ctx = broker_agent_session()
    assert run_budget_state(ctx["agent_id"], ctx["session_id"]) is None
    _stub_upstream(monkeypatch)

    r = _call(broker_app, ctx["tok"])
    assert r.status_code == 200, r.text
