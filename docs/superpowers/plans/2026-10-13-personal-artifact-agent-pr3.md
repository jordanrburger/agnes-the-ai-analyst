# Personal Artifact Agent — PR 3 Implementation Plan (daily digest, agent page, suggested chat)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development or superpowers:executing-plans. Steps use `- [ ]`.

**Goal:** Each person with an active personal agent gets one daily digest at their local time listing what the agent parked plus the changes it judged unimportant; a web page shows the agent, its rules, wakes and digests and lets the person report a missed change; heavy work is offered as a prefilled chat, never started autonomously.

**Architecture:** Builds on PR 2 (ADR 0013). The digest is **deterministic**: the agent already wrote a short summary for each parked item at wake time (with its source dependencies), so the digest makes no model call, needs no budget and cannot be contaminated by later revocation beyond per-item checks. A daily step in the sweep claims, per person, the pending digest items and the dispositions recorded since the previous digest into one `personal_agent_digests` row and delivers a short notification linking to the new page `/me/personal-agent`, which renders the full digest with access rechecked on every read.

**Spec:** proposal v2, ADR 0013 (§8 updated in Task 4), PR 1 and PR 2 plans.

## Global Constraints

- Behind `personal_artifact_agent`. A new Switch `personal_agent_digest` (bool, default true, effect live, category product, config key `("features","personal_agent_digest_enabled")`) turns the daily digest off; documented in `docs/feature-flags.md`.
- Postgres-only; one Alembic revision after the current `migrations/HEAD` (rewrite HEAD, add the `migrations/shipped/` marker); repos registered PG-only with `*_repo()` factories; models registered; no code comments; no env vars.
- Scheduling: digest time `personal_agent_settings.digest_local_time` (default `08:00`) in `personal_agent_settings.timezone` (IANA, default `UTC`). Each digest row persists `timezone`, `local_date` and `cutoff_at` (UTC). A person is due when no row exists for today's local date and the local wall time is at or after the digest time; a nonexistent local time (spring forward) is due at the first valid time after it; the repeated hour (fall back) is deduplicated by the unique `(user_id, local_date)`. After downtime only today's digest is produced (older pending items roll into it). A paused agent produces no digest; on resume the next due digest covers everything since the previous one. A timezone change applies from the next local date.
- What a digest covers: digest items in state `pending` claimed atomically (`pending → claimed` with the digest id) and the disposition log since the previous digest. PR 2 dispositions live in a mutable JSONB on batches; Task 1 adds an append-only `personal_agent_dispositions(id, user_id, batch_id, event_id, disposition, recorded_at, digest_id NULL)` written by `finalize` (one row per terminal disposition) and claimed by `digest_id`. `unimportant` and `inaccessible` are counted; `unfinished` is not terminal and never appears.
- An empty day (no items, no dispositions) writes a bookkeeping row with state `empty` and sends nothing.
- Delivery: the digest uses the PR 2 outbox through a digest origin (`personal_agent_outbox.intent_id` nullable, new nullable `digest_id` UNIQUE, CHECK exactly one of the two). Digests bypass `max_messages_per_day`. Items are marked `delivered` only after the durable inbox insert. Fix the PR 2 delivery gap Astra found: an inbox destination left `uncertain` by a crash is reconciled by its stable inbox event key (the insert is idempotent on that key), and each destination resumes independently.
- Reads: the page and `GET /api/me/personal-agent/digests[/{id}]` recheck every item's deps on each read; an item whose deps fail is shown only as "1 item no longer available".
- Missed changes: `POST /api/me/personal-agent/missed {event_id}` accepted only when the event belongs to one of the caller's dispositions; unique `(user_id, event_id)`; counted in `GET /api/me/personal-agent`.
- Suggested chat: `message_owner` gains `suggest_chat` (≤ 500 characters, plain text). Delivery builds `/chat?agent=<urlencoded slug from the binding>&q=<urlencoded text>` server-side (the existing chat page prefills `q` without sending and starts the selected agent; never include `artifact` or `session`). Opening the link creates a session but runs no turn until the person sends; the normal interactive authorization and approval policy then applies. The draft is labelled as the agent's suggestion.
- Tests: CI only; basic coverage + named exceptions. No `Co-Authored-By`, no AI attribution.
- Sync-map: typed response models; triple-surface `_COHORT` classification; `FOUNDATION_TOOL_NAMES` for new MCP tools; audit catalog, read postures and `JOB_POSTURE`; API reference; OpenAPI snapshot + `pnpm gen:api`; C4 (`python3 scripts/c4.py check`/`generate`); `docs/artifacts.md`, `app/user_docs/artifacts.md` and `agents.md`, `GLOSSARY.md` (Digest), `changelog.d/personal-artifact-agent-digest.md`.

## Review Focus

1. **DST:** Europe/Prague at 02:30 on the spring-forward date and at 02:30 on the fall-back date → exactly one digest each local date.
2. **Access revoked between parking and digest:** the item is not rendered and is counted "no longer available"; the digest still arrives.
3. **Crash after the digest row is written, before delivery:** the retry reuses the row and the outbox reference; one notification arrives.
4. **Missed report for an event that is not the caller's:** `404`, nothing recorded.
5. **A planted instruction makes the agent suggest a harmful request:** it is only prefilled text in the composer; no turn runs until the person sends it.

### Task 1: Disposition log, digest schema, composer

**Files:** migration; `src/models/personal_agent.py`; `src/repositories/personal_agent_digests_pg.py` (+ dispositions); `src/personal_agent/batches.py` (`finalize` appends disposition rows); `src/personal_agent/digest.py`; `app/switches.py`; `docs/feature-flags.md`.

**Interfaces:** tables `personal_agent_dispositions` (above), `personal_agent_digests(id PK pdg_…, user_id, local_date DATE, timezone, cutoff_at, state composing|ready|delivered|empty, claim_token, created_at, delivered_at)` unique `(user_id, local_date)`, `personal_agent_missed_reports(id, user_id, event_id, created_at)` unique `(user_id, event_id)`; outbox change (above). `due_users(now) -> list[tuple[str, date, str]]`, `claim_digest(user_id, local_date, tz, claim) -> dict` (one transaction: insert row, claim items and dispositions, set state `ready` or `empty`, stage the outbox row when ready; a stranded `composing` row older than 15 minutes is taken over by a new claim token), `render(digest_id, user) -> dict` (rechecks deps).

- [ ] Tests: `test_one_digest_per_local_date_across_dst` (both transitions), `test_empty_day_records_empty_and_sends_nothing`, `test_digest_claims_items_and_dispositions_once` (concurrency).
- [ ] Implement; verify lint/types/sync-map; commit "Record dispositions and compose the daily digest".

### Task 2: Scheduling, delivery fixes, API, CLI, MCP

**Files:** `src/personal_agent/batches.py` (sweep enqueues `personal-agent-digest` with `idempotency_key=f"personal-agent-digest:{user_id}:{local_date}"`), `app/worker/kinds.py` (`takes_claim=True`, `JOB_POSTURE`), `src/personal_agent/delivery.py` (digest origin, inbox reconciliation by event key, independent destination resume, digest bypasses the daily cap), `app/api/artifact_follows.py` (`GET /api/me/personal-agent/digests`, `GET /api/me/personal-agent/digests/{id}`, `POST /api/me/personal-agent/missed`), CLI `agnes personal-agent digests [ID]` and `agnes personal-agent missed EVENT_ID`, MCP `personal_agent_digests`, `personal_agent_report_missed`, audit/posture/cohort/foundation names, API reference, OpenAPI + `pnpm gen:api`.

- [ ] Tests: `test_digest_drops_revoked_items_on_read`, `test_digest_retry_delivers_once`, `test_inbox_uncertain_is_reconciled_by_event_key`, `test_missed_report_only_for_own_events`.
- [ ] Implement; verify; commit "Deliver the daily digest and record missed changes".

### Task 3: Agent page and suggested chat

**Files:** React page `/me/personal-agent` (read `web/src/patterns/README.md`, `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-decisions.md` and `docs/frontend-spa.md` first; route file + `web/pages/<page>.json` with `"spa": true, "legacy": false`; archetype `SettingsArea` or `DetailPage` from the catalogue; sections: status and month spend, pause/resume, auto-follow, digest time and time zone, rules (list, remove), latest wakes with disposition counts, digests with items and a "Report a missed change" button per unimportant entry (POST)); `src/personal_agent/wake.py` + `src/personal_agent/prompt.py` (`suggest_chat` in the `message_owner` tool schema and handler); `src/personal_agent/delivery.py` (link construction).

- [ ] Tests: `test_suggest_chat_link_is_built_server_side_without_session` (security), `test_suggest_chat_is_length_limited`; page tests only as the frontend rules require (no markup/copy assertions).
- [ ] Implement; verify (`pnpm --dir web check`); commit "Add the personal agent page and suggested chats".

### Task 4: ADR, docs, changelog

- [ ] Update ADR 0013 §8: autonomous sandbox handover is refused (the runtime cannot keep an owner-authority sandbox read-only by instruction); heavy work is offered as a prefilled chat. Update `docs/artifacts.md`, `app/user_docs/artifacts.md`, `app/user_docs/agents.md`, `GLOSSARY.md`, `changelog.d/personal-artifact-agent-digest.md`, C4; run `scripts/verify_syncmap.py` and `scripts/c4.py check`; commit "Document the digest, agent page and suggested chats".
