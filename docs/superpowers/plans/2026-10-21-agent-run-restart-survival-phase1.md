# Agent Run Restart Survival (Phase 0 + Phase 1) Implementation Plan

Status: deferred (2026-10-21), with its spec `docs/superpowers/specs/2026-10-20-agent-run-restart-survival-design.md`. Not started.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A job-bound agent run on the native docker runtime survives a SIGTERM, a gateway crash or a gateway handover by being suspended at a step boundary and adopted by a gateway after the restart. A tool call whose outcome is unknown is never silently repeated.

**Architecture:** A drain controller runs before uvicorn's own shutdown. It signals job-bound turns, and each runner parks at a step boundary behind two gates (the broker relay for LLM calls, `PreToolUse` for tools). The gateway writes `suspended` to the durable binding and pauses the sandbox. After the restart, a gateway claims the binding under `generation + 1`. It adopts the live sandbox through generation-fenced apps-runner commands, rotates the tickets (which now carry the generation), replays the retained frames, and opens the gates. When there is no way to continue, the fallback first confirms the runner is gone and then resolves the job exactly as today, with new copy.

**Tech Stack:** Python 3.12, FastAPI/uvicorn 0.44, Postgres (Alembic), Claude Agent SDK in the sandbox, apps-runner sidecar (Docker API), TLA+ (TLC).

**Spec:** `docs/superpowers/specs/2026-10-20-agent-run-restart-survival-design.md` (decisions D1–D7 accepted 2026-10-21). Model: `formal/agent_job/AgentRunRestart.tla`.

## Global Constraints

- Everything is behind the new switch `agent_run_restart_survival` (default `False`, `effect="live"`). With the switch off, every code path behaves exactly as today.
- The switch can be saved only when every gateway reports `restart_protocol >= 1` (Task 2).
- Run-drain window: 30 s from SIGTERM (D1). The worker handler drain starts at SIGTERM, with its existing cap of 45 s. The lifespan teardown is bounded by an enclosing timeout. Everything fits inside `stop_grace_period: 60s`.
- Maximum suspension age: 1800 s in total across all of a run's suspensions (D6). The `PreToolUse` matcher timeout is above it: 1800 + 120 s.
- Resume budget: 2 resumes without a completed step, then the fallback.
- Scope is `chat_provider=docker` only. kai-agent runs get the fallback copy (D3).
- Unkeyed unknown call: report it and block that tool for the rest of the run (D4). Keyed (wallet) unknown call: the tool wrapper replays it with the same key.
- Fallback copy, verbatim: "Interrupted by a server update before it finished. Some steps may already have run, for example a purchase or a sent message. Check them before you run this agent again."
- Copy for an unknown tool result, verbatim: "Interrupted by a server update. This call may or may not have taken effect. It cannot be repeated in this run. Check with a read-only call, or tell the user."
- Repository rules:
  - No comments in code.
  - App state is PG-only: an Alembic revision only, no `src/db.py` step.
  - No new environment variable; the constants above live in code.
  - Tests are the exception: each new test names its CLAUDE.md exception in the PR description.
  - Do not run tests locally (Petr's rule). Verify with CI's impacted lane, or with the `agnes-remote-test` skill.
- No PR is opened without Petr's go.

## Review Focus

1. **A second SIGTERM during the drain.** The run drain must end at once, and every unparked turn takes the deadline path. Test in Task 3.
2. **A sandbox that answers `parked` after the gateway already gave up at the deadline.** The late frame must not reopen anything, and the suspend write is fenced. Test in Task 6.
3. **A delayed apps-runner `up` or `rm` from a superseded gateway.** It is refused with 409 and the successor's container survives. Test in Task 5.
4. **A wallet call whose reply is lost while the container is paused.** After the gates open, the wrapper replays it with the same key and the purchase happens once. Test in Task 7.
5. **A suspended run whose cancel arrives before any gateway is up.** It is never resumed and becomes `cancelled` only after the runner is gone. Test in Task 8.

---

## Phase 0 — Spike (no product code)

### Task 0: Answer the open runtime questions

**Files:**
- Create: `docs/superpowers/specs/2026-10-20-agent-run-restart-survival-design.md`, a "Spike results (phase 0)" section appended at the end
- Scratch scripts live in the session scratchpad, never in the repo

- [ ] **Step 1: S1, the hook after unpause.**
  - In the sandbox image, run the SDK with a `PreToolUse` hook that awaits an `asyncio.Event`, with matcher timeout T = 60 s.
  - Trigger a tool call, `docker pause` for 90 s, then `docker unpause`.
  - Record whether the tool runs before the event is set.
  - Expected: it runs (the matcher timeout fires on wall-clock time). That confirms the D6 sizing rule. If it does not run, record it, and the rule still stands.
- [ ] **Step 2: S2, survival across an apps-runner recreate.**
  - On a local compose stack with `chat_provider=docker`, pause a sandbox through `POST /sandboxes/{name}/pause`.
  - Run `docker compose up -d --force-recreate apps-runner`.
  - Then `GET /sandboxes/{name}/status` and `POST /{name}/resume`.
  - Expected: status `paused`, the resume succeeds, and the runner pid is unchanged.
- [ ] **Step 3: S3, `tool_use_id` in an in-process SDK MCP tool handler.**
  - Check whether a `@tool` handler in `app/chat/runner.py` can learn the `tool_use_id` of the call it serves. Look at the `PreToolUse` hook input, then at the handler context.
  - Record the mechanism. If it is unavailable, record the fallback the runner uses: the key is `sha256(run_id + ":" + tool name + ":" + args_sha256 + ":" + per-run ordinal)`.
- [ ] **Step 4: S4, where sandbox broker traffic lands in a role split.**
  - Read `docker-compose.mtier.yml` and the Caddyfile.
  - Record which service receives `/api/broker/*` from a sandbox. That decides which processes' drains must wait for broker streams (Task 3).
- [ ] **Step 5: S5, the kai-agent engine requirement.**
  - Draft the requirement for the engine team: park a turn at a step boundary on request; reattach to or poll a turn by id; do not abort on a retryable 503 from the broker.
  - Show the draft to Petr before filing it in `keboola/ui`. Filing is outward-facing.
- [ ] **Step 6: Commit the spike results.**

```bash
git add docs/superpowers/specs/2026-10-20-agent-run-restart-survival-design.md
git commit -m "Record phase 0 spike results for agent run restart survival"
```

If S1, S2 or S3 contradicts the spec, stop and report to Petr before Phase 1.

---

## Phase 1

### Task 1: Durable `suspended` state and the resume repository API

**Files:**
- Create: `migrations/versions/0372_agent_run_suspension.py` (`revision = "0372_agent_run_suspension"`, `down_revision = "0371_llm_calls_personal_opaque"`; renumber if `main` moved)
- Modify: `src/repositories/agent_job_protocol_pg.py` (constants near :38, new methods after `renew` :472, `_decide` :938, `list_expired` :984, `request_run_cancel` :869)
- Test: `tests/db_pg/test_agent_job_protocol_pg.py`

**Interfaces:**
- Produces:
  - Constants: `SUSPENDED = "suspended"`, `MAX_RESUMES_WITHOUT_PROGRESS = 2`, `MAX_SUSPENSION_S = 1800`
  - Reasons: `REASON_SERVER_UPDATE = "server_update"`, `REASON_SERVER_CRASH = "server_crash"`, `REASON_SUSPENSION_EXPIRED = "suspension_expired"`
  - `@dataclass(frozen=True) class ResumeClaim: job_id: str; run_id: str; chat_id: str; turn_id: str; generation: int; resume_handle: dict[str, Any]; progress_seq: int; decision: Literal["adopt", "fallback"]; reason: str | None`
  - `suspend(self, job_id: str, generation: int, owner_gateway: str, *, resume_handle: dict[str, Any], progress_seq: int, reason: str) -> bool`
  - `claim_resumable(self, owner_gateway: str, binding_lease_s: int, *, limit: int) -> list[ResumeClaim]`
  - `record_progress(self, job_id: str, generation: int, progress_seq: int) -> bool`
  - `is_current(self, job_id: str, generation: int) -> bool`
  - `resumable(self, job_id: str) -> bool`

- [ ] **Step 1: Write the failing tests** (exception 3: concurrency and atomicity of a fenced CAS; exception 4 does not apply, because the repo is PG-only)

```python
def test_suspend_is_fenced_on_generation(protocol_repo, running_binding):
    assert protocol_repo.suspend(running_binding.job_id, running_binding.generation - 1, "gw-a",
                                 resume_handle={}, progress_seq=0, reason="server_update") is False
    assert protocol_repo.suspend(running_binding.job_id, running_binding.generation, "gw-a",
                                 resume_handle={"sandbox_id": "s1"}, progress_seq=7, reason="server_update") is True
    row = protocol_repo.get_binding(running_binding.job_id)
    assert (row["state"], row["owner_gateway"], row["progress_seq"]) == ("suspended", None, 7)

def test_claim_resumable_bumps_generation_and_spends_budget(protocol_repo, suspended_binding):
    [claim] = protocol_repo.claim_resumable("gw-b", 180, limit=10)
    assert claim.decision == "adopt" and claim.generation == suspended_binding.generation + 1
    assert protocol_repo.get_binding(claim.job_id)["resumes_without_progress"] == 1
    assert protocol_repo.claim_resumable("gw-c", 180, limit=10) == []

def test_claim_resumable_falls_back_past_budget_or_age(protocol_repo, suspended_binding_factory):
    spent = suspended_binding_factory(resumes_without_progress=2)
    old = suspended_binding_factory(suspended_seconds_total=1801)
    claims = {c.job_id: c for c in protocol_repo.claim_resumable("gw-b", 180, limit=10)}
    assert claims[spent.job_id].decision == "fallback" and claims[old.job_id].reason == "suspension_expired"

def test_progress_resets_budget_and_cancel_blocks_resume(protocol_repo, suspended_binding_factory):
    b = suspended_binding_factory(resumes_without_progress=1)
    [c] = protocol_repo.claim_resumable("gw-b", 180, limit=10)
    assert protocol_repo.record_progress(b.job_id, c.generation, 12) is True
    assert protocol_repo.get_binding(b.job_id)["resumes_without_progress"] == 0
    cancelled = suspended_binding_factory()
    protocol_repo.request_run_cancel(cancelled.run_id)
    assert all(x.job_id != cancelled.job_id for x in protocol_repo.claim_resumable("gw-c", 180, limit=10))
```

- [ ] **Step 2: Write the migration.**
  - Replace `ck_agent_job_bindings_state` with `state IN ('not_started','dispatching','running','suspended','terminal')`.
  - Add columns to `agent_job_bindings`: `resume_handle JSONB NOT NULL DEFAULT '{}'`, `suspended_at TIMESTAMPTZ NULL`, `suspended_seconds_total INTEGER NOT NULL DEFAULT 0`, `resumes_without_progress INTEGER NOT NULL DEFAULT 0`, `progress_seq BIGINT NOT NULL DEFAULT 0`, `suspend_reason TEXT NULL`, `cancel_requested_at TIMESTAMPTZ NULL`.
  - Add a partial index `ix_agent_job_bindings_suspended` on `(state, suspended_at) WHERE state = 'suspended'`.
  - Add `run_id TEXT NULL` and `generation INTEGER NULL` to `chat_broker_tickets`. Task 6 uses them.
  - The downgrade drops the columns and the index and restores the check.
- [ ] **Step 3: Implement the repository methods.**
  - `suspend` is a single fenced `UPDATE … WHERE job_id = :j AND generation = :g AND state = 'running'`. It sets owner NULL, the lease NULL, `suspended_at = now()`, the handle, `progress_seq` and the reason.
  - `claim_resumable` takes rows with `FOR UPDATE SKIP LOCKED` in one transaction. A row qualifies when it is `state = 'suspended'`, or `state = 'running'` with an expired `owner_lease_expires_at`. A row with `cancel_requested_at` set is claimed too, with the decision `cancel`: the claim takes the new generation but never reopens or adopts the runner. For every other row:
    - add `now() - suspended_at` to `suspended_seconds_total`;
    - choose `fallback` when `resumes_without_progress >= 2` or `suspended_seconds_total > 1800`, otherwise `adopt` (incrementing the budget);
    - set `generation + 1`, `state = 'running'`, `owner_gateway`, and the lease.
    - A fallback claim keeps `running` under the new generation so the claimer owns the cleanup.
  - `record_progress` is fenced on the generation.
  - `request_run_cancel` also sets `cancel_requested_at` on a non-terminal binding.
  - `list_expired` (:984) skips `running` rows with an expired owner lease while `switch_value("agent_run_restart_survival")` is true and `resumable(job_id)`.
  - `_decide` is unchanged.
- [ ] **Step 4: Verify in CI** that `tests/db_pg/test_agent_job_protocol_pg.py` passes (impacted lane), or run it through `agnes-remote-test`.
- [ ] **Step 5: Commit**

```bash
git add migrations/versions/0372_agent_run_suspension.py src/repositories/agent_job_protocol_pg.py tests/db_pg/test_agent_job_protocol_pg.py
git commit -m "Add suspended state and fenced resume claims to agent job bindings"
```

### Task 2: The switch and the protocol gate

**Files:**
- Modify: `app/switches.py` (declaration next to `agent_job_durable_runs`, just above :1483)
- Modify: `app/chat/routing.py` (gateway heartbeat payload) and the server-config save path in `app/api/admin.py` (the switch save handler)
- Test: `tests/test_switches.py` (extend the owning test)

**Interfaces:**
- Produces:
  - `Switch(name="agent_run_restart_survival", config_keys=("features", "agent_run_restart_survival"), env_var="", kind="bool", default=False, effect="live", category="operations", editable=True, description=...)`
  - `RESTART_PROTOCOL_VERSION = 1` in `app/chat/routing.py`
  - `def gateways_without_restart_protocol() -> list[str]`

- [ ] **Step 1: Write the failing test** (basic coverage: one refusal)

```python
def test_restart_survival_switch_refused_while_a_gateway_lacks_protocol(admin_client, stale_gateway_heartbeat):
    r = admin_client.put("/api/admin/switches/agent_run_restart_survival", json={"value": True})
    assert r.status_code == 409 and r.json()["error"] == "gateway_protocol_outdated"
```

- [ ] **Step 2: Implement.**
  - Gateways publish `restart_protocol: 1` with their routing heartbeat.
  - Saving `True` is refused with 409 `gateway_protocol_outdated` while `gateways_without_restart_protocol()` is non-empty.
  - The description copy says what the switch does and that it applies to `chat_provider=docker` only.
- [ ] **Step 3: Verify in CI. Step 4: Commit** `"Add the agent_run_restart_survival switch, gated on gateway protocol"`.

### Task 3: The drain controller and the entry point

**Files:**
- Create: `app/serve.py`, `app/restart_drain.py`
- Modify:
  - `Dockerfile:217,261`, `docker-compose.yml:10,244`, `docker-compose.test.yml:4`: run `python -m app.serve --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'`
  - `docker-compose.dev.yml:6` keeps `uvicorn --reload`
- Modify:
  - `app/api/health_probes.py`: add `begin_draining()`; `readyz` returns 503 while draining
  - `app/worker/runtime.py`: add `begin_worker_drain()`, checked by `_lane_slot` (:908) before each claim
  - `app/api/broker.py`: count active streams around the `StreamingResponse` passthrough (:2302)
  - `app/main.py`: wrap the lifespan teardown after `yield` (:2798) in `asyncio.timeout(drain_budget_s())`
- Test: `tests/test_restart_drain.py`

**Interfaces:**
- Consumes: `ChatManager.drain_bound_turns(deadline: float) -> None` (Task 6). It is called only when the switch is on and the manager exists.
- Produces:
  - `class AgnesServer(uvicorn.Server)`, overriding `async def shutdown(self, sockets=None) -> None` and `def handle_exit(self, sig, frame) -> None`
  - `RUN_DRAIN_S = 30.0`
  - `async def run_restart_drain(deadline: float, stop: asyncio.Event) -> None`
  - `def active_broker_streams() -> int`
  - `def begin_draining() -> None`
  - `def begin_worker_drain() -> None`

- [ ] **Step 1: Write the failing tests** (exception 1: replays the 2026-10-20 incident; exception 3: concurrency)

```python
async def test_in_flight_stream_finishes_during_restart_drain(streaming_app_server):
    server, client = streaming_app_server
    stream = asyncio.create_task(client.get_stream("/slow-stream", chunks=5, interval_s=0.2))
    await asyncio.sleep(0.1)
    await server.shutdown()
    assert (await stream).chunks == 5

async def test_second_sigterm_ends_run_drain_immediately(streaming_app_server):
    server, client = streaming_app_server
    asyncio.create_task(client.get_stream("/slow-stream", chunks=1000, interval_s=0.2))
    server.handle_exit(signal.SIGTERM, None)
    started = asyncio.get_running_loop().time()
    server.handle_exit(signal.SIGTERM, None)
    await server.shutdown()
    assert asyncio.get_running_loop().time() - started < RUN_DRAIN_S
```

The fixture runs `AgnesServer` in-process on an ephemeral port, serving a minimal Starlette app with a `StreamingResponse` route counted by `active_broker_streams`. It must not use `create_app()` and must not start a subprocess.

- [ ] **Step 2: Implement `AgnesServer.shutdown`.**
  - Compute `deadline = SIGTERM time + RUN_DRAIN_S`.
  - Call `begin_draining()` and `begin_worker_drain()`.
  - `await run_restart_drain(deadline, self._drain_stop)`.
  - Set `self.config.timeout_graceful_shutdown = max(1.0, 45.0 - elapsed)`.
  - `await super().shutdown(sockets)`.
- [ ] **Step 3: Implement `handle_exit`.** It records the SIGTERM time on the first call and sets `_drain_stop` on the second SIGTERM. It then delegates to `super()`.
- [ ] **Step 4: Implement `run_restart_drain`.** Run these concurrently until the deadline or until `stop` is set: `ChatManager.drain_bound_turns(deadline)` (when the switch is on), and a wait until `active_broker_streams() == 0`.
- [ ] **Step 5: Verify in CI. Step 6: Commit** `"Drain agent turns and broker streams before uvicorn shuts down"`.

### Task 4: Runner gates, parking and frame retention

**Files:**
- Create: `app/chat/drain_gate.py` (runs inside the sandbox; imported by `runner.py` and `relay.py`)
- Modify:
  - `app/chat/runner.py`:
    - `_dispatch_frame` :3147: handle `drain`, `resume` and `replay` like `ticket_push`, never enqueued
    - `_build_pretool_matchers` :1725: gate await; blocked tools denied; matcher timeout = `MAX_SUSPENSION_S + 120`
    - every stdout frame gets `rseq`
  - `app/chat/relay.py` `_forward` :279: `await gate.admit("llm")` before forwarding an LLM path
- Test: `tests/test_runner_drain_gate.py`

**Interfaces:**
- Produces:
  - `class DrainGate` with these members:
    - `async def admit(self, kind: Literal["llm", "tool", "subagent"]) -> AsyncContextManager[None]`
    - `def close(self, generation: int) -> None`
    - `def open(self, generation: int) -> None`
    - `async def wait_quiescent(self) -> None`
    - `outstanding: int`
    - `generation: int`
  - `class FrameRetainer` with:
    - `append(frame: dict) -> int` (returns `rseq`)
    - `ack(rseq: int) -> None`
    - `after(rseq: int) -> list[dict]`
  - The runner keeps every frame of the current turn and clears it at the end of the turn.
  - Control frames in (stdin):
    - `{"type": "drain", "generation": int}`
    - `{"type": "resume", "generation": int, "blocked_tools": list[str]}`
    - `{"type": "replay", "from_rseq": int}`
  - Frame out: `{"type": "parked", "generation": int, "last_rseq": int}`
  - Control frames carrying a generation lower than `gate.generation` are ignored.

- [ ] **Step 1: Write the failing tests** (exception 3: concurrency)

```python
async def test_gate_holds_new_operations_and_parks_when_quiescent():
    gate = DrainGate()
    async with await gate.admit("llm"):
        gate.close(generation=1)
        waiter = asyncio.create_task(gate.wait_quiescent())
        held = asyncio.create_task(_enter(gate, "tool"))
        await asyncio.sleep(0)
        assert not waiter.done() and not held.done()
    await waiter
    assert not held.done() and gate.outstanding == 0
    gate.open(generation=2)
    await held

async def test_stale_resume_frame_is_ignored():
    gate = DrainGate(); gate.close(generation=3); gate.open(generation=2)
    assert gate.is_closed

def test_retainer_replays_after_ack():
    r = FrameRetainer(); [r.append({"n": i}) for i in range(5)]; r.ack(2)
    assert [f["n"] for f in r.after(2)] == [2, 3, 4]

def test_replay_starts_at_first_uncommitted_frame():
    r = FrameRetainer(); [r.append({"n": i}) for i in range(9)]
    progress_seq = 7
    assert [f["n"] for f in r.after(progress_seq + 1)] == [8]
```

- [ ] **Step 2: Implement `DrainGate` and `FrameRetainer`.** An `asyncio.Event` for open and a counter guarded by one lock. `admit` re-checks the gate after taking the lock, so closing the gate is atomic with reading the outstanding count.
- [ ] **Step 3: Wire the gate into the runner.**
  - `drain` closes the gate, awaits `wait_quiescent`, kills the background shell children started by tools, then emits `parked` with the last `rseq`.
  - `resume` adds `blocked_tools` to the hook's deny set and opens the gate.
  - The hook denies a blocked tool with the verbatim unknown-call copy.
- [ ] **Step 4: Verify in CI. Step 5: Commit** `"Park sandbox runners at a step boundary behind drain gates"`.

### Task 5: Generation-fenced apps-runner lifecycle and eviction pinning

**Files:**
- Modify:
  - `services/apps_runner/sandbox_api.py`: `sandbox_up` :265, `sandbox_pause` :353, `sandbox_resume` :361, `sandbox_rm` :369; a per-name lock; label `GENERATION_LABEL = "agnes.generation"` next to :59
  - `app/chat/docker_provider.py`: `pause` :668, `resume` :678 and `destroy` :714 take `generation: int`
  - `app/chat/manager.py` `_evict_paused_sandbox` :11328: skip a sandbox whose chat has a `suspended` binding younger than `MAX_SUSPENSION_S`
- Test: `tests/test_apps_runner_sandboxes.py` (extend)

**Interfaces:**
- Produces:
  - Each of `/up`, `/pause`, `/resume` and `/rm` accepts `"generation": int` in the body. It answers 409 `{"error": "stale_generation"}` when the sandbox's recorded generation is higher.
  - The generation is kept in a durable per-sandbox record in apps-runner's state on the shared disk, not in a container label: Docker labels cannot change after the container is created, and adoption keeps the same container. `/resume` advances the record atomically under the per-name lock. The record outlives `/rm`, so a delayed older command against a recreated sandbox of the same name is still refused.
  - A request without a generation is not fenced at all: it neither reads nor advances the record. Today's callers (interactive turns, and every path while the switch is off) send none, so a chat whose job reached generation 2 still starts ordinary turns under the same sandbox name after the job ends. Only job-bound paths send a generation, and only those are refused as stale.

- [ ] **Step 1: Write the failing test** (exception 2: an adversarial property)

```python
def test_stale_generation_cannot_replace_or_remove_successor(sandbox_client, running_sandbox):
    sandbox_client.post(f"/sandboxes/{running_sandbox}/resume", json={"generation": 5})
    assert sandbox_client.post(f"/sandboxes/{running_sandbox}/up", json={"spec": SPEC, "generation": 4}).status_code == 409
    assert sandbox_client.post(f"/sandboxes/{running_sandbox}/rm", json={"generation": 4}).status_code == 409
    assert sandbox_client.get(f"/sandboxes/{running_sandbox}/status").json()["state"] == "running"

def test_unversioned_call_is_not_fenced_after_a_job(sandbox_client, running_sandbox):
    sandbox_client.post(f"/sandboxes/{running_sandbox}/resume", json={"generation": 2})
    sandbox_client.post(f"/sandboxes/{running_sandbox}/rm", json={"generation": 2})
    assert sandbox_client.post(f"/sandboxes/{running_sandbox}/up", json={"spec": SPEC}).status_code == 200
```

- [ ] **Step 2: Implement** the per-sandbox generation record and its check under the per-name lock, its atomic advance on resume, and the generation passed through the provider. Containers are never relabelled.
- [ ] **Step 3: Verify in CI. Step 4: Commit** `"Fence apps-runner sandbox lifecycle commands on the run generation"`.

### Task 6: Gateway drain, suspend, adoption and arbitration

**Files:**
- Modify `app/chat/manager.py`:
  - new `drain_bound_turns`
  - `_drain_one_on_shutdown` :3818: skip a session already suspended, and skip `shutdown_recover` for job-bound turns when the switch is on
  - `_pause_live` :5089 / `_interrupt_bound_turns` :2773: interrupt only when `resumable(job_id)` is false
  - `_rebind_jobs_for_takeover` :2864 / `_takeover_foreign_session` :5690: adopt instead of destroy for a resumable turn
  - new `resume_suspended_runs`, called once after init and on each `_idle_reaper_loop` tick (:11394)
  - `_push_ticket_frame` :6481: mint with the run generation
- Modify:
  - `src/repositories/ticket_pg.py`: `mint(session_id, scope, ttl_seconds=3600, *, run_id: str | None = None, generation: int | None = None)`
  - `app/api/broker.py` `require_broker_ticket` :550: return `run_id` and `generation`
- Test: `tests/test_chat_manager.py` (extend next to `test_shutdown_pauses_active_sessions` :3050)

**Interfaces:**
- Consumes: Task 1 (`suspend`, `claim_resumable`, `record_progress`, `is_current`, `resumable`), Task 4's control frames, Task 5's fenced provider calls.
- Produces:
  - `async def drain_bound_turns(self, deadline: float) -> None`
  - `async def resume_suspended_runs(self) -> int`
  - `async def _adopt(self, claim: ResumeClaim) -> bool`
  - `async def _fallback(self, claim: ResumeClaim) -> None`

- [ ] **Step 1: Write the failing tests** (basic coverage: main case, one refusal, one boundary)

```python
async def test_drain_suspends_job_bound_turn_instead_of_interrupting(manager_with_bound_turn, protocol_repo):
    await manager_with_bound_turn.drain_bound_turns(deadline=_now() + 5)
    row = protocol_repo.get_binding(manager_with_bound_turn.job_id)
    assert row["state"] == "suspended" and row["suspend_reason"] == "server_update"
    assert protocol_repo.outcome_kind(manager_with_bound_turn.job_id) is None

async def test_late_parked_frame_after_deadline_does_not_resuspend(manager_with_bound_turn, protocol_repo):
    await manager_with_bound_turn.drain_bound_turns(deadline=_now())
    gen = protocol_repo.get_binding(manager_with_bound_turn.job_id)["generation"]
    await manager_with_bound_turn.feed_frame({"type": "parked", "generation": gen - 1, "last_rseq": 9})
    assert protocol_repo.get_binding(manager_with_bound_turn.job_id)["progress_seq"] != 9

async def test_fallback_kills_runner_before_resolving(manager_after_restart, protocol_repo, sandbox_api):
    protocol_repo.force_budget_spent(manager_after_restart.job_id)
    await manager_after_restart.resume_suspended_runs()
    assert sandbox_api.removed_before_resolve(manager_after_restart.sandbox_id)
    assert protocol_repo.job_status(manager_after_restart.job_id) == ("failed", "outcome_unknown")
```

`sandbox_api` is the real apps-runner app over a test Docker double at its HTTP boundary, as in `tests/test_apps_runner_sandboxes.py`. It is not a mock of `ChatManager`.

- [ ] **Step 2: Implement `drain_bound_turns`.** For each live session with a job-bound turn in flight:
  1. send `drain {generation}` and await `parked` until the deadline;
  2. persist the partial turn buffer as today's interrupted-message snapshot (not shown to the user);
  3. call `suspend(job_id, generation, gateway_id, resume_handle={sandbox_id, runner_pid, relay_protocol_version}, progress_seq=last_rseq or the last persisted rseq, reason="server_update")`;
  4. call `provider.pause(handle, generation=…)`, detach, and release the routing lease;
  5. mark the session suspended so `shutdown()` skips it.

  At the deadline without `parked`, the same steps run without waiting. The tool call in flight becomes unknown later, through Task 7's wrapper.
- [ ] **Step 3: Implement `resume_suspended_runs`.** Skip it while `_shutting_down` is set, while the switch is off, or when the provider is not docker. For each claim:
  - **adopt:**
    1. `provider.resume(..., generation=claim.generation)`, with the gates still closed;
    2. revoke the old tickets, then mint new ones with `run_id` and `generation` and push them;
    3. send `replay {from_rseq: claim.progress_seq + 1}` and re-pump the replayed frames into the turn. `from_rseq` is the first uncommitted frame and is inclusive: the runner answers with `after(from_rseq)`, whose cursor is inclusive too (see `test_replay_starts_at_first_uncommitted_frame`);
    4. send `resume {generation, blocked_tools}`;
    5. re-install the bound-turn completion seam.
  - **fallback:**
    1. `provider.destroy(..., generation=claim.generation)` and confirm with `GET /status` answering 200 with `container: "absent"`. Retry only an inconclusive or failed status request;
    2. then `resolve(job_id, generation=claim.generation)` with `run_fields` carrying `end_detail.reason` = `claim.reason` (or `server_update`).
  - **cancel:** the fallback's step 1 (destroy, fenced, then confirm `container: "absent"`), then finalize the job `cancelled`. Nothing is resumed.
  - An adopt that fails with `stale_generation` stops. A different error falls through to fallback on the next tick; it does not count as proof the runner died.
- [ ] **Step 4: Implement `record_progress`.** Call it whenever a step result frame for a bound turn is persisted.
- [ ] **Step 5: Implement arbitration.**
  - `_interrupt_bound_turns`, `rebind_chat` (`interrupt_turns=not resumable`) and the `shutdown_recover` skip all read `resumable(job_id)` first.
  - A settled outcome always wins (`_decide` unchanged).
- [ ] **Step 6: Verify in CI. Step 7: Commit** `"Suspend job-bound turns on drain and adopt them after restart"`.

### Task 7: Unknown tool calls, deterministic keys and the generation fence on mutations

**Files:**
- Modify `app/chat/runner.py`:
  - `_wallet_request` :2653, `_paid_fetch` :2750, `_buy_access` :2815: the default key; a transport error after send becomes unknown; keyed replay after the gate reopens
  - the agent-posting tool wrapper: the same treatment
  - unknown unkeyed calls are added to the hook deny set
- Modify the wallet purchase API and `app/chat/agent_posting.py` `post_to_agent_thread` :135: refuse 409 `stale_generation` when the ticket's `(run_id, generation)` is not current (`is_current`)
- Test: `tests/test_runner_wallet_tools.py` (extend), `tests/db_pg/test_wallet_access_spender_idempotency_pg.py` (extend for the 409)

**Interfaces:**
- Consumes: S3's `tool_use_id` mechanism (Task 0), `DrainGate` (Task 4), the ticket generation (Task 6).
- Produces:
  - `def default_idempotency_key(run_id: str, tool_use_id: str) -> str`, returning `sha256(f"{run_id}:{tool_use_id}").hexdigest()`
  - `class CallOutcomeUnknown(Exception)`

- [ ] **Step 1: Write the failing tests.** Exception 2 (adversarial) covers the replay and the block; exception 1 covers the double-purchase path the spec found.

```python
async def test_lost_wallet_reply_is_replayed_with_same_key_after_resume(wallet_server, runner_tools):
    wallet_server.drop_next_reply()
    task = asyncio.create_task(runner_tools.paid_fetch({"url": URL}))
    await wallet_server.request_landed()
    runner_tools.gate.close(1); runner_tools.gate.open(2)
    result = await task
    assert wallet_server.purchase_count() == 1 and result["idempotency_key"] == default_idempotency_key(RUN, TOOL_USE)

async def test_lost_unkeyed_reply_reports_unknown_and_blocks_tool(posting_server, runner_tools):
    posting_server.drop_next_reply()
    result = await runner_tools.post_message({"text": "hi"})
    assert result["is_error"] is True
    assert "post_message" in runner_tools.gate.blocked_tools

def test_stale_generation_mutation_refused(wallet_client, ticket_for_generation):
    r = wallet_client.post(PURCHASE_PATH, headers=ticket_for_generation(1), json=PURCHASE)
    assert r.status_code == 409 and r.json()["error"] == "stale_generation"
```

`wallet_server` and `posting_server` are the real Agnes endpoints behind a transport that can drop a reply after the request lands. `PURCHASE_PATH` is the purchase route in `app/api/wallet_purchases.py` (the handler that requires the key at :57).

- [ ] **Step 2: Implement the wrappers.**
  - A transport error after the request left raises `CallOutcomeUnknown`.
  - A keyed call awaits `gate.admit("tool")` and re-issues the identical request (same key, payload and URL).
  - An unkeyed call returns the verbatim unknown copy and adds the tool name to the deny set.
  - An auth error before the send stays an ordinary error.
- [ ] **Step 3: Implement the server-side fence** in the wallet and posting handlers.
- [ ] **Step 4: Verify in CI. Step 5: Commit** `"Never repeat an unknown tool call: keyed replay, unkeyed block, fenced mutations"`.

### Task 8: Fallback copy, run sub-state, cancellation and docs

**Files:**
- Modify:
  - `src/agent_runs.py` `public_end_detail` :531: pass through `reason`
  - `app/api/agent_runtime.py`: `_serialize_run` :1544, `AgentRunOut` :1729 (new field `progress_detail: Literal["suspended", "cancelling"] | None`), `AgentRunEndDetailOut` :1712 (new field `reason: str | None`)
- Modify the cancel path (`request_run_cancel` :869 callers): a suspended run goes to "cancelling". The gateway's resume tick destroys the runner (fenced), confirms it is gone, then finalizes `cancelled`.
- Modify `app/user_docs/agents.md`: a new section "When the server restarts during a run", after the runs section near :622
- Create: `changelog.d/agent-run-restart-survival.md`
- Modify:
  - `GLOSSARY.md`: the term **Suspended run**, via the `agnes-domain-language` skill
  - `docs/c4/MODEL.md` (element `appsRunner` :2799: the generation-fenced lifecycle; element `gwChatManager` :1883: the drain and resume) plus `python3 scripts/c4.py generate`
  - `docs/api-reference.md`: the two new fields
- Test: `tests/test_agent_runtime_api.py`, or the owning API test of `_serialize_run`

**Interfaces:**
- Consumes: Task 1's `REASON_*` constants and `cancel_requested_at`; Task 6's fallback path.

- [ ] **Step 1: Write the failing test** (basic coverage: main case)

```python
def test_interrupted_run_reports_server_update_reason(client, run_failed_by_fallback):
    body = client.get(f"/api/v1/agents/runs/{run_failed_by_fallback}").json()
    assert body["error_code"] == "outcome_unknown" and body["end_detail"]["reason"] == "server_update"

def test_suspended_run_shows_progress_detail_and_cancelling(client, suspended_run):
    assert client.get(f"/api/v1/agents/runs/{suspended_run}").json()["progress_detail"] == "suspended"
    client.post(f"/api/v1/agents/runs/{suspended_run}/cancel")
    assert client.get(f"/api/v1/agents/runs/{suspended_run}").json()["progress_detail"] == "cancelling"
```

- [ ] **Step 2: Implement** the fields, the cancel flow and the copy. The run page and the webhook show the fallback copy verbatim when `reason` is one of the three values.
- [ ] **Step 3: Write the docs.**
  - The user-doc page: what "paused for a server update" means, what the fallback copy means, and why a purchase is never repeated.
  - The changelog fragment, under `### Added`.
  - The glossary entry and the C4 updates.
- [ ] **Step 4: Run** `python3 scripts/verify_syncmap.py` (expected: `0 blocking`) and `python3 scripts/c4.py generate`.
- [ ] **Step 5: Verify in CI. Step 6: Commit** `"Show suspended and interrupted agent runs honestly; cancel a suspended run safely"`.

### Task 9: Model-to-code mapping and acceptance on dev

**Files:**
- Modify: the header of `formal/agent_job/AgentRunRestart.tla`, replacing design-section names with `file:function` for every action now in code
- Modify: `.github/workflows/formal-models.yml`: add `app/restart_drain.py`, `app/serve.py`, `app/chat/drain_gate.py`, `services/apps_runner/sandbox_api.py` to `paths`

- [ ] **Step 1: Update the header mapping.** Run `FORMAL_SLOW=1 formal/run_tlc.sh formal/agent_job/AgentRunRestart__base__slow.cfg formal/agent_job/AgentRunRestart__liveness__slow.cfg` (TLC is not pytest; it is allowed locally). Expected: both `PASS`.
- [ ] **Step 2: Acceptance on dev.** This needs Petr's go and a release on dev with the switch on and `chat_provider=docker`. Record evidence with `verify-agnes-app` for each scenario:
  - `agnes-auto-upgrade` during a scheduled run that makes a wallet purchase: the run completes and the purchase happens once;
  - a forced deadline mid-purchase: replayed with its key;
  - a forced deadline mid-command: reported and blocked;
  - `docker kill` of the app container: the runner is adopted;
  - the whole shutdown finishes in under 60 s (`docker events` timestamps).
- [ ] **Step 3: Commit** `"Map the restart-survival model to code"` and report to Petr. Opening the PR waits for his go.

---

## Not in this plan

- Phase 2 (D2): docker level 2, resuming from the SDK `.jsonl` on the workspace volume. Its own plan follows the spike.
- Phase 3 (D3): kai-agent park and reattach, after the engine requirement (Task 0, S5) lands.
- D5: interactive web and Slack turns on the same drain.
- **Server-side tool intent rows** (spec section 5, "Intent before effect") move to phase 2. In phase 1, a run continues only through its own live runner (level 1). That runner's wrapper knows which of its calls are in flight, so nothing is re-sent from a checkpoint, and `__no_intent` concerns the level 2 respawn. Two consequences:
  - Phase 1's fallback copy does not list the unknown calls by name. Phase 2 adds that from the intent rows.
  - Petr should know this narrows the spec's fallback copy for phase 1.
