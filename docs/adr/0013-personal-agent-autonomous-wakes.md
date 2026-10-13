# ADR 0013: Autonomous wakes of the personal artifact agent run in a worker loop, not in the chat runtime

Status: accepted (2026-10-13, Petr Šimeček as engineering owner)

## Context

The personal artifact agent (proposal v2, plan `docs/superpowers/plans/2026-10-13-personal-artifact-agent.md`) must wake on artifact events, judge relevance with a cheap model and no sandbox, and cost at most USD 2 per person per month for its autonomous work. Version 2 of the proposal recommended a "lightweight runtime" as a new `SandboxProvider` selected per agent, so that wakes inherit identity, history, audit and budget from the chat runtime.

A code review of that option (origin/main `311f8211`) found:

- `ChatManager` holds one provider for the whole process and reads provider-wide capabilities (`provides_own_credentials`, `done_provenance`, termination, `sandbox_outlives_handle`), prepares a workspace before spawn and branches artifact harvest on the configured engine (`app/chat/manager.py:2221, 4076, 5838, 5859, 6906, 10364`). A mixed provider needs per-session capability resolution across all of these, persisted for resume.
- A restricted agent principal gets Reader only on artifacts in its resolved intersection and has no scope item meaning "every artifact the owner can read" (`src/agent_scope_intersection.py`, `app/artifacts/access.py:156`).
- The agent-session JWT authorizes a session, not a turn, so trigger-dependent write permissions would need new turn-bound enforcement at every REST boundary.
- Budget checks are post-hoc; `usage_accumulator` buffers usage, so there is no durable reservation.

## Decision

1. **Autonomous wakes run in a dedicated worker job, outside ChatManager.** Job `personal-agent-wake` runs a bounded Anthropic/Vertex Messages tool loop in the worker (client selection extracted from `app/chat/auto_title.py` into one shared helper; SDK retries off). No session, no workspace, no sandbox.
2. **Event wakes cannot write to artifacts at all.** Their tools are server functions, not MCP self-calls: read artifact metadata, text, diff, comments and versions through the canonical artifact access rules evaluated for the owner (`effective_level` and `user_can_read_thread` for the owner, live on every call); `note` (agent observation with source references); `digest_add`; `message_owner`. An unknown tool name is refused by the loop. There is no write path to artifacts or rules from an event wake, so no turn-bound REST enforcement is needed.
3. **Human conversations stay ordinary agent chats.** The personal agent is a normal agent profile owned by the person; chatting with it uses the instance's configured runtime (sandbox) with the person's authority and the existing interactive approval for writing tools, exactly like the person's default agent. Heavy work ("compile every management artifact about pricing") happens there. Rules are set there through the `personal_agent_rule_set`/`personal_agent_rule_remove` MCP tools, which require interactive approval and record the session's latest human message id server-side as the rule's source.
4. **Durable batches.** One open batch per person (partial unique index). A batch persists its exact event positions at claim, its state (`claimed`, `running`, `done`, `deferred`), dispositions per event (`messaged`, `digest`, `unimportant`, `inaccessible`, `unfinished`) and `retry_at` when deferred. Finalization (dispositions, outbox rows, checkpoint advance to the batch's upper position) is one transaction. A crashed job is retried by the job lease and reruns the same batch; side effects are idempotent (outbox `operation_id` = batch id + sequence, digest item key = batch id + event).
5. **Durable spend reservation.** Table `personal_agent_spend` holds one row per model-call attempt (`attempt_id`, `user_id`, `batch_id`, `reserved_usd`, `actual_usd`, `state` `reserved|settled|unknown`). Admission, under a per-person advisory lock: settled spend this month + outstanding reservations + the new call's upper bound (cap tokens at model price including cache writes) must not exceed `personal_agent.autonomous_budget_usd`. Unknown outcomes keep their reservation. Every call is also recorded through `llm_context` + `trace_generation` into `llm_calls` for reporting.
6. **Mandatory delivery outside the model.** Finalization guarantees an outbox message for every mention and share event in the batch, keyed by the event's `source_ref`, even when the batch was deferred for budget, the wake failed or the agent stayed silent. Delivery rechecks access, thread visibility, account state, feature switch and pause before sending, and tracks each destination (`inbox`, `slack`, `telegram`) separately; an unconfirmed Slack or Telegram send is marked `uncertain`, never resent automatically. Replacing today's mention and share notifications is behind a separate switch `personal_agent_replaces_mention_notifications`, default off.
7. **Silence is recorded, not inferred.** A wake's final model text is never relayed. The person sees a message only through `message_owner`; everything else is a disposition on the batch.
8. **Escalation to a sandbox (PR 3)** dispatches an ordinary agent run on the personal agent with a written brief and read-only intent; it is refused if the run cannot be kept read-only.

## Consequences

- Autonomous wakes are cheap and isolated: no container, no workspace, no ChatManager changes.
- Event wakes cannot be talked into writing anything; the only outward effect is a message to the owner.
- Wakes do not appear as chat conversations; they appear as agent runs (`trigger_kind` `event`, new) with the batch, dispositions, tool calls and cost.
- The "general tier for built-in agents" recommended in proposal v2 is reduced to this worker loop. Another built-in event-driven agent can reuse the job, the batch contract and the spend ledger; a lightweight runtime inside ChatManager remains possible later if interactive cheap chats are needed.
