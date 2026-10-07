# Agent jobs complete when the turn ends, not when a worker slot notices

Status: proposal (2026-10-06)

## Problem

On 2026-10-06 the dev instance's job queue backed up for hours: 32 queued
jobs, 22 of them `agent_response`, and every scheduled maintenance job
(`wallet-reconcile` runs every minute) started two hours late.

The agents were not slow. Every one of those turns finished in one to six
minutes (last LLM call `stop_reason=end_turn`, from the `llm_calls` ledger).
The queue was slow because of how an agent's answer reaches its job:

1. `POST /api/v1/agents/{slug}/responses` starts the turn in the gateway's
   `ChatManager` and waits up to `timeout_s`. If the wait runs out and it
   has collected no answer, it enqueues an `agent_response` job in
   `"continue"` mode. The turn keeps running; the job only has to collect
   its answer.
2. A LIGHT-lane worker slot (two per process, shared with every scheduled
   maintenance kind) claims the job and calls `headless.await_completion`,
   which attaches a sink to the session and waits for a `done` frame, for up
   to 30 minutes (`AGNES_AGENT_RESPONSE_JOB_TIMEOUT_S`, default 1800).
3. `"fresh"` jobs (background calls, schedules, triggers, artifact watches)
   do the same after sending the prompt: the slot blocks a thread on the
   main event loop's future for the whole turn.

So a worker slot is used as a waiting room, and the wait itself is broken.

### Defect 1 — a finished turn is never noticed

`await_completion` is meant to return at once when the turn already ended:
it checks `not live.turn_in_flight and not sink.frames` right after
attaching (`app/chat/headless.py`). But `ChatManager._seat_sink` always sends
the new sink a `ready` frame, so `sink.frames` is never empty and the check
never passes. The `done` frame went out before the sink existed, so the wait
runs the full 30 minutes, then falls back to the last persisted assistant
message and reports `timed_out=False`.

Evidence from 2026-10-06: of 26 `agent_response` jobs, every job whose
turn's last observed LLM completion (`stop_reason=end_turn` in the
`llm_calls` ledger) came before the job was claimed (13 of 13) ran for
exactly 30:00 or longer, and the six single-attempt ones returned the
persisted answer through the timeout fallback.
Every job whose turn ended while it waited returned within seconds of the
turn's last LLM call. The pause and `runner_gone` paths close a turn
without broadcasting `done` at all, so they hit the same full wait.

This turns any backlog into a collapse. Once one job waits in the queue, its
turn finishes first, so the job holds a slot for 30 minutes, so the next job
waits too. Two slots then drain four jobs an hour.

### Defect 2 — a lost worker re-runs the job

`agent_response` registers `retry_in_seconds=None` because re-sending a
prompt is not safe. A handler failure respects that, but `claim_next`'s
crash-recovery reclaim does not: an expired lease is reclaimed while
`attempts < max_attempts` (3). Several worker restarts on 2026-10-06 produced
`agent_response` jobs on attempts 2 and 3. For `"continue"` that only
re-waits. For `"fresh"` it sends the prompt a second time, and with Agent
Wallet a second paid purchase is possible.

### Defect 3 — agent jobs share the maintenance lane

Even with the wait fixed, a genuinely long turn holds one of the two LIGHT
slots that every one-minute maintenance kind needs. Raising the slot count
alone is not safe: worker handlers run on the main loop's default
`ThreadPoolExecutor`, which has `cpu_count + 4` threads (6 on a 2-vCPU VM)
and also serves every other `asyncio.to_thread` call in the process (lease
renewal, health probes, checkpoints).

## Proposal

### Step 1 — stop the bleeding (small PR)

- `await_completion` decides "already finished" from the `turn_in_flight`
  value carried in the `ready` frame, not from "no frames at all". It ignores
  `ready`, approval replays and activity frames when deciding whether
  anything was collected. It keeps `error` in the fallback result.
- `agent_response` jobs are enqueued with `max_attempts=1`
  (`JOB_MAX_ATTEMPTS_BY_KIND`), so an expired lease is reaped as `failed`
  (`lease expired after max attempts`) instead of re-run. The caller can
  re-POST; the system never re-sends a prompt.
- A regression test seats a real `ready` frame (the current fake manager
  does not, which is why the bug went unnoticed), plus a test that an expired
  `agent_response` lease is reaped, not reclaimed.

Effect: a job whose turn already ended returns in milliseconds, which is
the case behind every 30-minute wait observed on 2026-10-06. Step 1 does not
cover a turn that pauses or loses its runner after the waiter attached
(those paths close the turn without a `done` frame), and a single attempt
prevents queue-level re-execution only: `ChatManager` can still redeliver an
unanswered prompt after a sandbox crash. Both are step 2.

`max_attempts=1` applies to `"fresh"` jobs only and is an accepted
at-most-once trade-off: a worker that dies after claiming but before
dispatching loses that request (reaped as `failed`, with the usual run close
and webhooks) rather than risking a second send. `"continue"` jobs keep the
default budget, because re-waiting is harmless and lets a restart still
deliver the answer.

### Step 2 — one durable execution path, completed by the turn

The sync path and the background path become the same path, so there is no
late "continue" job and no bind race to win:

- **Create before dispatch.** Every agent request (sync API call, background
  call, schedule, trigger, artifact watch) first creates its job and
  `agent_runs` row, plus a durable binding `(job_id, chat_id, turn_id,
  execution_generation)`. Only then is the prompt dispatched. A sync caller
  waits asynchronously on that durable result; when its `timeout_s` runs out
  it returns the same `job_id` instead of enqueueing a waiter.
- **Explicit execution states.** The binding moves through `not_started →
  dispatching → running → (suspended) → terminal`. "Not in flight" is not
  "finished": a turn that has not started is `not_started`, never
  completed. Completion is a dedicated seam for the matching turn id and
  generation, called after the turn's terminal outcome is persisted, not
  every existing `_close_turn` call (some run before a new turn starts, on
  `assistant_message`, and on pause).
- **Typed hand-off.** A starter handler returns a typed "execution handed
  off" result. The runtime then releases the slot without completing the
  job, and the job's ownership moves atomically to the gateway hosting the
  session, with its own lease renewal on the jobs table (session routing
  leases are not job leases) and a fenced finalize keyed on the binding's
  generation.
- **One outcome pipeline.** Sync and background responses share one outcome
  processor: usage flush, structured-output validation (off the chat pump),
  paid-answer preservation on validation failure, unattended-denial
  metadata, artifact harvest ordering. Nothing the current handler does is
  dropped.
- **Outbox, not "exactly once".** The terminal job transition, the run
  transition and uniquely keyed outbox rows for webhooks and the watch relay
  commit in one transaction. A recovery sweep delivers pending outbox rows
  independently of who won the transition. The guarantee is one logical
  terminal event with retryable delivery; receivers deduplicate by key.
  Late run-binding reconciliation (`app/chat/agent_run_close.py`) stays.
- **Admission control.** Start concurrency (lane slots) is separate from
  active-turn capacity: a starter reserves active capacity per gateway
  before consuming an attempt, and excess work stays queued. Two starter
  slots must not be able to launch hundreds of turns.
- **No automatic redelivery of job-owned turns.** `ChatManager` today
  redelivers the last unanswered prompt after a sandbox crash
  (`ChatManager._redeliver_pending_question`). For job-owned turns that is
  replaced by recording the turn as interrupted with an unknown outcome.
  Preventing a duplicate external purchase additionally relies on
  idempotency at the purchase boundary (Agent Wallet already keys its
  authorisations).
- **Deployment.** Agent jobs are consumed only where a `ChatManager` lives.
  The spec states that requirement for role-split deployments, and an
  observer never triggers a session takeover.
- **Rollout.** Deploy the new terminal protocol before enabling the new
  producers, and drain or isolate legacy waiter jobs so a legacy worker and
  the new finalizer never race on the same row.

### Rules the formal model forced

`formal/agent_job/AgentJobCompletion.tla` checked the proposal before any
code existed and forced four rules that are part of the design:

- **Takeover re-binds every job of the chat.** A session takeover re-binds
  every handed-off binding of that chat in one transaction, each under a new
  generation, and waits while any binding of the chat is still
  `dispatching`. Re-binding only the job that triggered the takeover leaves
  another job's binding with a gateway that no longer hosts the session; it
  then finalizes that job as `unknown` although its answer is persisted
  (configuration `__adopt_one_job`).
- **One resolution rule.** Every path that ends a job without a live turn to
  finish it (the reaper, a gateway that lost its runner, a stale owner)
  resolves it with one statement that reads the bound turn's persisted
  answer: `done` with that answer if it exists, otherwise `failed` with
  outcome `unknown`. A reaper that ignores the persisted answer turns a
  finished turn into a failure (`__reaper_blind`).
- **Reclaim only before dispatch.** `claim_next` may reclaim a job only while
  its binding is `not_started`; anything later is resolved by the rule
  above, never retried. This lets `max_attempts` rise above 1 again for
  failures before the prompt is sent.
- **Keyed outbox rows.** Each outbox row carries a unique key that receivers
  deduplicate on. Atomicity with the terminal transition alone still lets a
  retried delivery become a second event (`__outbox_unkeyed`).

`unknown` means the prompt may or may not have run, and possibly still is
running. The API and run status say so, and clients must not retry an
`unknown` job blindly: with Agent Wallet a blind retry can be a second
purchase.

### A defect step 1 does not cover

The model also exposed a path in today's code
(`__today_takeover`), confirmed in `app/chat/manager.py`: when a `"continue"`
job is claimed on a process that does not host the session, `attach()` takes
the session over (`_takeover_foreign_session`), destroys the running
sandbox, spawns a fresh one and `_redeliver_pending_question` sends the
unanswered prompt again. It needs a multi-gateway coordination backend
(Redis) and no fault at all. Step 2 removes it because an observer never
attaches, and job-owned turns are never redelivered.

### What does not change

- The public API: `202 {job_id, run_id}`, `GET /api/v1/jobs/{id}`, webhooks
  and run statuses keep their shapes.
- Web chat, Slack and Telegram never used the queue and are untouched.
- No new configuration value, secret or cloud dependency. It works the same
  on-prem.

## Formal model

`formal/agent_job/AgentJobCompletion.tla` (run `formal/run_tlc.sh
formal/agent_job`) models two gateway/worker processes, two jobs on a shared
chat or separate chats, process crash, runner crash, lease loss, takeover
and stale owners. One flag switches between today's protocol and the
proposal.

- The proposal holds `AtMostOneDispatch`, `FencedFinalize`,
  `OutcomeIsOwnTurn`, `DurableCompletionNotFailed`, `OneTerminalEvent`,
  `TerminalEventRecorded` and `NoWaitTimeoutOnHealthyCompletion` (up to 8.5M
  states per configuration; 20M in `__slow`), and `JobResolves` and
  `EventualDelivery` under fairness for one job.
- Today's protocol violates them as observed: `__pre_fix` reproduces the
  2026-10-06 wait, `__today_no_faults` shows step 1 fixes that case, and the
  remaining `__today_*` configurations show what step 1 leaves
  (pause/runner loss after attach, redelivery, takeover, reaping a finished
  turn, missing or duplicated terminal events).
- Each safeguard of the proposal is shown necessary by a configuration that
  drops it and violates the invariant it protects.

Not modelled yet: suspended turns and the long-turn wait timeout, admission
capacity per gateway, the rollout overlap with legacy workers, and
structured-output validation failing after a paid answer. Liveness is
checked with one job.

## Rollout

1. Step 1 as its own PR, merged first. It is safe on its own.
2. The model under `formal/agent_job/`, then step 2 in one PR guarded by it.
3. Watch on dev: `agent_response` wait time ≈ turn duration, LIGHT-lane
   queue wait for maintenance kinds in seconds.

## Open questions

- Per-gateway active-turn capacity: a static constant like the other lane
  constants, or derived from the sandbox pool size.
- How a genuinely suspended turn (one waiting on a person, not an
  unattended auto-decision, which resolves immediately) maps to job and run
  status, deadline and renewal.

## Review

Second opinion: OpenAI gpt-6-astra (high), 2026-10-06. Its findings on step
2 (turn-scoped durable binding, typed hand-off with job renewal, outbox
instead of exactly-once, admission control, sandbox redelivery, the shared
outcome pipeline, rollout isolation) are incorporated above. Its proposal to
unify the sync and background paths replaced the earlier late-binding
design.
