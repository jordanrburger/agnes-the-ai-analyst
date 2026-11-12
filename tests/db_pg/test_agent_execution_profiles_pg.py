"""Agent execution profiles on Postgres — §E of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.

`agent_execution_profiles` is Postgres-only (A3), so the PG half is where the
feature lives and the DuckDB half owes exactly one thing: a typed `501`, never
a crash. What is pinned here is what an owner or operator would notice:

- a value above the operator's ceiling is refused `422` with a named code,
  and nothing is written;
- PUT replaces, and a body that sets nothing clears the profile;
- only the owner writes; an admin may read; anyone else gets `404`;
- the profile dies with the agent;
- the broker's per-run budget sums the session's priced ledger rows PLUS the
  ones still buffered in this process, and refuses at the cap — not before.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

_POLICY = {
    "allowed_templates": ["python-heavy"],
    "allowed_egress_hosts": ["github.com", "*.github.com"],
    "max_turns_ceiling": 100,
    "tool_timeout_s_ceiling": 600,
    "run_budget_usd_ceiling": 10,
}


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(seeded_app_both, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_agent_execution_config", lambda: dict(_POLICY))
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Exec", slug=f"exec-{agent_id[:6]}")
    return {**seeded_app_both, "agent_id": agent_id}


def _url(e) -> str:
    return f"/api/v1/agents/{e['agent_id']}/execution-profile"


def _put(e, body, token=None):
    return e["client"].put(_url(e), headers=_h(token or e["analyst_token"]), json=body)


class TestDuckDbFailsClean:
    def test_both_routes_answer_the_typed_501(self, env):
        if env["backend"] != "duckdb":
            return
        for r in (
            env["client"].get(_url(env), headers=_h(env["analyst_token"])),
            _put(env, {"max_turns": 5}),
        ):
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"


class TestOwnerWrites:
    def test_a_profile_inside_the_policy_round_trips(self, env):
        if env["backend"] != "pg":
            return
        body = {
            "sandbox_template": "python-heavy",
            "egress_allow": ["GitHub.com", "api.github.com"],
            "max_turns": 40,
            "tool_timeout_s": 300,
            "run_budget_usd": 2.5,
            "max_run_minutes": 25,
        }
        r = _put(env, body)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["profile"]["egress_allow"] == ["github.com", "api.github.com"]
        assert out["profile"]["max_turns"] == 40
        assert out["profile"]["run_budget_usd"] == 2.5
        assert out["profile"]["updated_by"] == "analyst1"
        assert out["effective"]["sandbox_template"] == "python-heavy"
        assert out["policy"]["max_turns_ceiling"] == 100

        got = env["client"].get(_url(env), headers=_h(env["analyst_token"]))
        assert got.status_code == 200
        assert got.json()["profile"]["tool_timeout_s"] == 300
        assert got.json()["profile"]["max_run_minutes"] == 25
        assert got.json()["effective"]["max_run_minutes"] == 25

    @pytest.mark.parametrize(
        ("body", "code"),
        [
            ({"max_turns": 101}, "max_turns_above_ceiling"),
            ({"tool_timeout_s": 601}, "tool_timeout_above_ceiling"),
            ({"run_budget_usd": 10.5}, "run_budget_above_ceiling"),
            ({"sandbox_template": "gpu"}, "sandbox_template_not_allowed"),
            ({"egress_allow": ["evil.example.com"]}, "egress_host_not_allowed"),
        ],
    )
    def test_a_value_above_policy_is_refused_and_nothing_is_written(self, env, body, code):
        if env["backend"] != "pg":
            return
        from src.repositories import agent_execution_profiles_repo

        r = _put(env, body)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == code
        assert agent_execution_profiles_repo().get(env["agent_id"]) is None

    def test_put_replaces_and_an_empty_body_clears(self, env):
        if env["backend"] != "pg":
            return
        from src.repositories import agent_execution_profiles_repo

        assert _put(env, {"max_turns": 10, "run_budget_usd": 1}).status_code == 200
        second = _put(env, {"tool_timeout_s": 60}).json()["profile"]
        # PUT replaces: the fields the second body omitted are gone.
        assert second["max_turns"] is None and second["run_budget_usd"] is None
        assert second["tool_timeout_s"] == 60

        cleared = _put(env, {})
        assert cleared.status_code == 200
        assert cleared.json()["profile"] is None and cleared.json()["effective"] is None
        assert agent_execution_profiles_repo().get(env["agent_id"]) is None

    def test_the_update_is_audited_with_the_diff(self, env):
        if env["backend"] != "pg":
            return
        from src.repositories import audit_repo

        _put(env, {"max_turns": 10})
        _put(env, {"max_turns": 20})
        rows, _cursor = audit_repo().query(
            action="agent.execution_profile.update", resource=f"agent:{env['agent_id']}", limit=10
        )
        # Exactly one row per PUT — the handler writes it, so the fallback
        # middleware must stay silent (no duplicate).
        assert len(rows) == 2
        latest = rows[0]
        assert latest["user_id"] == "analyst1"
        params = latest["params"] if isinstance(latest["params"], dict) else json.loads(latest["params"])
        before = latest["params_before"]
        before = before if isinstance(before, dict) or before is None else json.loads(before)
        assert params["max_turns"] == 20
        assert before["max_turns"] == 10


class TestAuthMatrix:
    def test_an_admin_may_read_but_not_write_a_foreign_agent(self, env):
        if env["backend"] != "pg":
            return
        c = env["client"]
        assert c.get(_url(env), headers=_h(env["admin_token"])).status_code == 200
        r = _put(env, {"max_turns": 5}, token=env["admin_token"])
        assert r.status_code == 403, r.text

    def test_a_stranger_sees_nothing(self, env):
        if env["backend"] != "pg":
            return
        from app.auth.jwt import create_access_token
        from src.repositories import users_repo

        users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
        tok = create_access_token("stranger1", "stranger@test.com")
        assert env["client"].get(_url(env), headers=_h(tok)).status_code == 404
        assert _put(env, {"max_turns": 5}, token=tok).status_code == 404


class TestCascade:
    def test_the_profile_dies_with_the_agent(self, env):
        if env["backend"] != "pg":
            return
        from src.repositories import agent_execution_profiles_repo

        assert _put(env, {"max_turns": 10}).status_code == 200
        r = env["client"].delete(f"/api/v1/agents/{env['agent_id']}", headers=_h(env["analyst_token"]))
        assert r.status_code == 204, r.text
        assert agent_execution_profiles_repo().get(env["agent_id"]) is None


def _call_row(session_id: str, cost: float) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "created_at": datetime.now(UTC),
        "kind": "completion",
        "workload": "chat",
        "purpose": None,
        "session_id": session_id,
        "turn_id": None,
        "user_id": None,
        "agent_id": None,
        "job_id": None,
        "subject_id": None,
        "trace_id": None,
        "span_id": None,
        "provider": "anthropic",
        "upstream": "anthropic",
        "model_requested": "claude-opus-4-7",
        "model_response": "claude-opus-4-7",
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "cost_usd": cost,
        "priced_as": None,
        "latency_ms": 1,
        "status": "ok",
        "error_type": None,
        "http_status": 200,
        "prompt_chars": None,
        "completion_chars": None,
        "stop_reason": None,
        "stream_complete": None,
        "response_truncated": None,
    }


class TestRunBudgetLedger:
    def test_no_budget_means_no_state(self, env):
        if env["backend"] != "pg":
            return
        from app.api.broker_agent_policy import run_budget_state

        assert run_budget_state(env["agent_id"], "sess-1") is None
        _put(env, {"max_turns": 5})
        assert run_budget_state(env["agent_id"], "sess-1") is None

    def test_spend_is_the_sessions_ledger_plus_what_is_still_buffered(self, env, monkeypatch):
        if env["backend"] != "pg":
            return
        from app.api import broker_agent_policy as bap
        from src.repositories import llm_calls_repo

        _put(env, {"run_budget_usd": 1.0})
        llm_calls_repo().insert_batch([_call_row("sess-1", 0.4), _call_row("sess-1", 0.2), _call_row("other", 5.0)])

        state = bap.run_budget_state(env["agent_id"], "sess-1")
        assert state == pytest.approx((1.0, 0.6))
        # Below the cap: allowed.
        assert bap.check_run_budget(state) is None

        # A row the accumulator has not flushed yet still counts, so a burst
        # inside one flush interval cannot overshoot.
        acc = bap.UsageAccumulator(flush_size=10_000, flush_interval_s=10_000)
        monkeypatch.setattr(bap, "usage_accumulator", acc)
        with acc._lock:
            acc._call_rows.append(_call_row("sess-1", 0.4))
        state = bap.run_budget_state(env["agent_id"], "sess-1")
        assert state == pytest.approx((1.0, 1.0))
        # AT the cap: refused.
        assert bap.check_run_budget(state) == "run_budget_exhausted"

    def test_a_lowered_ceiling_lowers_an_existing_budget(self, env, monkeypatch):
        if env["backend"] != "pg":
            return
        import app.instance_config as ic
        from app.api.broker_agent_policy import run_budget_state

        _put(env, {"run_budget_usd": 8.0})
        monkeypatch.setattr(ic, "get_agent_execution_config", lambda: {**_POLICY, "run_budget_usd_ceiling": 3})
        assert run_budget_state(env["agent_id"], "sess-x") == pytest.approx((3.0, 0.0))
