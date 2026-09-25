"""End-to-end: signed trigger → unattended agent run with its OWN credential
→ approved write tool → recorded outcome.

§I of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``
— the one test that proves §A (agent credential vault), §B (unattended tool
approvals), §C (inbound triggers) and §G (external outcomes) compose into a
working loop on a real stack:

- the Postgres compose overlay (``docker-compose.e2e.pg.yml``) — every table
  involved is Postgres-only under the A3 ratchet;
- a real chat sandbox (apps-runner sidecar + ``agnes-chat-sandbox`` image);
- the fake agent (``AGNES_RUNNER_FAKE_AGENT``) scripted with
  ``__mcp_call__:<tool>:<json>`` — the call takes the runner's real
  ApprovalGate, the manager's unattended resolution, and the real relay →
  broker → ``/api/mcp/passthrough`` → upstream path;
- ``tests/e2e/mock_github_mcp.py``, which records the ``Authorization``
  header of every call — the assertion the whole flow exists for: the
  upstream saw the AGENT's token, never the owner's.

Run (from the repo root)::

    docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox
    AGNES_E2E=1 AGNES_E2E_PG=1 AGNES_E2E_FAKE_AGENT=1 AGNES_E2E_DOCKER=1 \\
      ANTHROPIC_API_KEY=dummy \\
      .venv/bin/pytest tests/e2e/test_autonomous_agent_flow.py --timeout=1800 -v

Every token and secret below is a throwaway for this test stack.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

import pytest

from src.agent_runs import TERMINAL_STATUSES
from tests.e2e._helpers import (
    E2E_USER_EMAIL,
    E2E_USER_PASSWORD,
    AgnesClient,
    bootstrap_admin,
    docker_exec,
    skip_unless_chat_sessions_possible,
)

#: The shared (owner-side) credential registered on the source, and the
#: agent's own. The mock records whichever one each call carried.
OWNER_TOKEN = "e2e-owner-shared-token"
AGENT_TOKEN_ALL = "e2e-agent-token-all-modes"
AGENT_TOKEN_SELECTED = "e2e-agent-token-selected-modes"



def _sandbox_tool(source_name: str) -> str:
    """What the sandbox's stdio `agnes` MCP server names the tool
    (``mcp__agnes__<source_name>.<exposed_name>``) — the name the approval
    card carries and the one `app/chat/tool_approvals.py` maps back."""
    return f"mcp__agnes__{source_name}.create_pull_request"


_MOCK_URL = f"http://localhost:{os.environ.get('AGNES_E2E_MOCK_MCP_PORT', '8765')}"
_RUN_TIMEOUT_S = 300


def _skip_unless_enabled() -> None:
    if not os.environ.get("AGNES_E2E_PG"):
        pytest.skip("autonomous-agent flow needs the Postgres overlay — set AGNES_E2E_PG=1")
    if not os.environ.get("AGNES_E2E_FAKE_AGENT"):
        pytest.skip("autonomous-agent flow drives the fake agent — set AGNES_E2E_FAKE_AGENT=1")
    skip_unless_chat_sessions_possible()


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _ok(resp: tuple[int, dict], *expected: int) -> dict:
    status, body = resp
    assert status in (expected or (200,)), f"unexpected {status}: {body!r}"
    return body


def _mock_calls() -> list[dict]:
    with urllib.request.urlopen(f"{_MOCK_URL}/_calls", timeout=10) as resp:
        return json.loads(resp.read())["calls"]


def _mock_reset() -> None:
    req = urllib.request.Request(f"{_MOCK_URL}/_reset", data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=10):
        pass


def _mint_session_token(user_id: str, email: str) -> str:
    """An interactive session JWT for a non-admin user, minted inside the app
    container with the app's own signing key — the owner's routes
    (credentials, approvals, triggers) refuse PATs by design, and a password
    set by an admin is forced through a browser-only rotation."""
    code = f"from app.auth.jwt import create_access_token;print(create_access_token({user_id!r}, {email!r}))"
    proc = docker_exec(["/opt/venv/bin/python", "-c", code], timeout=60)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    return proc.stdout.decode().strip().splitlines()[-1]


def _fire(fire_url: str, secret: str, payload: dict, *, delivery_id: str, signature: str | None = None):
    body = json.dumps(payload).encode()
    ts = str(int(time.time()))
    sig = signature or "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        fire_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Agnes-Signature": sig,
            "X-Agnes-Timestamp": ts,
            "X-Agnes-Delivery": delivery_id,
            "X-Agnes-Event": "ticket.created",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw.decode("utf-8", "replace")}


def _wait_for_run(owner: AgnesClient, slug: str, run_id: str) -> dict:
    deadline = time.monotonic() + _RUN_TIMEOUT_S
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        status, body = owner.get(f"/api/v1/agents/{slug}/runs/{run_id}")
        if status == 200:
            last = body
            if body.get("status") in TERMINAL_STATUSES:
                return body
        time.sleep(2)
    raise AssertionError(f"run {run_id} never reached a terminal status; last seen: {last!r}")


def _transcript(owner: AgnesClient, session_id: str) -> str:
    """Every message of the run's session, as one string (for asserting the
    fake agent's `mcp_call …` answer when the run summary is not enough)."""
    status, body = owner.get(f"/api/chat/sessions/{session_id}/messages")
    return json.dumps(body) if status == 200 else ""


# ---------------------------------------------------------------------------
# the stack, set up once
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def world(e2e_agnes: str) -> dict:
    _skip_unless_enabled()
    admin = bootstrap_admin(e2e_agnes, email=E2E_USER_EMAIL, password=E2E_USER_PASSWORD)

    # A NON-admin owner: admin god-mode would short-circuit the very grant
    # and allow_mutating checks this flow is meant to exercise.
    suffix = uuid.uuid4().hex[:8]
    owner_email = f"owner-{suffix}@agnes.local"
    owner_row = _ok(admin.post("/api/users", {"email": owner_email, "name": "Agent Owner"}), 201)
    group = _ok(admin.post("/api/admin/groups", {"name": f"autonomous-e2e-{suffix}"}), 201)
    _ok(admin.post(f"/api/admin/groups/{group['id']}/members", {"email": owner_email}), 201)
    owner = AgnesClient(e2e_agnes, email=owner_email, token=_mint_session_token(owner_row["id"], owner_email))
    source_name = f"mockgh{suffix}"

    # (a) the mock source — bearer auth, shared scope, the OWNER-side secret.
    source = _ok(
        admin.post(
            "/api/admin/mcp-sources",
            {
                # Unique per session: a kept stack (AGNES_E2E_KEEP_STACK)
                # still holds the previous run's source.
                "name": source_name,
                "transport": "http",
                "url": "http://mock-mcp:8765/mcp",
                "auth_method": "bearer",
                "scope": "shared",
            },
        ),
        201,
    )
    _ok(admin.put(f"/api/admin/mcp-sources/{source['id']}/secret", {"value": OWNER_TOKEN}), 204)
    create_pr = _ok(
        admin.post(
            "/api/admin/mcp-tools",
            {
                "source_id": source["id"],
                "original_name": "create_pull_request",
                "exposed_name": "create_pull_request",
                "mode": "passthrough",
                "mutating": True,
                "description": "Open a pull request",
                "input_schema": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "head": {"type": "string"}, "base": {"type": "string"}},
                    "required": ["title"],
                },
            },
        ),
        201,
    )
    _ok(
        admin.post(
            f"/api/admin/mcp-tools/{create_pr['tool_id']}/grants", {"group_id": group["id"], "allow_mutating": True}
        )
    )
    return {
        "base_url": e2e_agnes,
        "admin": admin,
        "owner": owner,
        "owner_id": owner_row["id"],
        "source_id": source["id"],
        "sandbox_tool": _sandbox_tool(source_name),
        "tool_id": create_pr["tool_id"],
    }


def _make_agent(world: dict, *, name: str, all_modes: bool, agent_token: str) -> dict:
    """(b)+(c): an agent with its own credential for the source, the write
    tool approved for unattended runs, and an `agnes`-verifier trigger."""
    owner: AgnesClient = world["owner"]
    agent = _ok(owner.post("/api/v1/agents", {"name": name}), 201)
    agent_id, slug = agent["id"], agent["slug"]
    if all_modes:
        _ok(
            owner.put(
                f"/api/v1/agents/{agent_id}",
                {"plugins_mode": "all", "connections_mode": "all", "tables_mode": "all", "memory_mode": "all"},
            )
        )
    else:
        _ok(
            owner.put(
                f"/api/v1/agents/{agent_id}/scope",
                {"items": [{"item_type": "connection", "item_id": world["source_id"]}]},
            )
        )
    _ok(
        owner.put(f"/api/v1/agents/{agent_id}/credentials/mcp_source/{world['source_id']}", {"value": agent_token}),
        204,
    )
    approvals = _ok(owner.put(f"/api/v1/agents/{agent_id}/tool-approvals", {"approvals": [f"tool:{world['tool_id']}"]}))
    assert approvals["approvals"] == [f"tool:{world['tool_id']}"]

    template = f'__mcp_call__:{world["sandbox_tool"]}:{{"title": "{{{{ payload.title }}}}"}}'
    trigger = _ok(
        owner.post(
            f"/api/v1/agents/{slug}/triggers",
            {"name": f"{name}-inbound", "verifier": "agnes", "prompt_template": template},
        ),
        201,
    )
    return {"id": agent_id, "slug": slug, "trigger": trigger}


# ---------------------------------------------------------------------------
# the flow
# ---------------------------------------------------------------------------


def test_signed_trigger_runs_the_agent_under_its_own_credential(world):
    owner: AgnesClient = world["owner"]
    agent = _make_agent(world, name=f"autofix-{uuid.uuid4().hex[:6]}", all_modes=True, agent_token=AGENT_TOKEN_ALL)
    trigger = agent["trigger"]
    fire_url = f"{world['base_url']}/api/v1/triggers/{trigger['id']}/fire"
    _mock_reset()

    # (d) a correctly signed delivery → 202 with a run; the run completes and
    # the upstream saw the AGENT's token, not the owner's.
    delivery = f"dlv-{secrets.token_hex(4)}"
    status, body = _fire(fire_url, trigger["secret"], {"title": "Fix the flaky test"}, delivery_id=delivery)
    assert status == 202 and body["status"] == "accepted", body
    run = _wait_for_run(owner, agent["slug"], body["run_id"])
    assert run["status"] == "succeeded", run
    assert run["trigger_kind"] == "webhook"
    calls = _mock_calls()
    assert len(calls) == 1, calls
    assert calls[0]["tool"] == "create_pull_request"
    assert "Fix the flaky test" in calls[0]["arguments"]["title"]
    assert calls[0]["authorization"] == f"Bearer {AGENT_TOKEN_ALL}", calls[0]
    assert "mcp_call ok" in (run.get("summary") or ""), run

    # (e) a replay of the same delivery is deduplicated — no second call —
    # and a bad signature is refused.
    status, dup = _fire(fire_url, trigger["secret"], {"title": "Fix the flaky test"}, delivery_id=delivery)
    assert status == 202 and dup["status"] == "duplicate" and dup["run_id"] == body["run_id"], dup
    status, bad = _fire(fire_url, trigger["secret"], {"title": "x"}, delivery_id="dlv-bad", signature="sha256=00")
    assert status == 401, bad
    time.sleep(3)
    assert len(_mock_calls()) == 1

    # (f) without the approval the same unattended call is denied: the card
    # is answered `unattended`, the tool never reaches the upstream, and the
    # run closes `needs_attention` naming the denied tool.
    _ok(owner.put(f"/api/v1/agents/{agent['id']}/tool-approvals", {"approvals": []}))
    status, body2 = _fire(
        fire_url, trigger["secret"], {"title": "Second ticket"}, delivery_id=f"dlv-{secrets.token_hex(4)}"
    )
    assert status == 202 and body2["status"] == "accepted", body2
    run2 = _wait_for_run(owner, agent["slug"], body2["run_id"])
    assert run2["status"] == "needs_attention", run2
    assert world["sandbox_tool"] in (run2.get("attention_reason") or ""), run2
    assert len(_mock_calls()) == 1, _mock_calls()
    evidence = (run2.get("summary") or "") + _transcript(owner, run2.get("session_id") or "")
    assert "mcp_call denied" in evidence, run2

    # (g) the retrospective signal: the first run's PR merged.
    outcome = _ok(
        owner.post(
            f"/api/v1/agents/{agent['slug']}/runs/{run['id']}/outcome",
            {"result": "success", "kind": "pr_merged", "url": "https://example.com/org/repo/pull/1"},
        )
    )
    assert outcome, outcome
    detail = _ok(owner.get(f"/api/v1/agents/{agent['slug']}/runs/{run['id']}"))
    external = (detail.get("outcome") or {}).get("external_outcome") or {}
    assert external.get("kind") == "pr_merged" and external.get("result") == "success", detail


def test_a_selected_scope_agent_also_rides_its_own_credential(world):
    """The same forward from a 'selected'-scope agent — the enforced
    AgentPrincipal path (agent-session JWT), not the passthrough agent's
    owner JWT + `chat_session_id` path the test above takes."""
    owner: AgnesClient = world["owner"]
    agent = _make_agent(world, name=f"scoped-{uuid.uuid4().hex[:6]}", all_modes=False, agent_token=AGENT_TOKEN_SELECTED)
    trigger = agent["trigger"]
    _mock_reset()
    status, body = _fire(
        f"{world['base_url']}/api/v1/triggers/{trigger['id']}/fire",
        trigger["secret"],
        {"title": "Scoped ticket"},
        delivery_id=f"dlv-{secrets.token_hex(4)}",
    )
    assert status == 202 and body["status"] == "accepted", body
    run = _wait_for_run(owner, agent["slug"], body["run_id"])
    assert run["status"] == "succeeded", run
    calls = _mock_calls()
    assert [c["authorization"] for c in calls] == [f"Bearer {AGENT_TOKEN_SELECTED}"], calls


def test_the_owner_calling_directly_still_uses_the_owner_credential(world):
    """Control: no agent in the picture → the shared (owner-side) secret."""
    owner: AgnesClient = world["owner"]
    _mock_reset()
    _ok(owner.post(f"/api/mcp/passthrough/tools/{world['tool_id']}/call", {"arguments": {"title": "by hand"}}))
    assert [c["authorization"] for c in _mock_calls()] == [f"Bearer {OWNER_TOKEN}"]
