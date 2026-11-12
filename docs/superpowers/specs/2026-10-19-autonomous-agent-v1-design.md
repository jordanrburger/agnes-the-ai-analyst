# Autonomous agent v1 — final design

| | |
|---|---|
| **Status** | Built and merged: #4820 delivery, #4821 pause, #4824 tasks, #4825 ask and wait; run-close follow-up #4954. On dev since 2026-10-19 behind `autonomous_agent` |
| **Date** | 2026-10-19 |
| **Product owner** | Petr Šimeček |
| **Base** | `origin/main` @ abcb913a86, reviewed by GPT Astra (gpt-6-astra, high) @ 1206041179 |
| **Builds on** | [`2026-10-05-agent-work-loop-design.md`](2026-10-05-agent-work-loop-design.md) — this is its deliberately small first slice (KISS) |

The round-1 brief and the Astra review were working notes and are not kept. Where this document
mentions "the brief", it means the acceptance scenario restated in §0.

## 0. Scope and requirement notes

- Acceptance scenario as in the brief §0 (one customer, schedule → continue/open task → ask CSM →
  wait without compute → resume → deliver with sources to the owner; CSM sees the question in their
  conversation with the agent plus a Slack notification; no CRM writes).
- The CSM notification: Czech text says Slack. Design: Inbox item always (transactional) plus a
  Slack DM link when Slack is configured and the person linked it; otherwise the card and the
  owner's task topic say "Slack not available, notified in Agnes only". On an on-prem install
  without Slack the scenario's Slack step cannot be met; that is a deployment fact, not a defect.

## 1. Facts added by the review

- Job idempotency keys dedupe only while a job is queued/running: `src/repositories/jobs_pg.py:105`.
- The durable create seam already takes an advisory `lock_key` and a `require_sql` guard and
  creates job + run + binding in one transaction: `src/repositories/agent_job_protocol_pg.py:243-275`.
- An unknown turn outcome is recorded as `failed` (`OUTCOME_UNKNOWN`) and must never be retried
  blindly: `agent_job_protocol_pg.py:948`, completion spec `2026-10-06-agent-job-completion-design.md`.
- LLM and git traffic authenticate with broker tickets, not PATs: `app/api/broker.py:550`
  (`require_broker_ticket`), used by the LLM proxy and hosted-app git.
- `request_cancel` refuses chat runs: `app/chat/agent_run_cancel.py:131`.
- Slack sender ignores Slack's `ok`/HTTP status and allows unfurls: `services/slack_bot/sender.py:129`,
  `app/artifacts/watch_delivery.py:400`.
- `publish_notification` is best-effort and swallows Inbox failures (`app/notifications.py:316`);
  the transactional seam is `notifications_inbox_pg.add_on` (`src/repositories/notifications_inbox_pg.py:58`).
- Appending to a closed topic raises (`agent_conversations_pg.py:235`); a main conversation cannot be
  closed (`app/api/agent_topics.py:260`).
- Cancel flag primitive usable inside a transaction: `agent_runs_pg.set_cancel_flag_on` :466; the
  existing cancel-signal retry runs inside `agent-job-sweep` (`app/chat/agent_jobs.py:311`).

## 2. Design decisions

D1 Subject declared by the agent with a stable id. `task_continue(subject_id, label)`; `subject_id`
is the stable identifier from the data (e.g. `customer:123`), `label` is display only. The schedule
stays unchanged (a PG-only schedule→subject binding is possible under A3, see Rebuttals R1).

D2 Task = owner's Agent Topic + PG-only `agent_tasks` row. Topic : task = 1 : N sequential per
subject. A new task for a subject reuses that subject's topic, reopening it if the owner closed it
(topic cap applies; at the cap `task_continue` answers `topic_limit_reached`).

D3 The task waits, not the run. A run that asks or delivers *yields*: the server marks the run
yielded and from then on fences every further tool call of that run. Resume is a new durable run
(`trigger_kind='task'`) started only after the yielded run is terminal.

D4 One command layer, one transaction owner. `src/agent_tasks/commands.py` holds `continue`,
`ask`, `deliver`, `answer`, `cancel`, `settle`, `dispatch`, `remind`, `expire`. Each opens one
transaction, takes the per-agent advisory lock, checks pause inside the lock, and calls
connection-taking repo functions (`*_on(conn, …)`): task/question rows, chat messages
(`append_agent_post` already takes `conn`; `post_to_thread` gets a `post_to_thread_on` variant),
receipts, Inbox (`add_on`), outbox. Live toasts are published only after commit. HTTP handlers and
MCP tools stay thin.

D5 Per-agent serialization. `pg_advisory_xact_lock(hashtext('agent:'||agent_id))` exclusive for
pause/resume; shared (`pg_advisory_xact_lock_shared`) for dispatch (via the durable create's
`lock_key` extended to a shared variant), `bind_dispatch_on`, and every task command. A command
that holds the shared lock and sees no pause row cannot be overtaken by a pause.

D6 Durable runs only. Task runs use the durable agent-job protocol (`agent_job_durable_runs`); the
`autonomous_agent` switch requires it, like `agent_topics` requires `agent_conversations`. Unknown
outcomes are therefore visible and never auto-retried.

D7 Questions are independent cards in the addressee's main conversation. Each question post carries
its `question_id` and an Answer action that calls the answer endpoint. No composer takeover, no
turn refusal, no topic is created or closed on the addressee's side; several open questions to one
person coexist.

D8 Slack is at-least-once with at most one retry, through a fenced outbox. Ambiguous transport
failures are not retried.

## 3. Data model (Postgres only, Alembic revisions; nothing in `src/db.py`)

PR1 `agent_pauses(agent_id PK → agents ON DELETE CASCADE, paused_at, paused_by_user_id)`.
Resume deletes it; history in audit (`agent.paused`, `agent.resumed`).

PR2 `agent_notify_outbox`
- `key` PK (e.g. `post:<run>:<thread>`, `question:<qid>`, `reminder:<qid>`, `expired:<qid>`,
  `task_failed:<tid>`, `late_answer:<qid>`), `user_id`, `title`, `url`, `thread_session_id`,
  `state` (`pending|sending|sent|failed|unknown|skipped`), `attempts`, `claim_token`, `lease_until`,
  `last_error`, `remote_ref` (Slack channel+ts), `created_at`, `sent_at`.
- Claims are CAS on `claim_token` (pattern of `agent_job_protocol_pg.py:1088`); a stale worker
  cannot overwrite a newer claim.

PR3 `agent_tasks`
- `id`, `agent_id`, `owner_user_id`, `subject_id` (≤200, trimmed), `subject_label`,
  `topic_session_id`, `state` (`queued|running|waiting_for_answer|done|failed|cancelled`),
  `origin_prompt`, `failures` (counts toward the bound), `dispatch_generation` (monotonic, never
  reused), `next_attempt_at`, `result_message_id`, `end_code` (`outcome_unknown`,
  `attempts_exhausted`, `cancelled_by_owner`, `topic_closed`, …), `created_at`, `updated_at`,
  `finished_at`.
- `UNIQUE (agent_id, subject_id) WHERE state IN ('queued','running','waiting_for_answer')`.
- `UNIQUE (agent_id) WHERE state = 'running'`.
- `UNIQUE (result_message_id)`.

PR3 `agent_task_runs` (immutable run→task association and command receipts)
- `run_id` PK, `task_id`, `generation`, `bound_at`, `yielded_at`, `yield_kind` (`ask|deliver`),
  `yield_receipt` (JSON of the committed tool response).
- `UNIQUE (task_id, generation)` — permanent; a repair or a delayed retry can never create a second
  job for one generation.
- A run binds at most one task for its whole life (PK on `run_id`): a second `task_continue` with
  another subject → `409 run_holds_task`; the same subject → replays the receipt. After yield, every
  task command from that run returns the stored `yield_receipt`.

PR4 `agent_contacts(agent_id, user_id) PK, added_by_user_id, added_at`.

PR4 `agent_questions`
- `id`, `task_id`, `agent_id`, `asked_by_run_id UNIQUE`, `addressee_user_id`, `question_text`,
  `tried_text`, `addressee_message_id`, `owner_message_id`, `state`
  (`open|answered|expired|cancelled`), `asked_at`, `remind_at`, `reminded_at`, `expires_at`,
  `answered_at`, `answer_text`, `late_answer_at`, `late_answer_text`.
- `UNIQUE (task_id) WHERE state = 'open'`.

All message writes are keyed by `chat_messages.client_msg_id` prefixes as in the brief.

## 4. State machine

| From | To | Trigger | Rule |
|---|---|---|---|
| — | running | `task_continue` from an unattended durable run, no open task | one txn: task, topic (reuse/reopen/create), `agent_task_runs` row gen 1 |
| — | queued | `task_continue` while another task of the agent is running | tool answers `queued`, run not bound |
| queued | running | `task_continue` by an unbound run, or dispatcher | CAS + shared agent lock + no pause; dispatcher additionally requires no non-terminal run in `agent_task_runs` for this agent and `next_attempt_at <= now`; dispatcher creates job+run+binding+`agent_task_runs` row in the durable create txn (`require_sql` = task still queued, generation = `dispatch_generation+1`) |
| running | waiting_for_answer | `ask` | one txn; run yielded |
| running | done | `post_to_conversation(final=true)` | one txn with the post, outbox, Inbox; run yielded; a repeated final from the same run replays the success receipt |
| running | queued | run terminal, not yielded, outcome confirmed (`done` without ask/deliver, or failed before dispatch), failures+1 < max | `next_attempt_at = now + retry delay` |
| running | queued | run cancelled by pause | failures unchanged, no failure post |
| running | failed | confirmed outcome and failures+1 = max (`attempts_exhausted`), or unknown outcome (`outcome_unknown`) | keyed failure post in the task topic + Inbox (Needs you) + outbox; owner may press Retry (→ queued, failures reset) |
| running/queued/waiting | cancelled | owner cancels the task, closes its topic, or a person cancels its run | one txn: task, open question → cancelled (+ keyed note on the addressee's card), cancel flag on the current run; signal after commit, re-signalled by the existing cancel retry sweep |
| waiting_for_answer | queued | answer accepted, or question expired | in the answer/expire txn |

Settle is one idempotent CAS on `(task_id, current generation, state='running')`, called from
`agent_jobs.after_terminal` and from the sweep.

## 5. Tools and endpoints

Common guard for agent tools: live session of a durable unattended run that runs as the owner
(`trigger_kind ∈ UNATTENDED_TRIGGER_KINDS ∪ {'task'}`), not yielded, agent not paused, switch on.
Hidden from new sessions when off.

- `task_continue(subject_id, label)` → `{task_id, state, bound, topic_id, contacts, history,
  question?}`. Waiting task → `bound=false`, "do not ask again". Answered/expired task in `queued` →
  this run claims it and receives the answer (quoted as untrusted text) or "no answer".
- `ask(contact_email, question, tried)` → requires a bound running task; contact in the agent's
  list, active, still able to run the agent; `tried` required; ≤ `max_questions_per_task`. One txn:
  question row, card post in the addressee's main conversation (ensure_main), mirror post in the
  owner's task topic, Inbox Needs-you for the addressee, outbox row, task → waiting, run yielded.
  Replay from the same run returns the same question. Tool result: "stop now".
- `post_to_conversation(text, sources=[], final=false, topic_id, new_topic_title, key)` — the one
  outbound tool. PR2: `sources` rendered as a "Sources" list; unattended posts get at most one Slack
  link per `(run, thread)`. PR3: in a bound run only `final=true` is accepted
  (`task_run_posts_result_only`), it goes to the task topic, needs ≥1 source, marks done.
- `agent_task_list` (read-only).
- Answer: `POST /api/v1/agent-questions/{id}/answer {text}`; CLI `agnes agent question answer`.
  Human credentials only: browser session or the person's own PAT; any session-bound sandbox token
  (agent_session, chat-scope, mcp-oauth with `chat_session_id`, broker ticket) is refused. Only the
  addressee (else 404). Arbitration is by question `state` under the row lock, never by timestamp:
  `open` → answered (task → queued, sweep kicked); `expired` without late answer → late answer
  stored, mirrored into the owner's topic if it is open, otherwise only an Inbox Update to the owner
  (the answer is never lost); anything else → `200 {status:"ignored", reason:"already_answered"}`,
  not stored. During a pause the answer is accepted the same way.
- Owner: `GET /api/v1/agents/{id}/tasks`, `POST /api/v1/agent-tasks/{id}/cancel|retry`,
  contacts `GET/PUT/DELETE /api/v1/agents/{id}/contacts`, pause `POST /api/v1/agents/{id}/pause|resume`
  (owner or admin, human credentials only as above). CLI mirrors; MCP: contacts/pause/answer
  `_EXEMPT` (never agent tools).
- Run cards: a run with an `agent_task_runs` row shows "Delivered to <topic>" / "Asked <name>"
  linking to the task topic instead of its final answer (no second copy of a result).

## 6. Pause

- `agent_run_block(agent, caller)` returns `agent_owner_deactivated` (both backends, users repo
  only) or, on Postgres only (`use_pg()`), `agent_paused` when a pause row exists. The DuckDB
  backend never resolves the new repo. The pause row is honored even when the switch is off; resume
  stays available; setting a pause needs the switch.
- Choke points: every current `agent_owner_paused` call site (chat WS, v1 sessions, responses API,
  conversation/topic creation, delegation, voice); `pat_resolver` agent_session and chat-token
  branches; `require_broker_ticket` (ticket → session → agent) so LLM calls and git stop too;
  `_dispatch_if_due` (no claim, like `draft`); `bind_dispatch_on` under the shared agent lock; task
  dispatcher, reminders and expiry skip paused agents; every task command rechecks inside its txn.
- Pause transaction (exclusive agent lock): insert the pause row and set cancel flags on every
  active non-chat run of the agent (`set_cancel_flag_on`, durable binding cancel), all in one txn,
  so the evidence survives a crash. After commit: signal those runs, and stop live chat turns of the
  agent through the existing turn-stop path (`request_turn_cancel` where durable chat turns are on,
  otherwise the ChatManager cancel signal per live session). The existing cancel retry sweep
  re-signals. A quick resume does not undo cancels already requested; those task runs simply go back
  to `queued`.
- In-flight requests admitted before the pause complete; nothing new is admitted. Messages and
  outbox rows created before the pause are delivered.
- Clocks: on resume, in the same exclusive txn, each open question's unspent working time is kept:
  `remaining = working_time(paused_at, deadline)`; `deadline = add_working_time(now, remaining)` for
  `remind_at` (if not reminded) and `expires_at`. While paused the UI shows "paused".

## 7. Sweep (no compute while waiting)

Light-lane kind `agent-task-sweep`, scheduler row every minute (PG-only, fixed key, pattern of
`personal-agent-sweep`), also enqueued after an answer. No-op when the switch is off. Steps:
settle, dispatch, remind, expire, outbox. Each step is a command from D4.

Outbox send: claim with token → typed Slack result (new sender function checking HTTP status and
Slack `ok`, unfurls off) → `sent` (with `remote_ref`), or definite failure → retry once, then
`failed` and a keyed note in the thread; ambiguous transport failure → `unknown`, note "may not
have been delivered", no retry; Slack not configured / not linked → `skipped`, shown once in the
card or topic. Worst case two DMs for one event.

Working days: Mon–Fri in the addressee's timezone (personal-agent setting, else instance default);
no holiday calendar.

## 8. Configuration

Switch `autonomous_agent` (`features.autonomous_agent_enabled`, default false, live, product,
requires `agent_conversations`, `agent_topics`, `agent_job_durable_runs`, Postgres). Keys under
`autonomous_agent.`: `question_reminder_working_days` 1, `question_expiry_working_days` 3,
`task_max_attempts` 3, `task_retry_after_minutes` 30, `max_questions_per_task` 3. All read on every
call, editable in `/admin/server-config`.

## 9. Authorization and privacy

- The owner names contacts and is told the agent may share information from its work with them.
  Being able to run the agent is required (it is "their conversation with the agent") but is not
  treated as permission to read the owner's data; the owner's consent is the control.
- The card tells the addressee that the answer is shared with the owner. The owner sees only the
  answer. The answer enters the resumed run as quoted untrusted text.
- Slack carries a title and a link only.

## 10. Out of scope

Projects and shared task spaces; CRM writes; tasks started by people; several addressees; Slack
buttons/replies; holiday calendars; suspended live turns (`needs_input`); per-agent time limits;
tasks in Chat Channels; serializing non-task runs of one agent; schedule-bound subjects.

## 11. PR split (order 1 → 4; each safe alone behind the switch)

PR1 Pause
- Files: migration `agent_pauses`; `src/repositories/agent_pauses_pg.py` + `_REGISTRY`;
  `app/switches.py`, `app/api/admin.py`, `app/api/server_config_layout.py`, `docs/feature-flags.md`;
  `app/auth/run_identity.py` (`agent_run_block`) and all its call sites
  (`app/api/chat.py`, `app/api/agent_sessions.py`, `app/api/agent_runtime.py`,
  `app/api/agent_conversations.py`, `app/api/agent_topics.py`, `app/chat/manager.py`,
  `src/voice/lifecycle.py`); `app/auth/pat_resolver.py`; `app/api/broker.py`
  (`require_broker_ticket`); `src/repositories/agent_runs_pg.py` (`bind_dispatch_on` lock + check);
  new `app/api/agent_pause.py` + router in `app/main.py`; `app/api/agent_schedules.py`;
  `app/chat/agent_jobs.py` (sweep re-cancels active runs of paused agents); CLI agent commands;
  `src/audit_events.py`, `src/audit_posture.py`; MCP `_EXEMPT`; React agent panel About tab; user
  docs `app/user_docs/agents.md`; `docs/api-reference.md`; `GLOSSARY.md` ("Agent Pause"); C4;
  changelog fragment.
- Acceptance: paused → schedule tick not claimed; queued run never dispatched; running scheduled
  run's next tool call and LLM call refused and the run cancelled; live chat turn stopped; new chat
  turn, topic creation, responses API, delegation, voice refused `agent_paused`; resume → a due
  schedule fires once; DuckDB instance unaffected; switch off → pause route 409, existing pause
  honored, resume works.

PR2 Delivery
- Files: migration `agent_notify_outbox`; `src/repositories/agent_notify_outbox_pg.py`;
  `src/repositories/agent_conversations_pg.py` (`post_to_thread_on`); `app/chat/agent_posting.py`;
  `app/api/agent_topics.py` (`sources`); `app/api/mcp/foundation_tools.py`; new
  `app/chat/agent_notify.py`; `services/slack_bot/sender.py` (typed result, no unfurl); worker kind
  + scheduler row; `app/notifications.py` reasons; docs, glossary, changelog.
- Acceptance: unattended post shows sources; one Slack link per run and thread; Slack rejecting →
  one retry, then a note in the thread, message kept; a retry of the same post/key → no second
  message and no second outbox row; Slack not linked → `skipped` shown.

PR3 Tasks
- Files: migrations `agent_tasks`, `agent_task_runs`, `agent_runs` gets nothing (yield lives in
  `agent_task_runs`); `src/agent_tasks/commands.py`; `src/repositories/agent_tasks_pg.py`;
  `app/api/agent_tasks.py`; `src/agent_runs.py` (`task` kind, unattended); durable create shared
  lock option in `agent_job_protocol_pg.py`; token/ticket fence for yielded runs (same lookup as
  pause); `task_continue`, `agent_task_list`, `final` on `post_to_conversation`;
  `app/chat/agent_jobs.py` (`after_terminal` → settle); `agent-task-sweep` kind + scheduler row;
  topic close → cancel in `agent_conversations_pg.update_topic` txn; run cards in `app/api/chat.py`;
  CLI; docs; glossary ("Agent Task"); changelog.
- Acceptance: two overlapping runs on one subject → one task, the second queued or replayed; crash
  after the final post → one delivery, replay returns success; three confirmed failures → `failed`
  with one failure post; unknown outcome → `failed outcome_unknown`, no auto retry; pause mid-run →
  task queued, no failure counted; owner cancel stops the run.

PR4 Ask and wait
- Files: migrations `agent_contacts`, `agent_questions`; repos; commands `ask`, `answer`, `remind`,
  `expire`; `app/api/agent_questions.py`; contacts routes; `ask` tool; resume clock shift in
  `app/api/agent_pause.py`; question card + Answer action in `app/web/static/js/chat.js` (and the
  React conversation if it renders agent posts); Inbox kinds in `app/notifications.py`; working-day
  helper; CLI; docs; glossary ("Agent Question", "Agent Contact"); changelog.
- Acceptance: answer resumes the right task even while another run of the agent is active (resume
  waits for it); only the addressee can answer; late answer stored and shown, task not reopened;
  second answer ignored; reminder after 1 working day, expiry after 3 with owner escalation and
  resume without answer; pause freezes the remaining working time; answer during pause is processed
  after resume.

Order stays as requested. PR3 depends on PR2 (`post_to_conversation` and the outbox), PR4 on PR3;
PR1 is independent.

## 12. Tests (named exceptions only)

Basic coverage per feature through the API (main case, one refusal, one boundary). Exception 3:
the partial unique indexes, CAS transitions and the per-agent lock (overlapping `task_continue`,
pause vs dispatch, answer vs expiry, crash-after-deliver replay, outbox claim fencing). Exception 2:
non-addressee answer, sandbox token on the answer/pause routes, tool and broker calls of a paused
or yielded run.

## 13. How the review changed the design

| # | Astra finding | Outcome |
|---|---|---|
| 1 | retries bypass the unknown-outcome rule | Incorporated: D6 durable only; unknown → `failed outcome_unknown`, owner Retry; bounded retries only for confirmed outcomes |
| 2 | run→task binding disappears after ask | Incorporated: `agent_task_runs` (immutable, receipts), yield fence, resume waits for the yielded run to end |
| 3 | repair relies on queued-only job dedupe | Incorporated: `dispatch_generation` + permanent `UNIQUE(task_id, generation)`; claim + run + job + binding in the durable create txn; repair protocol dropped |
| 4 | pause not serialized with dispatch | Incorporated: per-agent advisory lock (D5); cancel flags persisted in the pause txn; in-flight requests complete, nothing new admitted |
| 5 | PAT is not the only fence; chat turns not cancelled | Incorporated: broker-ticket fence; live chat turns stopped via the turn-stop path |
| 6 | task cancel does not stop its run | Incorporated: cancel flag in the same txn, signal after commit, retry sweep |
| 7 | main-conversation fallback breaks routing | Incorporated, simplified: always independent cards in the main conversation; no question topics, no composer takeover |
| 8 | closed topics break answers and reminders | Incorporated: no addressee topics; owner topic close cancels the task in the repo txn; late answer never lost (Inbox when the topic is closed); subject topic reopened for a new task |
| 9 | outbox ≠ one DM; leases unfenced | Incorporated: claim tokens; guarantee stated as at-least-once, max two DMs; ambiguous failures not retried |
| 10 | Slack helper reports failure as success | Incorporated: typed sender result, unfurls off |
| 11 | atomicity needs connection-taking seams | Incorporated: D4 command layer, `post_to_thread_on`, Inbox `add_on`, toasts after commit, final replays success |
| 12 | paused deadlines inconsistent | Incorporated: state is the arbiter under the row lock; remaining working time preserved on resume |
| 13 | PG lookup breaks DuckDB | Incorporated: pause lookup only when `use_pg()`; owner-deactivated check unchanged on DuckDB |
| alt | stable subject id | Incorporated (`subject_id` + `label`) |
| alt | one command layer | Incorporated (D4) |
| alt | reuse delivery claim protocol | Incorporated for the outbox |
| auth | "can run" ≠ data permission; session JWTs on human routes | Incorporated: owner consent stated as the control; human-credential-only routes |
| on-prem | Slack missing on-prem | Incorporated: explicit `skipped` state |

## Rebuttals

R1 Schedule-bound subject (Astra: A3 permits a PG-only binding, D1's rationale was too broad).
Astra is right that a PG-only side table would be allowed; the brief's rationale is corrected. The
choice stays agent-declared with a stable `subject_id`, because the scenario has the agent find the
work in the data, one daily scan may touch several subjects, and the uniqueness index makes an LLM
duplicate harmless. A schedule-bound subject can be added later without changing the task model.

R2 "Make ask/final server-enforced yield points" read as ending the turn. Not adopted literally:
the server does not cancel the turn after a yield (that would mark a successful run cancelled).
It fences every further tool and LLM call of the yielded run instead, which gives the same "no
further effects" guarantee and leaves the run to end as `succeeded`.

No disagreement mattered enough for a second round.

## Product-owner decisions (reversible defaults chosen)

1. Task after `done`: the next run for the same subject opens a new task in the same topic.
   Alternative: nothing happens until the owner reopens.
2. Question expiry: the owner gets an escalation and the task continues without the answer (the
   agent may deliver a partial result). Alternative: the task ends as failed.
3. Pause survives turning the switch off (resume still possible). Deviates from "everything behind
   the switch" for safety.
4. Closing a task topic cancels the task.
5. A person cancelling a task's run cancels the task (it is not retried).
6. The question goes to the addressee's main conversation as a card, not a topic; the answer is
   shown on the card there and as a message in the owner's task topic.
7. Contacts must be able to run the agent; the agent may share what it worked on with them (owner
   consent when adding).
8. The switch depends on `agent_job_durable_runs`, which is off and unverified on dev today; it must
   be verified on dev before the pilot.
9. "One active run per agent" applies to task work only; plain schedule and chat runs are not
   serialized.
10. Slack: at most two DMs for one event in the worst case.
