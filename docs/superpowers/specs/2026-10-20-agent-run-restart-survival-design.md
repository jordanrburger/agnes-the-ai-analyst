# Agent runs survive a server restart

Status: deferred (2026-10-21). A KISS fix shipped instead: a run cut short by a restart now says so (PR #5209). An automatic rerun of a scheduled run that left no side effect was dropped, because Agnes cannot tell reliably that a cut run had none: a tool call is recorded only when its result arrives. The intent rows in section 5 are the prerequisite for that rerun. Decisions D1–D7 below stay valid if this design is picked up again. Model:
`formal/agent_job/AgentRunRestart.tla`.

This builds on
[Agent jobs complete when the turn ends](2026-10-06-agent-job-completion-design.md):
durable bindings, generations and the one resolution rule. That work is
shipped behind `agent_job_durable_runs`.

## Problem

On 2026-10-20 a scheduled agent run on the dev instance (run
`run_ef6eac40dc254fc5`, job `e24be35e0c85472f8ea7ece15879f7ad`) ended as
`failed` / `outcome_unknown`. The run was healthy. At 07:01:19 UTC the
routine `agnes-auto-upgrade` tick recreated the app container, and that
killed the run:

| Time (UTC) | What happened | Where |
|---|---|---|
| 07:01:19 | Docker sends SIGTERM. uvicorn stops accepting connections and calls `connection.shutdown()` on every open connection. | uvicorn 0.44 `Server.shutdown` |
| +0.1 s | uvicorn reports ASGI spec 2.3, so Starlette's `StreamingResponse` listens for `http.disconnect`. A shutting-down connection returns that event from `receive()`. Every in-flight streamed response is cancelled at once, including the broker's LLM passthrough. | `uvicorn/protocols/http/h11_impl.py:337-348,540`, `starlette/responses.py:273-280` |
| 07:01:20.118 | The broker records the in-flight Vertex stream as `stream_client_disconnect`. The tokens are billed and the answer is lost. | `app/api/broker.py:1333` |
| lifespan | `ChatManager.shutdown()` drains the session. `_pause_live` calls `_interrupt_bound_turns(live, "session_paused")`, which records `TURN_INTERRUPTED` for the job-bound turn. With kai-agent, teardown also sends `POST /api/chat/{key}/stop` to the engine. | `app/chat/manager.py:3818-3860, 5134`, `app/chat/kai_engine_provider.py:675-697` |
| 07:01:20.314 | `AgentJobProtocolRepo._decide` maps the `interrupted` outcome to `failed` with `outcome_unknown`. No assistant message was ever persisted. | `src/repositories/agent_job_protocol_pg.py:938-953` |

The durable protocol did what it should: it did not guess. The defect is
that a routine restart destroys every agent turn that is running. The
upgrade tick runs every five minutes and recreates the stack whenever the
image digest moves. Today only `ChatManager`'s pause can keep a turn alive:
the shutdown comment says the in-flight turn "finishes on reconnect". An
unattended run never gets that reconnect, and the job is failed before the
pause could be resumed.

Making deploys wait for runs is rejected, because a run can take an hour.
The server gives runs a short, fixed window. A run that cannot finish its
current step in that window continues after the restart.

## What each runtime can do today

| | Native docker runtime (`chat_provider=docker`) | kai-agent engine (`kai-agent`) |
|---|---|---|
| Where the loop runs | The Claude Agent SDK, inside a sandbox container. The apps-runner sidecar creates the container through the Docker API, with no restart policy. | The `kai-agent` sidecar (its own image). Agnes holds an SSE handle. |
| On an app recreate | The container survives. On a graceful drain the app detaches and runs `docker pause` (`docker_provider.py:668`). On a crash the runner keeps running, orphaned. apps-runner runs the Agnes image and is recreated too. Its startup does not touch chat sandboxes (`services/apps_runner/api.py:24`), and `reap_orphan_sandboxes` keeps a sandbox that a session row still points at (`manager.py:11162`). Capacity eviction can still destroy a paused sandbox (`manager.py:11335`). | The engine container survives unless its own image changed. Agnes stops the turn on teardown (`/stop`, 5 s budget). |
| Reattach | `provider.resume` unpauses, attaches again and only then rotates tickets (`manager.py:5282-5300`). This happens only when a person opens the chat. The attach does not replay output written while it was detached. | There is no endpoint to reattach to an in-flight SSE turn. An orphan turn answers the next message with a 409 and is then stopped. |
| Durable transcript | The SDK session `.jsonl` lives in the container's unmounted `$HOME`, so it is lost when the container is removed. `resume=` is never used. A fresh spawn rebuilds context from `chat_messages` into the system prompt. | The engine's own conversation store (`engine_chat_key(chat_id)`). |
| Persisted mid-turn | Nothing. Tool calls are collected in `live.turn_buffer` and written once, at turn end (`manager.py:7069`). | The same in Agnes. What the engine itself keeps is unknown. |
| LLM calls | Through the Agnes broker, inside the restarting process. | The same. |
| Credentials | Broker tickets, 1 h TTL, scoped to session and scope. They carry no generation (`src/repositories/ticket_pg.py:28,60`). | The same. |

The Claude Agent SDK supports `resume=<session_id>`, `continue_conversation`
and `fork_session`. Transcripts live under `$CLAUDE_CONFIG_DIR/projects/`
and are tied to the working directory
(`code.claude.com/docs/en/agent-sdk/sessions`). The documentation does not
say what `resume` does with a `tool_use` that has no `tool_result`.

## Proposal

The scope is job-bound agent runs on the native docker runtime. kai-agent
runs keep the fallback with honest copy until the engine can park and
reattach (D3). The 2026-10-20 incident ran on kai-agent: run
`run_14da7e6c56074213` of the same agent on dev reports
`end_detail.engine = "kai-agent"`. So for that incident, phase 1 changes
only the copy, not the outcome. Interactive chat keeps today's behaviour, apart from the
shared drain controller (D5).

### 1. One drain that starts before uvicorn cuts the streams

Agnes gets its own entry point, `python -m app.serve`. It runs
`uvicorn.Server` and overrides the async `shutdown()`: the restart drain
runs first, then `super().shutdown()`. The entry point replaces both
Dockerfile `CMD`s (`Dockerfile:217,261`) and the compose `command:` lines
(`docker-compose.yml:10,244`). Every role-split service inherits it through
`extends`.

One monotonic deadline starts at SIGTERM:

1. **Draining.** Readiness fails. `ChatManager` refuses new turns and the
   worker stops claiming jobs. The worker's handler drain starts now,
   instead of inside the lifespan after the chat drain.
2. **Signal.** Every job-bound turn hosted here gets a `drain` frame.
3. **Keep serving.** The process keeps serving everything already in
   flight: broker streams, MCP tool calls, and the internal API that
   sandboxes call. The drain also waits for in-flight broker streams,
   because in a role split the stream may belong to a turn hosted on
   another gateway.
4. **Suspend.** Each turn either reports `parked` (section 2) or reaches
   the run-drain deadline (30 s). Its checkpoint is then written as
   `suspended` (section 3).
5. **Teardown.** `super().shutdown()` runs with `timeout_graceful_shutdown`
   set to the remaining budget, so uvicorn's own wait is bounded too.
   Today's lifespan teardown follows, wrapped in one enclosing timeout.
   Its budget is cooperative today, and some awaits in it have no bound
   (`app/main.py:2873`, `2913`).

In uvicorn 0.44, only a second SIGINT forces exit; a second SIGTERM does
not (`uvicorn/server.py:341`). The override adds one rule: a second
SIGTERM ends the run drain at once, and every turn not yet parked takes the
deadline path.

Budget, measured from SIGTERM, inside `stop_grace_period: 60s`:

| Phase | Window |
|---|---|
| Run drain and worker handler drain, in parallel | 0–30 s (runs); 0–45 s (worker, its existing cap) |
| uvicorn connection wait, bounded | until 45 s |
| Lifespan teardown (existing `AGNES_DRAIN_TIMEOUT_S` = 10 s) | until 55 s |
| Margin before SIGKILL | 5 s |

The model proves that the drain never waits for a run (`ShutdownCompletes`).
The 60 s bound is enforced by these timers and checked by the phase 1
acceptance test (a recreate under load finishes in under 60 s). The model
does not prove it.

### 2. Parking at a step boundary

A **step** is one LLM call or one tool call. A run is parked only when
nothing is in flight. Parallel tool calls and subagents each count.

- **An outstanding-operation set.** The runner registers every admitted
  operation: an LLM request through its broker relay, a tool call through
  the SDK hook, and a subagent. Closing the gate is atomic with reading
  that set. After that, nothing new is admitted. The runner answers
  `parked {last_seq}` only when the set is empty and every frame up to
  `last_seq` has been acknowledged. Acknowledged means durably committed
  by the gateway. The commit is deduplicated by `(run_id, seq)`, so a
  replay after a crash does not write a frame twice.
- **Gates that do not leak.** The relay holds a new LLM request.
  `PreToolUse` holds a new tool call. The CLI treats a hook matcher timeout
  as non-blocking (`app/chat/runner.py:1746-1772`), and `docker pause`
  does not stop wall-clock time. So the matcher timeout must exceed the
  run's total time held, summed over all of its suspensions (D6).
  Otherwise a held tool could start the moment the container is unpaused,
  before Agnes releases the gate.
- **Background children.** A background shell started by a tool is not a
  step. At the deadline it is killed and its tool call is marked unknown.
- **Forced suspension.** When the deadline hits with operations still in
  flight, the turn is suspended anyway. Calls that cross the network (an
  LLM call through the broker, an MCP or wallet call) lose their socket
  when the process exits. An unfinished LLM call is simply run again. An
  unfinished tool call is **unknown** (section 4).

### 3. The checkpoint and the `suspended` state

There are two levels, tried in order:

- **Level 1, live (phase 1).** The runner process outlives the gateway,
  either paused or orphaned after a crash. The checkpoint is the live
  runner plus a resume handle `{sandbox_id, runner_pid,
  relay_protocol_version, last_acked_seq}`. The runner retains every frame
  the gateway has not acknowledged. Resuming replays from
  `last_acked_seq`, so a final answer emitted while detached is not lost.
  Today's resume attach does not replay, and that changes.
- **Level 2, durable (phase 2, D2).** The runner is gone: a VM reboot, a
  removed container, a host crash. A fresh runner continues from the SDK
  session `.jsonl`, which moves to the workspace volume
  (`CLAUDE_CONFIG_DIR` on `/work`). The binding records the SDK
  `session_id`. Agnes repairs a copy of the transcript (section 4), keeps
  the original, and respawns with `resume=session_id`. Level 2 has a
  durability contract, and a checkpoint that breaks it takes the fallback:
  - a pinned SDK/CLI version;
  - `tool_use` durable before its tool runs;
  - recovery from a torn write;
  - an atomic repair that pairs parallel tool results;
  - compaction and subagents covered;
  - stable workspace identity.

  The transcript is agent-writable, so it is never the effect ledger for
  calls that cross Agnes. Agnes's own intent rows are.

The durable binding (`agent_job_bindings`, migration 0213) gets the state
`suspended`, between `running` and `terminal`, and five columns:
`resume_handle` (JSONB), `suspended_at`, `resumes_without_progress`,
`progress_seq` and `sdk_session_id`. Suspending is one fenced statement:
`running → suspended`, `owner_gateway = NULL`, lease cleared, `generation`
unchanged.

The public job status stays `running`. The run shows a sub-state, "paused
for a server update, continues automatically". The `202 {job_id, run_id}`,
`GET /api/v1/jobs/{id}` and webhook shapes do not change.

### 4. Resume

**Who resumes.** Every gateway claims suspended bindings, and bindings
whose lease expired, at startup and on each reaper tick, within admission
capacity. Resumed runs go ahead of new starts. A draining process never
claims anything. A claim is one transaction:
`CAS → running, generation + 1, owner_gateway = self`, plus a fresh lease.
The resumer then takes these steps in order:

1. **Adopt (level 1).** Through apps-runner, attach to the existing runner
   with its gates still latched and replay unacknowledged frames. Then
   rotate its broker tickets, which now carry the generation. Only after
   that does a `resume` frame open the gates. A sandbox of a suspended run
   is pinned against capacity eviction until the maximum suspension age.
2. **Kill, then respawn (level 2).** If adoption fails, apps-runner must
   confirm the old runner is gone before a fresh one starts. The two
   things the model forced:
   - A tool intent marked "started" becomes "unknown" only once the old
     runner is confirmed gone, at the respawn. Until then, an orphaned
     runner can still start a step after the claim.
   - On adoption, an intent the runner is no longer executing (its reply
     was lost, or its write was refused) becomes "unknown". An
   unreachable apps-runner is not proof that the runner died: the resumer
   retries until the maximum suspension age. Two live runners are exactly
   `__respawn_without_kill`: the sandbox tool's intent is in the runner's
   own transcript, and no fence can refuse the old runner.
3. **Fallback (section 6).** The fallback, too, first confirms that every
   runner is gone. A failed run whose sandbox still runs would go on
   acting. The model found this hole in the first draft.

**Lifecycle commands are fenced.** Spawn, kill, adopt and the runner's
control frames (`drain`, `resume`) all carry the binding generation.
apps-runner labels each container with its generation, serializes the
commands per chat, and refuses a command older than the label. Retries
are idempotent. Without the fence, a superseded resumer's delayed spawn
reuses the chat's container name, destroys the successor mid-step
(`services/apps_runner/sandbox_api.py:320`) and starts a runner under the
old generation. The model shows this costs work and resume budget but
does not break at-most-once: the replacement starts from the repaired
transcript, and the successor's in-flight call becomes unknown. The fence
is there to keep a healthy run from being thrown away, not as a safety
property.

**One arbitration rule** applies to every path that ends or moves a bound
turn: the sweep (`agent_jobs.sweep`), takeover (`rebind_chat`,
`_takeover_foreign_session`), the durable-turns shutdown
(`DurableTurns.shutdown_recover`) and the pause (`_interrupt_bound_turns`).
It reads, in this order:

1. a settled outcome. A persisted final answer always wins, as today;
2. resume eligibility (switch on, runtime capable, budget left, suspension
   younger than the maximum age, run not cancelled);
3. otherwise, the fallback.

Concretely:

- `shutdown_recover` skips job-bound turns, because it runs before the
  pause and can kill the sandbox (`manager.py:3829`,
  `durable_turns.py:938`).
- `_interrupt_bound_turns` writes `interrupted` only once the rule says
  fallback.
- A takeover adopts the sandbox of a resumable turn. It no longer destroys
  it (`manager.py:5784`).
- The answer and its outcome are still written in one transaction
  (`record_final_answer`). The finalize that follows is
  `AgentJobCompletion.tla`'s subject, so the new model folds them into one
  step.

**One path for every interruption:**

| Event | Checkpoint written | What the resumer finds |
|---|---|---|
| Auto-upgrade recreate, manual restart, admin restart button | the drain writes `suspended`; the runner is paused | `suspended`: adopt |
| Gateway crash, OOM, SIGKILL past the grace period | nothing; the runner keeps going, orphaned, and retains its frames | `running` with an expired lease: adopt |
| Sandbox or VM loss | nothing | expired lease, no runner: kill-confirm, respawn (level 2), or fallback |
| Role-split handover (rolling recreate, routing lease lost) | the old gateway's drain, or nothing if it died | either of the above. A superseded gateway still attached to the runner's output is fenced (`__unfenced`) |

`suspended` is a fast path that saves waiting out the lease. Correctness
does not depend on the drain finishing.

### 5. A tool call whose outcome is unknown

A tool step that began but has no recorded result is **unknown**. The
resumed run never silently runs it again. The model shows each of these
rules is necessary:

- **Intent before effect** (`__no_intent`). Every tool call that crosses
  Agnes (MCP tools, Agent Wallet, agent posting) writes a durable intent
  row before its request leaves, fenced on the generation:
  `(run_id, tool_use_id, tool, args_sha256, idempotency_key, request)`.
  The wallet's own `reserved` purchase row becomes this intent once it
  carries the run and tool-use ids.
- **Deterministic keys.** The default key becomes
  `hash(run_id, tool_use_id)` instead of `uuid4()` (`runner.py:2751`,
  `2816`; `agent_posting.py:125`).
- **Agnes replays a keyed call, not the LLM** (`__repeat_unknown`). Before
  the gates open, the resumer re-issues the stored request (same key,
  payload and target) and writes the real result as the tool result. The
  wallet returns the original purchase. Telling the LLM "call again with
  key k" is not enough: it may issue a new call with a new key.
- **An unkeyed unknown call is reported and blocked**
  (`__llm_may_repeat`). The tool result says: "Interrupted by a server
  update. This call may or may not have taken effect. It cannot be
  repeated in this run. Check with a read-only call, or tell the user."
  The `PreToolUse` gate then refuses that tool, with any arguments, for the
  rest of the run. Read-only tools stay available. An instruction alone
  does not enforce at-most-once. Blocking only the identical call would
  not either: an equivalent shell command, or the same post with
  different wording, would get through. The guarantee is therefore
  narrower than "never twice": once a call's outcome is unknown, the run
  can no longer use that tool. Whether to stop the run instead is D4.
- **No "check, then repeat if absent" for unkeyed calls**
  (`__verify_unkeyed`). A request already on the wire can land after the
  check found nothing.
- **A transport error after the send is unknown, not failed**
  (`__transport_error_as_failure`). Tool wrappers in the runner (wallet
  `_paid_fetch`, access buy, posting) report a lost reply as unknown and
  record it. Today the LLM would read it as a failure and try again. An
  authentication error before the send is a real failure.
- **Fenced credentials.** Tickets carry the execution generation. A
  brokered mutation from an older generation is refused. That is the same
  fence as the intent row.

In level 1 an in-flight call that stays inside the sandbox simply carries
on. Only calls whose socket died become unknown.

**Resume budget** (`__budget_total`). A resume increments
`resumes_without_progress`, and a completed step resets it. After two
resumes without progress the run takes the fallback. That stops a run that
crashes its own runner. A long run that keeps working across several
deploys is never stopped by restarts alone.

### 6. The fallback

When adoption, respawn and the budget are all exhausted, or the runtime
cannot resume (kai-agent today, or the switch is off), every runner is
first confirmed gone. Then the binding resolves exactly as it does now:
`resolve` → `failed`, `outcome_unknown`. Two things are new:

- `error_reason`: `server_update`, `server_crash` or
  `suspension_expired`.
- User copy on the run, the job API and the webhook: "Interrupted by a
  server update before it finished. Some steps may already have run, for
  example a purchase or a sent message. Check them before you run this
  agent again." Each unknown tool call is listed by name. The
  `app/user_docs/` page is updated in the same PR.

### Rules from AgentJobCompletion that still hold

- Resume never re-sends the prompt (`__from_scratch`).
- Every durable write is fenced on the generation.
- One resolution rule; a persisted final answer always wins.
- Takeover moves every job of the chat in one transaction.

### What does not change

- The public API shapes and webhooks. Run statuses gain one sub-state.
- No new environment variable, secret or cloud dependency. The drain
  window is a constant sized by the budget table, because it has to fit
  `stop_grace_period`. On-prem and Kubernetes behave the same, with
  `terminationGracePeriodSeconds` in place of `stop_grace_period`.

## Formal model

`formal/agent_job/AgentRunRestart.tla` (run `formal/run_tlc.sh
formal/agent_job/AgentRunRestart*.cfg`) models one run of four steps:

- an LLM call;
- a keyed payment;
- an unkeyed sandbox command with a side effect;
- the final answer.

There are two gateways, and each can spawn a runner. A spawn is a claim
plus an apps-runner command that can land late. A runner is its own
container: it outlives a gateway crash and keeps executing while orphaned.
A superseded gateway can still be attached to its output. Requests on the
wire land after their sender has stopped. The faults are two SIGTERMs (with
a deadline that can fire mid-step), one crash of a gateway or a runner,
lease loss while the holder is alive, and lost replies. The LLM can
re-issue an operation it was told may have happened.

It is a separate module because `AgentJobCompletion.tla` is already at 8.5M
states. Job delivery, chat sharing and takeover by a person are folded into
the terminal write.

| Config | Result |
|---|---|
| `AgentRunRestart` | `AtMostOnceEffect`, `FencedWrites`, `OneRunner`, `NoAmbiguousSuspend`, `FailOnlyAsFallback`, `OutcomeHonest` and `NoLostProgress` hold with one SIGTERM (38.8M states, 5 min) |
| `__slow` | the same with two SIGTERMs (114.6M states, 18 min; weekly run) |
| `__liveness` | on a three-step run: the run always resolves, and a draining process always exits (3.5M states, 7 min) |
| `__level1_only` | adoption alone (no transcript resume) is safe; a dead runner falls back |
| `__no_runtime_resume` | kai-agent today: every restart falls back, and nothing else breaks |
| `__today` | violates `FailOnlyAsFallback`: the drain or a crash fails a run that could continue (the incident) |
| `__no_intent` | violates `AtMostOnceEffect`: a crash after the send leaves no trace, and the call is sent again |
| `__repeat_unknown` | violates `AtMostOnceEffect`: an unknown unkeyed call is re-sent |
| `__verify_unkeyed` | violates `AtMostOnceEffect`: the original request lands after the check |
| `__llm_may_repeat` | violates `AtMostOnceEffect`: an instruction does not stop the LLM from asking again |
| `__transport_error_as_failure` | violates `AtMostOnceEffect`: a lost reply read as a failure is retried |
| `__respawn_without_kill` | violates `AtMostOnceEffect`: an orphaned runner and its replacement both run the sandbox command |
| `__unfenced` | violates `FencedWrites`: a superseded gateway writes after the adoption |
| `__from_scratch` | violates `AtMostOnceEffect`: resuming from step 1 repeats a finished call |
| `__budget_total` | violates `FailOnlyAsFallback`: counting every resume fails a long run that crosses deploys |

The model also found three holes in the drafts, which the design now
closes:

- the fallback failed a run while its runner was still alive;
- a "started" intent was turned into "unknown" at the claim, before the
  orphaned runner was gone. The runner could still start a step after
  that;
- an adopted runner left an intent "started" for a call it was no longer
  executing.

Not modelled:

- the 60 s bound (timers, not states);
- frame-loss mechanics. The model assumes retained frames, and the design
  requires them;
- parallel tool calls inside one step. The design handles them with the
  outstanding-operation set;
- an LLM that varies the arguments of a blocked unkeyed call;
- admission capacity on resume.

## Rollout

0. **Spike (no product code).** Answer these:
   - Answered (2026-10-21): `run_ef6eac40` ran on kai-agent, according
     to its sibling run's `end_detail.engine`. Phase 1 gives that incident
     the fallback copy only. Making it survive needs D3's engine work.
   - Does the Claude CLI start a held `PreToolUse` tool right after
     `docker unpause`?
   - Does a paused sandbox survive a full `docker compose up -d` of
     apps-runner on a VM?
   - For level 2: does `resume=` continue correctly from a repaired copy
     of the `.jsonl`, and is `tool_use` durable before the tool runs?
1. **Phase 1:** the drain controller and entry point, the `suspended`
   state, docker level 1 (gates, the outstanding-operation set, frame
   replay, ticket rotation with the generation), the arbitration rule,
   deterministic keys for wallet and posting, the unknown-call rules, and
   the fallback copy. Server-side intent rows move to phase 2: in phase 1
   a run continues only through its own live runner, whose wrapper knows
   which of its calls are in flight, so the phase-1 fallback copy does not
   list unknown calls by name. It sits behind a new switch,
   `agent_run_restart_survival`, default off. With the switch off, every
   path behaves as today.
2. **Phase 2:** docker level 2 (D2), and the server-side intent rows of
   section 5 that the level-2 respawn needs.
3. **Phase 3:** kai-agent, once the engine offers park and reattach (D3).
4. **Acceptance on dev:**
   - an upgrade during a run that pays: the run completes and the
     purchase happens once;
   - a forced deadline mid-purchase: the payment is replayed with its key,
     not repeated;
   - a forced deadline mid-command: the command is reported as unknown and
     blocked;
   - a `docker kill` of the gateway: the runner is adopted;
   - the whole shutdown finishes in under 60 s.

Rollout and rollback. The migration that adds `suspended` lands first.
Old code does read every non-terminal binding: `rebind_chat` selects
`state <> 'terminal'` (`src/repositories/agent_job_protocol_pg.py:503`)
and can write an interruption. So the switch can be turned on only when
every gateway reports support for the protocol version, and saving it
otherwise is refused. A downgrade goes in three steps: turn the switch
off, so no new suspensions happen; let the new code resolve every
suspended run, with confirmed runner termination; then downgrade.

## Decided (2026-10-21)

Petr approved every proposed option below on 2026-10-21.


- **D1. Drain window:** 30 s inside the existing 60 s grace period, in
  parallel with the worker drain.
- **D2. Docker level 2:** phase 2. Level 1 (phase 1) covers routine
  upgrades and gateway crashes.
- **D3. kai-agent:** the fallback for kai-agent runs now. An engine
  requirement for park and reattach is filed with the engine team
  (`keboola/ui`, `apps/kai-agent`).
- **D4. Unkeyed unknown calls:** report the call and block that tool for
  the rest of the run. Payments are keyed and replayed.
- **D5. Interactive chat:** web and Slack turns join the same drain in a
  follow-up.
- **D6. Maximum suspension age:** 30 min in total across a run's
  suspensions, then the fallback. The `PreToolUse` matcher timeout must
  exceed it.
- **D7. Cancelling a suspended run:** the cancel intent is recorded and
  admission closed at once. The run shows as "cancelling" and is never
  resumed. It becomes `cancelled` only after its runner is confirmed gone,
  and cleanup retries while apps-runner is unreachable.

## Review

Second opinion: OpenAI gpt-6-astra (high), 2026-10-20, on the first draft.
Its verdict was "not ready". Each finding and what changed:

1. *Override `Server.shutdown`, not `handle_exit`; a second SIGTERM does
   not force exit; bound uvicorn's wait.* Accepted: section 1.
2. *Level 1 does not preserve a call whose socket dies; frames are lost
   while detached.* Accepted: forced suspension marks network calls
   unknown, and frames are retained and replayed.
3. *"Parked" has no barrier; the hook timeout leaks.* Accepted: the
   outstanding-operation set, background children, and the timeout bound
   (D6).
4. *Gates open before tickets rotate; tickets carry no generation.*
   Accepted: latched gates, rotation before release, generation in
   tickets.
5. *An instruction to the LLM does not enforce at-most-once.* Accepted:
   Agnes replays keyed calls and blocks unkeyed ones. The model gained the
   LLM re-issuing a call (`__llm_may_repeat`).
6. *A sandbox tool's intent cannot be fenced; a runner outlives an app
   crash.* Accepted: the model now separates the runner from the gateway,
   and level 2 requires confirmed termination (`__respawn_without_kill`).
7. *Level 2 needs a durability contract.* Accepted: section 3, phase 2.
8. *`shutdown_recover`, takeover and the sweep can still kill or fail the
   run.* Accepted: the arbitration rule. Rebutted in part: answer and
   outcome are already written in one transaction (`record_final_answer`),
   and the finalize gap is covered by `AgentJobCompletion.tla`.
9. *55 s is unproven.* Accepted that the model cannot prove a time bound.
   It is now a timer design plus an acceptance test, and the spec no
   longer claims the model proves it.
10. *Container survival is not continuity: apps-runner recreate, eviction,
    broker traffic in a role split.* Accepted: pinning, retry on an
    unreachable apps-runner, and the drain waits for broker streams.
11. *Missing decisions; budget mismatch.* Accepted: D6 and D7, rollout and
    rollback, scoping by provider, and the model's budget aligned to 2.

Round 2 (same model, on the revision): 6 findings resolved, 5 partly. The
partly resolved ones are now closed in the spec:

- an acknowledgement is a durable commit with seq dedupe;
- the hook timeout covers the run's total time held;
- the unkeyed block covers the whole tool, and the narrower guarantee is
  stated (D4);
- the lifespan teardown has an enclosing timeout;
- rollout and cancellation are fixed.

Its new blocker was lifecycle commands from a superseded resumer. Those
are now fenced on the generation and modelled as a spawn that can land
late. The model showed that the fence protects work, not at-most-once.
Its two other new points are resolved:

- cancellation waits for confirmed runner termination (D7);
- the mixed-version premise was false, and enabling now requires every
  gateway on the protocol.

The model itself forced three rules no reviewer raised, listed under
Formal model.
