# Personal Artifact Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every person gets a personal artifact agent that follows the artifacts they interacted with, judges relevance itself with a cheap model and no sandbox, messages them and writes a daily digest.

**Architecture:** Delivered as three PRs. PR 1 (detailed below) records artifact events durably in the same transaction as the change and keeps a per-person follow list; there is no per-follower fan-out, a reader pulls "events on artifacts I follow since cursor". PR 2 adds a lightweight agent runtime, an "event" trigger and a run record (general tier for built-in agents, decided in an ADR first). PR 3 adds the daily digest and sandbox handover. PR 2 and PR 3 are outlined here and get their own detailed plans after the ADR.

**Tech Stack:** Python, FastAPI, SQLAlchemy + Alembic (Postgres only), worker jobs (`jobs_pg`), Typer CLI, MCP foundation tools.

**Spec:** [Personal artifact agent, version 2](https://artifacts.agnes.keboola.dev/p/mxtAIzXhqpczcC0Oa6_KyDJ2) (bilingual design proposal, reviewed by Zdeněk Šrotýř and GPT Astra).

## Global Constraints

- Postgres-only: one Alembic revision after the current `migrations/HEAD` (`0288_drop_empty_analyst_facets` when written), models in `src/models/`, repositories `*_pg.py` registered PG-only in `src/repositories/__init__.py` `_REGISTRY`; a DuckDB app-state instance gets typed `501 requires_postgres_backend` and the PG-only routes are listed in the parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS`.
- No comments in code; no new environment variables; settings are `instance.yaml` keys read with `get_value(...)` on every call and declared in `/admin/server-config` `_KNOWN_FIELDS`.
- Instance switch `personal_artifact_agent` in `app/switches.py`: `kind="bool"`, `default=False`, `effect="live"`, `category="product"`, config key `("features", "personal_artifact_agent_enabled")`. Off means: no events recorded, no follows created, the routes answer `409 personal_artifact_agent_disabled`.
- Per person, auto-follow is ON by default and can be turned off (opt-out).
- Product decisions (Petr Šimeček, 2026-10-13): creating or publishing an artifact follows it; the first follow backfills the last 30 days of comments, replies, mentions and named shares (never opens); digest at 08:00 in the person's time zone (PR 3); Petr owns engineering.
- Settings under `artifacts.follows`: `max_per_user` = 500, `open_expiry_days` = 14, `backfill_days` = 30, `events_retention_days` = 90, `feed_scan_limit` = 1000.
- Follow sources, strongest first: `manual`, `created`, `published`, `share`, `mention`, `comment`, `reply`, `open`. Only `open` expires; any other source on the same artifact clears the expiry.
- Follow states: `active`, `suppressed` (the person unfollowed; only an explicit manual follow clears it), `skipped_limit` (an automatic follow refused at the cap, kept so the person can see what was not followed and why). At the cap a new automatic follow is skipped, never an old one evicted.
- Never follow from, and never serve personal-state routes to: an agent credential (`AgentPrincipal`, an actor dict carrying `principal`/`agent_id`, or a user dict with `pat_kind == "agent_pat"`), admin view-as (`ctx.read_only`), anonymous readers, a signed-in reader whose only access is the public link (`effective_level(ctx.user, artifact)` is None), previews and non-navigation fetches.
- Event audience: `followers` events (version, status, comment) reach people who follow the artifact; `recipient` events (mention, share) reach only `target_user_id`. Every event that names a thread (comment and mention) is re-checked with `user_can_read_thread` at read time; a deleted thread fails closed.
- The feed never returns the caller's own actions (NULL-safe comparison on the human actor) and never an event on an artifact the caller can no longer read; follow lists apply the same access check before returning titles and URLs.
- Delivery window per follow: an event is eligible when `follow.created_at <= event.committed_at` and (`state = active` and not expired) or the event committed before `expires_at`. An explicit unfollow cancels undelivered events for that artifact. Events older than `events_retention_days` are purged; PR 2 shows a gap notice when a person's checkpoint falls behind the oldest retained event.
- Verification: no local test runs (CI runs them). Each task ends with lint, types and the sync-map check locally and the named tests green in CI. A new test only as basic coverage of this new feature or under a named exception (security, non-obvious logic, concurrency, atomicity); the PR description names it. Never assert on copy, markup or hardcoded lists.
- Every user-visible change updates `docs/artifacts.md`, `app/user_docs/artifacts.md`, `GLOSSARY.md` (new term **Follow**, distinct from **Watch**), `docs/feature-flags.md`, and adds `changelog.d/personal-artifact-agent-follows.md`.
- No `Co-Authored-By` trailer and no AI attribution in commits or PR text.

## Review Focus

1. **Two transactions commit out of order** (A takes an id first, B commits first): a reader that already advanced past B still receives A — positions are assigned after commit (Task 2).
2. **Access revoked or a thread hidden between the event and the read:** the event is skipped, nothing about it (title, actor, excerpt) leaks, and the cursor still advances.
3. **Someone unfollows, then comments on the same artifact again:** the follow stays suppressed; a manual follow afterwards clears it.
4. **Concurrent interactions** (open + comment at the same moment, or two follows at the cap): one row, strongest source kept, the cap is never exceeded, no IntegrityError reaches the user.
5. **A feed page whose candidates are all filtered out:** the response is empty but returns an advanced `next_after`, so the reader does not spin on the same rows.

---

## PR 1 — Events and automatic following

### File structure

- Create `src/artifacts/events.py` — event kinds, `record_event` (in-transaction), the position sequencer.
- Create `src/artifacts/follows.py` — follow policy: who, when, expiry, suppression, cap, backfill; the only writer of `artifact_follows`.
- Create `src/artifacts/feed.py` — `authorized_feed` and `authorized_follows`, the one place that applies access checks; REST, CLI, MCP and PR 2's worker all call it.
- Create `src/artifacts/identity.py` — `human_actor(actor) -> tuple[str | None, str | None]` (human user id, agent id) and `is_agent_credential(actor) -> bool`, covering every credential shape listed in Global Constraints.
- Create `src/repositories/artifact_events_pg.py`, `src/repositories/artifact_follows_pg.py`, `src/repositories/personal_agent_settings_pg.py`.
- Create `app/api/artifact_follows.py`, `cli/commands/artifact_follow.py`.
- Create `migrations/versions/<NNNN>_artifact_follows_and_events.py` (+ the `migrations/shipped/` marker per repo convention).
- Modify the files named per task below.
- Tests: `tests/db_pg/test_artifact_follows_pg.py` (service and repository), `tests/db_pg/test_artifact_follows_api_pg.py` (API); reuse the `env` and `seeded_app_both` patterns from `tests/db_pg/test_artifact_watches_pg.py` and `tests/db_pg/test_artifact_watches_api_pg.py`.

Reference only: the parked branch `feat/artifact-auto-follow` (commit "WIP: artifact auto-follow") is an earlier attempt built on watch channels. Do not merge it; borrow nothing that filters relevance.

### Task 1: Schema, models, repositories, switch and settings

**Files:**
- Create: the migration and the three repositories
- Modify: `src/models/artifacts.py`, `src/models/__init__.py`, `src/repositories/__init__.py`, `app/switches.py`, `app/api/admin.py` (`_KNOWN_FIELDS` for the five `artifacts.follows.*` keys)
- Test: `tests/db_pg/test_artifact_follows_pg.py`

**Interfaces:**
- Produces tables:
  - `artifact_events`: `id BIGSERIAL PK` (insert order only, never a cursor), `position BIGINT UNIQUE NULL` (assigned after commit, the cursor), `event_id TEXT UNIQUE NOT NULL` (`evt_…`), `artifact_id` FK artifacts CASCADE, `kind TEXT CHECK IN ('version','status','comment','mention','share')`, `audience TEXT CHECK IN ('followers','recipient')`, `actor_user_id` FK users SET NULL, `actor_agent_id TEXT NULL`, `target_user_id` FK users CASCADE NULL, `thread_id TEXT NULL`, `comment_id TEXT NULL`, `source_ref TEXT NULL` (mention id or grant key, shared with existing mention/share notifications for dedup in PR 2), `detail JSONB NOT NULL DEFAULT '{}'` (`from_version`/`to_version`, `from_status`/`to_status`, `comment_action` in `created|replied|status|deleted`, `level`), `created_at`, `positioned_at NULL`; indexes `(artifact_id, position)`, `(target_user_id, position)`, partial `(id) WHERE position IS NULL`, `(created_at)`.
  - `artifact_follows`: PK `(user_id, artifact_id)`, `source`, `state TEXT CHECK IN ('active','suppressed','skipped_limit')`, `created_at`, `last_interaction_at`, `expires_at NULL`, `state_changed_at`; index `(user_id, state)`.
  - `personal_agent_settings`: `user_id PK` FK users CASCADE, `auto_follow BOOLEAN NOT NULL DEFAULT TRUE`, `backfill_state TEXT NOT NULL DEFAULT 'pending' CHECK IN ('pending','running','done')`, `backfill_done_at NULL`, `digest_local_time TEXT NOT NULL DEFAULT '08:00'`, `timezone TEXT NULL`, `updated_at`.
- Produces repository methods:
  - `ArtifactEventsPgRepository.insert(conn, event: dict) -> str`, `assign_positions(limit: int) -> int`, `candidates_for_user(user_id: str, *, after_position: int, scan_limit: int) -> list[dict]` (UNION of an indexed follower branch and an indexed recipient branch, de-duplicated, ordered by `position`, applying the delivery window from Global Constraints), `purge_older_than(cutoff) -> int`.
  - `ArtifactFollowsPgRepository.user_locks(conn, user_ids: list[str])` (pg advisory xact locks in sorted order), `upsert(conn, *, user_id, artifact_id, source, expires_at, now) -> dict`, `count_active(conn, user_id, now) -> int`, `set_state(conn, *, user_id, artifact_id, state, now) -> bool`, `list_for_user(user_id, *, now, states: tuple[str, ...]) -> list[dict]`.
  - `PersonalAgentSettingsPgRepository.get(user_id) -> dict` (defaults without a row), `update(user_id, **fields) -> dict`, `claim_backfill(conn, user_id) -> bool` (`pending → running`), `finish_backfill(conn, user_id, now)`.
- Produces `src.artifacts.follows.feature_enabled() -> bool` over the switch.

- [ ] **Step 1: Write the tests** — `test_follow_upsert_keeps_strongest_source_and_clears_open_expiry`, `test_suppressed_follow_is_not_recreated`, `test_manual_follow_clears_suppression`.
- [ ] **Step 2: Write the migration, models, repositories, registry entries, switch and settings.**
- [ ] **Step 3: Verify** — `ruff check src app && mypy src/artifacts src/repositories` → no new errors; `python3 scripts/verify_syncmap.py` → passes. CI: the three tests pass.
- [ ] **Step 4: Commit** — `git commit -m "Add artifact events, follows and personal agent settings tables"`

### Task 2: Record events inside the write transactions; commit-safe positions

**Files:**
- Create: `src/artifacts/events.py`, `src/artifacts/identity.py`
- Modify: `src/artifacts/service.py` (`_write_version` :714 for publish, `_delete_version_rows` :3206 for deletion, `set_head` :1381, `_write_settings` :1677 under its existing row lock), `src/repositories/artifact_comments_pg.py` (`create_thread` :83, `add_reply` :274, `set_status`, `delete_thread`, `_insert_mentions` :385 — each gains an `events: list[dict] | None = None` parameter written before its own commit), `app/api/sharing.py` (the two `replace_user_grants(conn, …)` call sites :961 and :1012, using the returned `diff.added`/`diff.raised` tuples), `app/worker/kinds.py` and `services/scheduler/__main__.py` (sequencer job)
- Test: `tests/db_pg/test_artifact_follows_pg.py`

**Interfaces:**
- Consumes: Task 1 repositories.
- Produces:
  - `record_event(conn, *, artifact_id: str, kind: str, audience: str, actor: Any, target_user_id: str | None = None, thread_id: str | None = None, comment_id: str | None = None, source_ref: str | None = None, detail: dict | None = None) -> str | None` — None when the switch is off; resolves `actor` with `human_actor`.
  - `assign_positions() -> int` — under one advisory lock, stamps `position = nextval(artifact_event_position_seq)` on committed rows with `position IS NULL` ordered by `id`; runs as job `artifact-event-sequence` enqueued after each committing write (`idempotency_key="artifact-event-sequence"`) and every minute from the scheduler as a safety net. Only positioned rows are readable, so a late-committing transaction always gets a later position.
  - `human_actor(actor: Any) -> tuple[str | None, str | None]`, `is_agent_credential(actor: Any) -> bool`.

- [ ] **Step 1: Write the tests** — `test_status_event_only_on_real_transition` (draft→final: one event, `detail == {"from_status": "draft", "to_status": "final"}`; final→final: none), `test_reply_event_carries_thread_reply_and_human_actor`, `test_mention_and_share_events_are_recipient_only`, `test_event_rolls_back_with_the_write` (force the version insert to fail after `record_event`; no event row remains — exception: atomicity), `test_out_of_order_commit_gets_later_position` (open two connections, commit the second insert first, run `assign_positions` between commits; the first event's position is greater — exception: concurrency).
- [ ] **Step 2: Implement `events.py`, `identity.py`, the repository parameters and the sequencer.**
- [ ] **Step 3: Verify** — lint, types, sync-map as in Task 1; CI green.
- [ ] **Step 4: Commit** — `git commit -m "Record artifact events atomically with each change"`

### Task 3: Automatic follows from interaction

**Files:**
- Create: `src/artifacts/follows.py`
- Modify: `src/artifacts/service.py` (inside the transactions of `_create_uploaded` :1110 and `_write_version` :714), `src/repositories/artifact_comments_pg.py` (author and mentioned users, same transactions as Task 2), `app/api/sharing.py` (named users in `diff.added`/`diff.raised`), `app/api/artifacts_reader.py` (`head_document` :2163)
- Test: `tests/db_pg/test_artifact_follows_pg.py`

**Interfaces:**
- Consumes: Task 1 repositories, `human_actor`/`is_agent_credential` (Task 2).
- Produces: `follow_from_interaction(conn, *, user_ids: list[str], artifact_id: str, source: str, actor: Any, now: datetime | None = None) -> dict[str, str]` returning per user one of `followed | refreshed | suppressed | skipped_limit | disabled | skipped_agent`. It takes `user_locks` for all `user_ids` in sorted order, checks the switch, `auto_follow`, state and cap (refreshing an existing follow never counts against the cap), and enqueues `artifact-follow-backfill` for users whose `backfill_state` is `pending`. `follow_manual(user_id, artifact_id)` and `unfollow(user_id, artifact_id)` use the same locks.
- Reader hook: in `head_document` only, after the document is resolved, only when `sec-fetch-mode == "navigate"`, `sec-fetch-dest == "document"`, no `Sec-Purpose`/`Purpose: prefetch` header, `ctx.actor` is a human, not `ctx.read_only`, and `effective_level(ctx.user, artifact)` is not None. It records source `open` only; it never provisions anything or runs backfill inline. This follows the navigation guard already used at `app/api/artifacts_reader.py:3549`; a reader-page POST is not possible because the document runs in a sandbox whose requests carry `Origin: null`, which `require_own_origin` refuses. The PR description names this write-on-GET and its guards for reviewers. Failures are logged and never fail the page.

- [ ] **Step 1: Write the tests** — `test_comment_creates_follow_for_author_and_mentioned`, `test_creator_and_publisher_follow`, `test_open_follow_expires_unless_reinforced`, `test_agent_credentials_never_create_follows` (all three credential shapes — security), `test_public_link_only_reader_does_not_follow` (security), `test_cap_skips_and_records_skipped_limit` (overlay `max_per_user: 2`), `test_concurrent_follows_respect_cap` (exception: concurrency).
- [ ] **Step 2: Implement `follows.py` and the hooks.**
- [ ] **Step 3: Verify** — lint, types, sync-map; CI green.
- [ ] **Step 4: Commit** — `git commit -m "Follow artifacts automatically from interaction"`

### Task 4: Backfill the last 30 days, once per person, resumably

**Files:**
- Modify: `src/artifacts/follows.py`, `app/worker/kinds.py` (register `artifact-follow-backfill` on `LIGHT_LANE`, like `artifact-watch-deliver` :2510; add its `JOB_POSTURE` entry)
- Test: `tests/db_pg/test_artifact_follows_pg.py`

**Interfaces:**
- Produces: `backfill_follows(user_id: str, *, days: int, now: datetime) -> int`. `claim_backfill` moves `pending → running`; the job upserts follows newest-first from `artifacts.owner_user_id`/`created_at` (`created`), comment thread and reply authors (`comment`/`reply`), `artifact_comment_mentions.mentioned_user_id` (`mention`) and `artifact_user_grants.user_id`/`assigned_at` (`share`), skipping unreadable, trashed and suppressed artifacts and stopping at the cap; `finish_backfill` runs in the same transaction as the last upsert. Upserts are idempotent, so a job retried after a crash (state still `running`) simply repeats; the scheduler re-enqueues `running` states older than one hour. Historical comments do not record whether an agent wrote them; artifacts with `created_by_agent_id` are excluded, comments are taken as the human author's (documented).

- [ ] **Step 1: Write the test** — `test_backfill_takes_30_days_once_and_survives_retry` (10-day-old comment followed, 40-day-old not; a second run with state `running` adds nothing new).
- [ ] **Step 2: Implement and register the job.**
- [ ] **Step 3: Verify** — lint, types, sync-map; CI green.
- [ ] **Step 4: Commit** — `git commit -m "Backfill follows from the last 30 days"`

### Task 5: Authorized feed and follows over REST, CLI and MCP

**Files:**
- Create: `src/artifacts/feed.py`, `app/api/artifact_follows.py`, `cli/commands/artifact_follow.py`
- Modify: `app/main.py`, `app/api/mcp/foundation_tools.py` (incl. `FOUNDATION_TOOL_NAMES`), `src/audit_events.py`, `src/audit_posture.py`, the endpoint coverage classification (`_COHORT`/`_EXEMPT`), the PG-only parity sweep exemptions, the OpenAPI snapshot and generated TypeScript schema, `docs/api-reference.md`, `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-publisher/references/tools.md`, `docs/c4/` if the checker or the model needs the new feed component
- Test: `tests/db_pg/test_artifact_follows_api_pg.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `authorized_feed(user: dict, *, after: int, limit: int) -> dict` → `{events: [...], next_after: int}`. Scans at most `feed_scan_limit` candidates, authorizes per distinct artifact and per distinct thread once per call, drops own actions, returns `next_after` = last scanned position even when every candidate was dropped.
  - `authorized_follows(user: dict, *, now) -> dict` → `{follows: [{artifact_id, title, url, source, state, expires_at}], count, limit, skipped: [...]}` with the same access check before any title or URL is returned.
  - Routes (all refuse agent credentials with `403 follow_requires_user_credential`, reads included): `GET /api/me/artifact-follows`, `POST /api/me/artifact-follows {artifact}` (manual, clears suppression), `DELETE /api/me/artifact-follows/{artifact_id}` (unfollow, cancels undelivered events), `GET /api/me/artifact-events?after=&limit=` (1..200, default 50), `GET|PATCH /api/me/personal-agent/settings` (`auto_follow`, `digest_local_time`, `timezone`).
  - CLI: `agnes artifact follow list|add <link>|remove <link>|settings [--auto-follow on|off] [--digest-time HH:MM] [--timezone TZ]`, `agnes artifact events [--after N] [--limit N] [--json]`. MCP: `artifact_follow_list`, `artifact_follow_add`, `artifact_follow_remove`, `artifact_events`, `personal_agent_settings`.
  - Audit: `artifact.follow.add`, `artifact.follow.remove`, `personal_agent.settings.update` in `CATALOG` through `log_safe`; the two GET routes declared with an explicit read posture, not a blanket exemption.

- [ ] **Step 1: Write the tests** — `test_feed_excludes_own_actions_and_unreadable_artifacts` (security), `test_feed_hides_events_on_hidden_or_deleted_threads` (mention included — security), `test_recipient_events_reach_only_the_recipient` (security), `test_feed_advances_past_fully_filtered_pages` (Review Focus 5), `test_unfollow_cancels_undelivered_events`, `test_agent_credential_refused_on_reads`, `test_feature_off_answers_409`.
- [ ] **Step 2: Implement the service, routes, CLI, MCP and the integration checklist above.**
- [ ] **Step 3: Verify** — lint, types, `python3 scripts/verify_syncmap.py`, `python3 scripts/c4.py generate` when the model changes, `pnpm --dir web check` if the generated schema changed; CI green.
- [ ] **Step 4: Commit** — `git commit -m "Expose artifact follows and the event feed over REST, CLI and MCP"`

### Task 6: Retention, documentation, changelog

**Files:**
- Modify: `services/scheduler/__main__.py` (daily purge of events older than `events_retention_days`), `docs/artifacts.md` (section *Follows and the event feed* next to *Watches*), `app/user_docs/artifacts.md`, `GLOSSARY.md` (**Follow**: a person's interest in an artifact, created by interaction or by hand, expiring only when it came from opening; **Watch** stays the delivery subscription), `docs/feature-flags.md`, `changelog.d/personal-artifact-agent-follows.md` (`### Added`)
- Test: none new (purge is a single repository call covered by Task 1's repository tests running in CI)

- [ ] **Step 1: Implement the purge and write the docs.**
- [ ] **Step 2: Verify** — `python3 scripts/verify_syncmap.py`; doc guards `tests/test_changelog_integrity.py tests/test_document_links.py` green in CI.
- [ ] **Step 3: Commit** — `git commit -m "Document follows and the event feed"`

### PR 1 hand-off

Open a ready PR with the switch default off. Body: what changes for users (nothing until the switch is on; then follows and a feed), why, the test exception per test, the write-on-GET with its navigation guards, and that PR 2 reads through `authorized_feed`, never the repository.

---

## PR 2 — Lightweight personal agent (outline; detailed plan after the ADR)

1. **ADR first** (`docs/adr/`): general tier for built-in agents — lightweight runtime integrated with `agent_response`, persisted runtime choice per session, `SandboxProvider`/ChatManager contract changes (no workspace, no sandbox lifecycle), `event` trigger origin beside `schedule`, run record for every run including silent ones. Decide how budget reservation joins the broker's ledger.
2. Personal agent binding (PG-only, unique per owner, not `is_default`), lazy provisioning on the first supported interaction (even when auto-follow is off or a follow was skipped) or first chat, pause.
3. Lightweight runtime: Messages tool loop on the agent's pinned Haiku-class model via the instance provider (anthropic or vertex), caps per wake (3 model calls, 6 tool calls, 10 000 input / 1 000 output tokens, 60 s), atomic budget reservation (USD 2 per person per month autonomous; 4 wakes a day including one reserved digest slot).
4. Event trigger and consumption contract: per-person checkpoint (last consumed position); a run claims a fixed batch (checkpoint, upper position] with a unique batch id and a lease, persists the batch and the run atomically, and advances the checkpoint only when the run finishes; a crashed run resumes its persisted batch; budget refusal or pause never advances the checkpoint. A sweeper enqueues people whose newest readable position exceeds their checkpoint (the feed is durable, so a lost enqueue only delays). Gap notice when the checkpoint is older than retention.
5. Tools by trigger, enforced server-side per turn: event turns read / remember / digest-add / message-owner only; human turns may comment, create and edit what was asked. Pinned rules with version and source message; observations separate.
6. `message_owner` tool with a durable outbox (Agnes by default, Slack/Telegram when linked), dedup by operation id and the event's `source_ref`; mentions and shares are high priority and never silent; today's mention and share notifications switch off for people with the agent on only after delivery is verified with an exhausted budget and a paused agent.
7. Security tests: planted instruction gains no write and changes no rule; revoked access never reaches context or a delayed message.

## PR 3 — Digests and heavy work (outline)

1. Daily digest at 08:00 in the person's time zone (`personal_agent_settings.digest_local_time`, `timezone`) as a scheduled trigger; empty day = no model call; "N changes judged unimportant" with an expandable list and a "report missed change" action.
2. Sandbox handover: one child run, depth one, inherits caller identity, trigger, permitted operations and remaining budget; event-triggered children are read-only or refused.
