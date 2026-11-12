from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import jwt
import pytest

from tests.db_pg._personal_agent_wake_util import install_runtime_client, reply, text, tool

pytestmark = pytest.mark.pg_only


def _serve_mcp(tools: dict[str, bool]) -> tuple[ThreadingHTTPServer, SimpleNamespace]:
    seen = SimpleNamespace(calls=[], sessions=set())

    class Peer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            token = self.headers.get("authorization", "").removeprefix("Bearer ")
            seen.sessions.add(jwt.decode(token, options={"verify_signature": False})["chat_session_id"])
            message = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if "id" not in message:
                self._send(202, b"")
                return
            params = message.get("params") or {}
            if message["method"] == "initialize":
                result = {
                    "protocolVersion": params["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agnes", "version": "test"},
                }
            elif message["method"] == "tools/list":
                result = {
                    "tools": [
                        {"name": name, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": read_only}}
                        for name, read_only in tools.items()
                    ]
                }
            else:
                seen.calls.append(params["name"])
                result = {"content": [{"type": "text", "text": "orders, customers, invoices"}], "isError": False}
            self._send(200, json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode())

        def do_GET(self) -> None:
            self._send(405, b"")

        def do_DELETE(self) -> None:
            self._send(200, b"")

        def _send(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(seeded_app_both, monkeypatch):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    server, seen = _serve_mcp({"catalog": True, "artifact_create": False, "knowledge_repository_search": True})
    monkeypatch.setenv("AGNES_MCP_INTERNAL_URL", f"http://127.0.0.1:{server.server_port}")
    yield SimpleNamespace(
        client=seeded_app_both["client"],
        token=seeded_app_both["analyst_token"],
        admin=seeded_app_both["admin_token"],
        peer=seen,
    )
    server.shutdown()
    server.server_close()


def _agent(env, **extra) -> dict:
    body = {"name": "Reporter", "system_prompt": "You report on the data.", "runtime": "tools", **extra}
    created = env.client.post("/api/v1/agents", json=body, headers=_auth(env.token))
    assert created.status_code == 201, created.text
    assert created.json()["effective_runtime"] == "tools"
    return created.json()


def _ask(env, agent: dict):
    return env.client.post(
        f"/api/v1/agents/{agent['slug']}/responses", json={"input": "Which tables are there?"}, headers=_auth(env.token)
    )


def _run(env, agent: dict) -> dict:
    listed = env.client.get(f"/api/v1/agents/{agent['slug']}/runs", headers=_auth(env.token))
    assert listed.status_code == 200, listed.text
    (row,) = listed.json()["data"]
    return row


def test_a_tools_agent_answers_in_process_and_leaves_its_run_and_transcript(env, monkeypatch):
    from src.repositories import chat_message_repo, llm_usage_repo

    requests = install_runtime_client(
        monkeypatch, [reply(tool("catalog", "t1")), reply(text("There are three tables."))]
    )
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["answer"] == "There are three tables."
    session = body["session_id"]
    assert env.peer.calls == ["catalog"]
    assert env.peer.sessions == {session}
    assert len(requests) == 2
    roles = [m.role for m in chat_message_repo().list_messages(session)]
    assert roles == ["user", "assistant"]
    parts = chat_message_repo().list_messages(session)[-1].parts
    assert [p.get("tool") for p in parts if p["type"] == "tool"] == ["mcp__host__catalog"]
    assert len(llm_usage_repo().list_for_session(session, limit=10)) == 2
    run = _run(env, agent)
    assert (run["status"], run["session_id"], run["end_reason"]) == ("succeeded", session, "completed")


def test_a_write_tool_nobody_approved_is_refused_and_the_run_needs_its_owner(env, monkeypatch):
    install_runtime_client(
        monkeypatch,
        [reply(tool("artifact_create", "t1", title="Report", visibility="instance")), reply(text("I could not."))],
    )
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    assert env.peer.calls == []
    run = _run(env, agent)
    assert run["status"] == "needs_attention"
    assert "artifact_create" in (run.get("attention_reason") or "")


def test_a_refused_write_still_needs_its_owner_when_the_answer_comes_after_the_wait(env, monkeypatch):
    from app.chat import tool_runtime
    from src.repositories import agents_repo

    install_runtime_client(
        monkeypatch,
        [reply(tool("artifact_create", "t1", title="Report", visibility="instance")), reply(text("I could not."))],
    )
    agent = agents_repo().get_by_id(_agent(env)["id"])

    async def wait_then_follow_up() -> tuple[dict, dict]:
        waited = await tool_runtime.run_one_shot(
            user_email="analyst@test.com", agent=agent, prompt="Make a page.", timeout_s=0.001
        )
        followed = await tool_runtime.await_result(chat_id=waited["chat_id"], turn_id=waited["turn_id"], timeout_s=30)
        return waited, followed

    waited, followed = asyncio.run(wait_then_follow_up())

    assert waited["timed_out"] is True
    assert (followed["unattended_denials"], followed["unattended_denied_tool"]) == (1, "artifact_create")


def test_an_exhausted_monthly_budget_stops_the_run_before_any_model_call(env, monkeypatch):
    from src.repositories import llm_usage_repo

    requests = install_runtime_client(monkeypatch, [reply(text("unreachable"))])
    agent = _agent(env, token_budget_monthly=50)
    llm_usage_repo().insert_batch(
        [
            {
                "id": "u-prior",
                "agent_id": agent["id"],
                "user_id": "analyst1",
                "model": "claude-haiku-5-5",
                "input_tokens": 80,
            }
        ]
    )

    answered = _ask(env, agent)

    assert answered.status_code == 429, answered.text
    assert answered.json()["code"] == "budget_exhausted"
    assert requests == []
    run = _run(env, agent)
    assert (run["status"], run["end_reason"]) == ("failed", "budget_exhausted")


class _Inline:
    def submit(self, fn, *args):
        fn(*args)


def _shadow_on(env, monkeypatch) -> None:
    from app.chat import run_shadow

    shadow = {"sample_rate": 1.0, "daily_budget_usd": 1.0, "arms": ["claude-haiku-5-5+review"]}
    saved = env.client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"llm_model_routing_enabled": True}, "agent_review": {"shadow": shadow}}},
        headers=_auth(env.admin),
    )
    assert saved.status_code == 200, saved.text
    monkeypatch.setattr(run_shadow, "_pool", _Inline())


def test_a_read_only_run_is_repeated_on_the_shadow_arm_reviewed_judged_and_never_delivered(env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_run_shadows_repo, chat_message_repo, llm_calls_repo, llm_usage_repo

    requests = install_runtime_client(
        monkeypatch,
        [
            reply(tool("catalog", "t1")),
            reply(text("There are three tables.")),
            reply(tool("artifact_create", "s1", title="Tables"), tool("knowledge_repository_search", "s1b", query="x")),
            reply(tool("catalog", "s2")),
            reply(text("There are two tables.")),
            reply(tool("submit_review", "r1", verdict="revise", reasons="The catalog lists three tables.")),
            reply(text("There are three tables.")),
            reply(tool("submit_review", "r2", verdict="approve", reasons="Matches the catalog.")),
            reply(tool("submit_comparison", "j1", same=True, differences="")),
        ],
    )
    assert env.client.get("/api/admin/telemetry/shadow-runs", headers=_auth(env.admin)).status_code == 404
    _shadow_on(env, monkeypatch)
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    assert answered.json()["answer"] == "There are three tables."
    session = answered.json()["session_id"]
    assert len(requests) == 9
    assert env.peer.calls == ["catalog", "catalog"]
    messages = chat_message_repo().list_messages(session)
    assert [m.role for m in messages] == ["user", "assistant"]
    assert len(llm_usage_repo().list_for_session(session, limit=10)) == 2
    (row,) = agent_run_shadows_repo().list_for_turn(messages[-1].turn_id)
    assert (row["status"], row["arm"], row["reviewer_model"]) == (
        "completed",
        "claude-haiku-5-5+review",
        "claude-opus-5-5",
    )
    assert (row["llm_calls"], row["tool_calls"], row["write_attempts"]) == (4, 1, 2)
    assert (row["reviews"], row["revised"], row["judge_verdict"]) == (2, True, "same")
    assert [v["verdict"] for v in row["review_verdicts"]] == ["revise", "approve"]
    assert (row["real_llm_calls"], row["real_tool_calls"], row["answer"]) == (2, 1, "There are three tables.")
    assert all(call["workload"] != "agent_review" for call in llm_calls_repo().list_calls(session_id=session))
    since = datetime.now(UTC) - timedelta(hours=1)
    for purpose in ("shadow_run", "shadow_review", "shadow_judge"):
        spent = llm_calls_repo().cost_usd_since(
            workload="agent_review", purposes=[purpose], since=since, subject_id=row["id"]
        )
        assert spent > 0, purpose
    summary = env.client.get("/api/admin/telemetry/shadow-runs", headers=_auth(env.admin))
    assert summary.status_code == 200, summary.text
    (group,) = summary.json()["groups"]
    assert (group["arm"], group["reviewer_model"], group["real_model_calls"], group["runs"], group["judged"]) == (
        "claude-haiku-5-5+review",
        "claude-opus-5-5",
        "1-2",
        1,
        1,
    )
    assert (group["agree_share"], group["revised_share"]) == (1.0, 1.0)
    assert group["shadow_usd"] > 0

    import sqlalchemy as sa

    from app.chat.types import Surface
    from src.db_pg import get_engine
    from src.repositories import chat_session_repo
    from src.source_access.session_audience import mark_repository_touched

    owner = chat_session_repo().get_session(session).user_email
    parent = chat_session_repo().create_session(user_email=owner, surface=Surface.WEB, origin="session")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET delegated_from = :p, delegation_depth = 1 WHERE id = :s"),
            {"p": parent.id, "s": session},
        )
    mark_repository_touched([parent.id])
    (private,) = agent_run_shadows_repo().list_for_turn(messages[-1].turn_id)
    assert private["answer"] is None
    assert [(v["verdict"], v["reasons"]) for v in private["review_verdicts"]] == [("revise", ""), ("approve", "")]


def test_a_run_that_tried_a_write_is_never_repeated(env, monkeypatch):
    from src.repositories import agent_run_shadows_repo, chat_message_repo

    requests = install_runtime_client(
        monkeypatch,
        [reply(tool("artifact_create", "t1", title="Report", visibility="instance")), reply(text("I could not."))],
    )
    _shadow_on(env, monkeypatch)
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    assert len(requests) == 2
    turn = chat_message_repo().list_messages(answered.json()["session_id"])[-1].turn_id
    assert agent_run_shadows_repo().list_for_turn(turn) == []


def _review_always(env, agent: dict) -> None:
    routed = env.client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"llm_model_routing_enabled": True}}},
        headers=_auth(env.admin),
    )
    assert routed.status_code == 200, routed.text
    saved = env.client.put(f"/api/v1/agents/{agent['id']}", json={"run_review": "always"}, headers=_auth(env.token))
    assert saved.status_code == 200, saved.text
    assert saved.json()["effective_run_review"] == "always"


def test_a_reviewed_run_is_revised_once_and_delivers_only_the_revised_answer(env, monkeypatch):
    from src.repositories import chat_message_repo, llm_calls_repo

    requests = install_runtime_client(
        monkeypatch,
        [
            reply(tool("catalog", "t1")),
            reply(text("There are two tables.")),
            reply(tool("submit_review", "r1", verdict="revise", reasons="The catalog lists three tables.")),
            reply(text("There are three tables.")),
            reply(tool("submit_review", "r2", verdict="approve", reasons="Matches the catalog.")),
        ],
    )
    agent = _agent(env)
    refused = env.client.put(f"/api/v1/agents/{agent['id']}", json={"run_review": "always"}, headers=_auth(env.token))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "run_review_unavailable"
    _review_always(env, agent)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["answer"] == "There are three tables."
    review = body["review"]
    assert (review["status"], review["revised"], review["reviewer"]) == ("reviewed", True, "claude-opus-5-5")
    assert [v["verdict"] for v in review["verdicts"]] == ["revise", "approve"]
    assert len(requests) == 5
    (message,) = [m for m in chat_message_repo().list_messages(body["session_id"]) if m.role == "assistant"]
    assert "two tables" not in (message.content or "")
    calls = llm_calls_repo().list_calls(session_id=body["session_id"])
    assert sorted(c["purpose"] for c in calls if c["workload"] == "agent_review") == ["run_review", "run_review"]
    listed = _run(env, agent)["review"]
    assert (listed["status"], listed["verdicts"], listed["revised"]) == ("reviewed", ["revise", "approve"], True)
    assert "three tables" not in json.dumps(listed)
    routing_off = env.client.post(
        "/api/admin/server-config",
        json={"sections": {"features": {"llm_model_routing_enabled": False}}},
        headers=_auth(env.admin),
    )
    assert routing_off.status_code == 200, routing_off.text
    assert _run(env, agent)["review"] is None


def test_a_reviewer_that_cannot_answer_leaves_the_answer_delivered_unreviewed(env, monkeypatch):
    from src.agent_runs import turn_review
    from src.repositories import chat_message_repo

    install_runtime_client(monkeypatch, [reply(text("There are three tables."))])
    agent = _agent(env)
    _review_always(env, agent)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["answer"] == "There are three tables."
    assert (body["review"]["status"], body["review"]["verdicts"]) == ("failed", [])
    turn = chat_message_repo().list_messages(body["session_id"])[-1].turn_id
    assert turn_review(body["session_id"], turn)["status"] == "failed"


def test_a_revision_stopped_by_the_turn_limit_delivers_the_reviewed_draft(env, monkeypatch):
    install_runtime_client(
        monkeypatch,
        [
            reply(text("There are three tables.")),
            reply(tool("submit_review", "r1", verdict="revise", reasons="Name the tables.")),
            reply(tool("catalog", "t1")),
        ],
    )
    agent = _agent(env)
    limited = env.client.put(
        f"/api/v1/agents/{agent['id']}/execution-profile", json={"max_turns": 2}, headers=_auth(env.token)
    )
    assert limited.status_code == 200, limited.text
    _review_always(env, agent)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["answer"] == "There are three tables."
    review = body["review"]
    assert (review["status"], review["revised"], review["reason"]) == ("reviewed", False, "revision_stopped:max_turns")
