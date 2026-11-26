# Brain Pages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show company memory as Brain pages (a Brain space with area artifacts and topic pages) that people read, comment on and approve, while memory items stay the truth behind them.

**Architecture:** A new package `src/brain_pages/` assigns memory items to areas and topics (one structured model call), renders each topic as Markdown (summary of at most 3 lines, one statement per item, What changed, Sources) and publishes it as the system identity `brain@system.local` through `ArtifactsService`/`ArtifactPagesService`. Comments on Brain artifacts become memory signals through the existing item-report path; a settle job posts the outcome back to the thread. A Domain Owner panel on Brain pages lists pending proposals the viewer may decide and calls the existing proposal decision route.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy Core on Postgres (Alembic), worker jobs + scheduler, React (web/), pytest.

**Spec:** `docs/superpowers/specs/2026-11-24-brain-pages-design.md` (read it first; Part 2 is the contract). Prior experiment: branch `mj/brain-lab`, `src/brain_artifacts.py` (assignment prompt, `render_topic`, `_publish`, `_create_space`): port ideas, not code wholesale.

## Global Constraints

- One rollout switch `brain_pages`: `purpose="rollout"`, `default=False`, `config_keys=("features","brain_pages")`, `editable=True`, `category="product"`, `effect="live"`, `issue=8165`, `introduced="<merge date>"`. Every new job, route, hook and UI checks it.
- System identity email `brain@system.local`, display name `Agnes Brain`.
- Summary: at most 3 lines, marked as written by Agnes.
- A statement is one memory item's statement, word for word. No other unbacked text on a page except the summary and fixed labels.
- Sources show the person's name, the date and their own words to every reader. The conversation link is checked per viewer at click time (only the session owner and transcript readers get through).
- Only the system identity publishes Brain artifacts. People never get Editor on them.
- A page never shows an item to someone who would not receive it in a session.
- Pending proposals are never page content; only people who may decide them see them.
- New state is Postgres-only (CLAUDE.md rule 4), config via `instance.yaml` (rule 5), versions only through `ArtifactsService` (rule 12), glossary words (rule 17), no code comments (rule 2), one `changelog.d/` fragment (rule 3).
- Brain rules: `.claude/rules/brain.md` (prove it as a non-admin second person; same judge; ask before a paid run over $100).

## Review Focus

1. **Domain-only sharing.** An item with scope `all` whose domains are shared only with group Finance must appear only in the Finance audience artifact, never in the everyone artifact (test in Task 3).
2. **Unexpressible audiences.** An item with `narrowed_by` (group scope intersecting domain groups), `admins_only`, or SharePoint per-person gating is on no shared page and is counted as "off pages" (test in Task 3).
3. **Comment that does not map to one statement.** A quote spanning two statements, or matching none, is handled as a page-level comment, not dropped and not attached to the wrong item (test in Task 7).
4. **Guest or system comments.** A comment without `user_id`, or by `brain@system.local` itself (Agnes's own replies), creates no signal (test in Task 7).
5. **Publish race.** When a page's head moved since the sync read it (`409 base_not_head`), the sync re-reads and republishes once, never overwrites blindly, and never loops (test in Task 6).

---

### Task 1: Switch, system identity, changelog

**Files:**
- Modify: `app/switches.py` (append `Switch(name="brain_pages", …)` to `SWITCHES`, values in Global Constraints; description says what On/Off does and that it is Postgres-only)
- Modify: `src/service_accounts.py:43` (`SYSTEM_IDENTITY_EMAILS` add `"brain@system.local"`)
- Modify: `app/auth/system_users.py` (add `BRAIN_USER_EMAIL`, `BRAIN_USER_NAME`, `ensure_brain_user(conn=None) -> dict`, modelled on `ensure_agnes_instance_user` at line 110)
- Create: `changelog.d/8165-brain-pages.md` (### Added)
- Test: `tests/test_switches.py` (registry fields pass), `tests/test_account_kinds.py`, `tests/db_pg/test_users_contract.py`

**Interfaces:**
- Produces: `ensure_brain_user(conn=None) -> dict` (user row with `id`, `email`); `switch_value("brain_pages") -> bool`.

- [ ] **Step 1:** Add to `tests/test_account_kinds.py` a case asserting `brain@system.local` is a system identity (`is_system_identity`), and to `tests/db_pg/test_users_contract.py` that `ensure_brain_user()` twice returns the same `id`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_account_kinds.py tests/db_pg/test_users_contract.py -q`; expect FAIL (name not defined).
- [ ] **Step 3:** Implement the switch, the email constant and `ensure_brain_user`; write the changelog fragment.
- [ ] **Step 4:** Run the two tests plus `tests/test_switches.py`; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: switch and Agnes Brain system identity`.

### Task 2: Postgres state and repository

**Files:**
- Create: `migrations/versions/0642_brain_pages.py` (`revision="0642_brain_pages"`, `down_revision="0641_chat_card_facts"`; renumber with `scripts/dev/renumber_migration.py` if main moved), update `migrations/HEAD`, add marker in `migrations/shipped/` per `docs/migrations.md`
- Create: `src/models/brain_pages.py`
- Create: `src/repositories/brain_pages_pg.py` (`BrainPagesPgRepository`)
- Modify: `src/repositories/__init__.py` (`_REGISTRY["brain_pages"] = {PG: (...)}`, `__all__`, factory `brain_pages_repo()`)
- Test: `tests/db_pg/test_brain_pages_pg.py` (uses `pg_engine_with_schema`)

**Tables** (all Postgres-only):
- `brain_areas(id text pk, slug text unique, title text, audience_key text, artifact_id text null, created_at, retired_at null)`: one row per (area, audience).
- `brain_topics(id text pk, area_slug text, slug text, title text, page_id text null, created_at, moved_to_topic_id text null)`; unique `(area_slug, slug)`.
- `brain_assignments(item_id text pk, topic_id text fk, section_key text, assigned_at)`.
- `brain_restructures(id, kind text check in ('rename','split','merge','move'), from_ids jsonb, to_ids jsonb, reason text, requested_by_thread_id text null, applied_at, reverted_at null)`.
- `brain_comment_links(thread_id text pk, artifact_id text, page_id text, kind text check in ('statement','page','structure'), item_id text null, signal_id text null, proposal_id text null, state text check in ('open','replied'), created_at, replied_at null)`.
- `brain_page_state(page_id text pk, statements_hash text, summary text, published_revision int)`: lets the sync skip unchanged pages and keep the summary.

**Interfaces:**
- Produces on `BrainPagesPgRepository`: `areas() -> list[dict]`, `upsert_area(*, slug, title, audience_key) -> dict`, `set_area_artifact(area_id, artifact_id) -> None`, `topics(area_slug=None) -> list[dict]`, `upsert_topic(*, area_slug, slug, title) -> dict`, `set_topic_page(topic_id, page_id) -> None`, `assignment(item_id) -> dict|None`, `assign(item_id, topic_id, section_key) -> None`, `assignments_for_topic(topic_id) -> list[dict]`, `record_restructure(...) -> dict`, `link_comment(...) -> bool` (False if `thread_id` exists), `open_comment_links(limit) -> list[dict]`, `mark_link(thread_id, *, signal_id=None, proposal_id=None, state=None) -> None`, `page_state(page_id) -> dict|None`, `save_page_state(page_id, *, statements_hash, summary, published_revision) -> None`.

- [ ] **Step 1:** Write `tests/db_pg/test_brain_pages_pg.py` with: `test_assign_is_idempotent` (assign twice, one row), `test_link_comment_once` (second `link_comment` with same thread returns False), `test_topic_unique_per_area`, `test_page_state_roundtrip`.
- [ ] **Step 2:** Run it; expect FAIL (no table).
- [ ] **Step 3:** Write migration, model, repo, registry entry.
- [ ] **Step 4:** Run it and `tests/test_backend_split_guard.py`; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: Postgres state`.

### Task 3: Audience of an item

**Files:**
- Create: `src/brain_pages/__init__.py`, `src/brain_pages/audience.py`
- Test: `tests/brain_pages/test_audience.py`

**Interfaces:**
- Consumes: `DomainSharing.load().describe(audience=item["scope"], domain_ids=item["domain_ids"]) -> SharedWith` (`src/corporate_memory/sharing.py:46/63/76`); SharePoint gating via `src/sharepoint_access/dependencies.file_sets(SubjectKind.MEMORY_REVISION, [memory_revision_subject_id(item)])`.
- Produces: `@dataclass(frozen=True) class Audience: key: str; everyone: bool; group_ids: tuple[str, ...]` and `audience_of(item: Mapping, sharing: DomainSharing) -> Audience | None` (None = off pages). `key` is `"everyone"` or `"groups:" + ",".join(sorted(group_ids))`.

Rules: `kind="everyone"` and no `narrowed_by` → everyone; `kind="groups"` and no `narrowed_by` → those groups; `admins_only`, any `narrowed_by`, or non-empty/unknown SharePoint file set → None.

- [ ] **Step 1:** Tests: `test_scope_all_domain_everyone` → key `"everyone"`; `test_scope_all_domain_finance_only` → key `"groups:<finance>"`, `everyone is False` (Review Focus 1); `test_narrowed_scope_off_pages` → None; `test_admins_only_off_pages` → None; `test_sharepoint_gated_off_pages` → None (Review Focus 2). Use a fake `DomainSharing`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/brain_pages/test_audience.py -q`; expect FAIL.
- [ ] **Step 3:** Implement `audience_of`.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: audience of an item`.

### Task 4: Assignment of items to areas and topics

**Files:**
- Create: `src/brain_pages/assign.py`
- Test: `tests/brain_pages/test_assign.py`

**Interfaces:**
- Consumes: `build_memory_extractor()` (`src/corporate_memory/llm_client.py:144`), `extract_json(prompt, max_tokens, json_schema, schema_name, system=None, ...) -> dict`, wrapped in `llm_context(workload="corporate_memory", purpose="brain_pages_assign", subject_id=...)`; repo from Task 2.
- Produces: `assign_items(items: list[dict], *, structure_requests: list[str]) -> AssignResult` where `AssignResult(assigned: dict[str, tuple[str, str]], new_topics: list[dict], restructures: list[dict])` maps `item_id -> (area_slug, topic_slug)`. Constants `ASSIGN_BATCH = 40`, `MIN_TOPICS_FOR_AREA = 3`, `GENERAL_AREA = "general"`.

Behaviour: only items without an assignment, or whose statement changed topic meaningfully per a requested restructure, are sent; already assigned items keep their topic. The model sees existing areas and topics with item counts and open structure requests, and may return restructures (`rename|split|merge|move` with reason). An area with fewer than `MIN_TOPICS_FOR_AREA` topics is placed under `general` until it reaches the minimum, then its topics move (recorded as `move` restructures). Port `ASSIGN_SCHEMA`/prompt shape from `mj/brain-lab` `_ask_assignments`, adding the area level.

- [ ] **Step 1:** Tests with a fake extractor: `test_assigned_items_keep_topic` (pre-assigned item is not sent), `test_new_area_waits_in_general` (2 topics → `general`), `test_area_promoted_at_three_topics` (third topic → three `move` restructures), `test_structure_request_passed_to_model` (prompt contains the request text), `test_batches_of_40` (85 items → 3 calls).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: assign items to areas and topics`.

### Task 5: Rendering and summary

**Files:**
- Create: `src/brain_pages/render.py`, `src/brain_pages/summary.py`
- Test: `tests/brain_pages/test_render.py`, `tests/brain_pages/test_summary.py`

**Interfaces:**
- Consumes: item rows, `memory_items_repo().list_revisions(item_id, reader=...)` for superseded text, retired items, evidence rows (person name, date, quote, source kind, `source`/`thread_id`).
- Produces:
  - `render_topic(topic: dict, items: list[dict], *, summary: str, changes: list[dict], evidence: dict[str, list[dict]], evidence_url: Callable[[str, int], str]) -> str` (Markdown).
  - `render_area_overview(area: dict, topics: list[dict], changes: list[dict]) -> str`; `render_space_home(areas: list[dict], changes: list[dict], open_suggestions: int) -> str`.
  - `statements_hash(items: list[dict]) -> str` (sha256 over sorted `(id, current_revision, statement)`).
  - `summarize(topic_title: str, statements: list[str]) -> str` (model call, `purpose="brain_pages_summary"`), `clip_summary(text: str) -> str` (at most 3 lines, at most 400 chars).

Page shape (fixed labels): title; summary block labelled "Summary written by Agnes"; `## Current knowledge`; one `### <item title>` heading per item with the statement verbatim and a sources line `[S1]`; `## What changed` (superseded revisions and retired items, newest first, with the correction's source); `## Sources` table: Ref, Who, When, What happened, Their words, Conversation (`evidence_url(item_id, revision)` link text "open").

- [ ] **Step 1:** Tests: `test_statement_verbatim` (statement text appears exactly once, under its own `###`), `test_superseded_text_in_what_changed` (revision 1 text appears only under `## What changed`, revision 2 under `## Current knowledge`), `test_no_unbacked_text` (every non-label line in Current knowledge equals an item statement or a sources line), `test_sources_show_name_date_quote`, `test_clip_summary_three_lines` (5-line input → 3 lines), `test_hash_changes_on_revision`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: render topic pages and summaries`.

### Task 6: Publishing sync job

**Files:**
- Create: `src/brain_pages/sync.py`
- Modify: `app/worker/kinds.py` (register `brain-pages-sync`: `lane=LIGHT_LANE`, `lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S`, `retry_in_seconds=None`, lazy-import handler), `tests/test_worker_kinds.py`, `docs/jobs-classification.md`
- Modify: `services/scheduler/__main__.py` (`_ENQUEUE_BODIES["brain-pages-sync"]` with idempotency key, `_brain_pages_sync_schedule()` "every 5m", None unless Postgres, memory on and `switch_value("brain_pages")`)
- Test: `tests/db_pg/test_brain_pages_sync_pg.py`, `tests/test_scheduler_brain_pages_row.py` (pattern: `tests/test_scheduler_corporate_memory_improve_row.py`)

**Interfaces:**
- Consumes: Tasks 1–5; `Spaces.enable`, `Spaces.put_member` (`src/artifacts/spaces.py:117/180`); `ArtifactsService.create` (service.py:1647) and `submit_version` (1878); `ArtifactPagesService.create` (pages.py:346) and `.publish(..., base_version=...)` (513); `app.services.library_sharing.set_shares(resource_type="artifact", resource_id, group_ids, actor_id, is_admin=True)` (`"everyone"` = `EVERYONE_TARGET_ID`).
- Produces: `sync(*, now: datetime | None = None) -> dict` with counts `{items, off_pages, areas, topics, published, unchanged, restructures}`; `run_sync_job(payload: dict) -> dict`. Payload `{"full": true}` re-renders every page; payload `{"revert_restructure": "<id>"}` (admin-enqueued via `agnes admin jobs enqueue`) restores the previous assignments, sets `reverted_at` and republishes; `page_url_for_item(item_id: str) -> str | None`.

Behaviour: load active org items → `audience_of` → `assign_items` → for each (area, audience) ensure the area artifact exists, is in the Brain space, and its sharing equals the audience (recompute every run, so domain sharing changes propagate) → for each topic with a changed `statements_hash` regenerate summary and publish; otherwise skip. Restructures: old page gets a one-line pointer to the new page and stays. Space home: the home artifact is shared with everyone and lists only everyone-audience areas, their changes and their open-suggestion count; restricted area artifacts are space members, which the space index shows only to readers who can open them (my call, spec §1 left it to the builder). On `409 base_not_head`: re-read head once and retry; if it fails again, log and continue with the next page (Review Focus 5).

- [ ] **Step 1:** Tests (Postgres, fake extractor): `test_first_sync_creates_space_areas_pages`, `test_revert_restructure_restores_assignments`, `test_home_lists_only_everyone_areas`, `test_second_sync_publishes_nothing` (`published == 0`), `test_finance_item_only_in_finance_artifact` (sharing of that artifact is exactly Finance; everyone artifact does not contain the statement), `test_domain_sharing_change_reshares`, `test_base_not_head_retries_once` (monkeypatch publish to raise once, then succeed; and twice → skip, no exception), `test_switch_off_does_nothing`; scheduler row test.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement `sync`, the job kind and the schedule.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: publishing sync job`.

### Task 7: Comments become signals

**Files:**
- Create: `src/brain_pages/comments.py`
- Modify: `src/corporate_memory/item_reports.py:22` (`report_item(item, *, user_id, note, capture_id: str | None = None, source_ref: str | None = None) -> dict`; default `capture_id=uuid4().hex` unchanged for existing callers)
- Modify: `src/artifacts/service.py:3626` (after `notify_changed(..., "comment")`, best-effort call `brain_pages.comments.on_comment(artifact, thread, actor)` when `switch_value("brain_pages")`; swallow and log exceptions; same at reply 3807 only for structure requests if needed, else not)
- Test: `tests/brain_pages/test_comments.py`, `tests/db_pg/test_brain_pages_comments_pg.py`

**Interfaces:**
- Consumes: `report_item`, `enqueue_direct_improvement()`, `record_direct_capped(..., origin=ORIGIN_EXPLICIT_CAPTURE, ...)` for page-level comments, repo `link_comment`.
- Produces: `on_comment(artifact: Mapping, thread: Mapping, actor: Mapping) -> str | None` returning the link kind or None; `statement_for_quote(page_markdown: str, items: list[dict], exact: str) -> str | None` (item id when the quote lies inside exactly one statement, else None).

Rules: ignore unless the artifact owner is the Brain user; ignore if `actor` has no `user_id` or is `brain@system.local` (Review Focus 4). Space home or area overview → `kind="structure"`, stored for Task 4, no signal. Passage comment inside one statement → `report_item(item, user_id, note=body, capture_id=f"artcomment:{thread_id}", source_ref=thread_id)`, `kind="statement"`. Anything else on a topic page → explicit-capture signal with subject = topic title and statement = comment body, `capture_id=f"artcomment:{thread_id}"`, `kind="page"` (Review Focus 3). Map `ReportRefused(429)` to a reply in the thread ("daily limit reached, try tomorrow") with `ArtifactsService.reply` as the Brain user.

- [ ] **Step 1:** Tests: `test_quote_inside_one_statement`, `test_quote_across_two_statements_is_page_level`, `test_quote_matching_nothing_is_page_level`, `test_guest_comment_ignored`, `test_agnes_own_reply_ignored`, `test_overview_comment_is_structure_request`, `test_non_brain_artifact_ignored`; Postgres test `test_statement_comment_records_item_report` (signal origin `item_report`, `capture_id == "artcomment:<thread>"`, direct improvement enqueued), `test_same_thread_once`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run, plus `tests/db_pg/test_memory_received_api_pg.py` (existing report callers unchanged); expect PASS.
- [ ] **Step 5:** Commit `Brain pages: comments become memory signals`.

### Task 8: Settle job posts outcomes back

**Files:**
- Create: `src/brain_pages/settle.py`
- Modify: `app/worker/kinds.py` (register `brain-pages-settle`), scheduler (every 2m, same gating), `tests/test_worker_kinds.py`, `docs/jobs-classification.md`
- Test: `tests/db_pg/test_brain_pages_settle_pg.py`

**Interfaces:**
- Consumes: `memory_signals` row by `capture_id` (add `MemorySignalsPgRepository.get_by_capture_id(capture_id: str) -> dict | None`), `consumed_by_proposal_id`, `improvement_proposals_repo().get(proposal_id, reader=...)` (`status` in open/applied/rejected/merged; `payload[MERGED_INTO_KEY]` for merged), `ArtifactsService.reply` (3766) and `set_comment_status` (3867, `addressed` with `addressed_in_version`, or `dismissed` with note), acting as the Brain user.
- Produces: `settle(limit: int = 100) -> dict` with counts `{replied_applied, replied_rejected, replied_no_change, still_open}`; `reply_in_thread(thread_id: str, text: str) -> None`.

Behaviour: for each open link with a signal: signal consumed with no proposal → reply "No change: …" and dismiss; proposal applied → enqueue `brain-pages-sync`, then reply with the new statement and mark addressed in the new page version once published (re-check next run if not yet published); rejected → reply with the reviewer note and dismiss; merged → follow `MERGED_INTO_KEY`; open → leave. Never reply twice (`state="replied"`).

- [ ] **Step 1:** Tests: `test_applied_replies_and_addresses`, `test_rejected_replies_and_dismisses`, `test_no_change_dismisses`, `test_open_proposal_left`, `test_merged_follows_target`, `test_replies_once`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: post outcomes back to comment threads`.

### Task 9: Evidence link and Domain Owner panel API

**Files:**
- Create: `app/api/brain_pages.py` (router `/api/brain-pages`)
- Modify: `app/main.py` (include router); memory item results of `knowledge_search` (`src/search/unified.py` memory leg) gain `page_url` from `page_url_for_item` when the switch is on (spec §6); `src/audit_posture.py`, `tests/test_route_auth_guard.py` / `_EXEMPT` if needed, `docs/api-reference.md`, `make update-openapi-snapshot`
- Test: `tests/db_pg/test_brain_pages_api_pg.py`

**Routes:**
- `GET /api/brain-pages/evidence/{item_id}/{revision}`: authenticated; builds the URL with `conversation_url(row, viewer_email=..., viewer_reads_transcripts=can_read_transcripts(user), chats=...)` (`src/corporate_memory/evidence_links.py:43`); `302` to it when not None, else `403 {"code": "conversation_not_readable"}`. Audit: read posture with a real action (`memory.evidence_opened`). Browser-only: classify `_EXEMPT` from CLI/MCP parity with reason "redirect for a link on a Brain page".
- `GET /api/brain-pages/pages/{page_id}/suggestions`: authenticated; returns open memory proposals whose `target_id` is an item assigned to that page and that the caller may decide (reuse `_proposal_reviewer`/`may_decide` from `app/api/memory_review.py:1031/1054`); fields: proposal id, item id, action, proposed statement, current statement, check state. Empty list for people who may decide nothing. Deciding uses the existing `PATCH /api/memory/proposals/{proposal_id}`. Add MCP/CLI parity per `.claude/rules/api-auth-audit.md` or a reasoned exemption.

- [ ] **Step 1:** Tests: `test_knowledge_search_memory_hit_has_page_url`, `test_evidence_owner_redirected`, `test_evidence_other_reader_403`, `test_evidence_transcript_reader_redirected`, `test_suggestions_curator_sees_own_domain`, `test_suggestions_reader_sees_none`, `test_switch_off_404`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement routes, posture, docs, OpenAPI snapshot.
- [ ] **Step 4:** Run plus `tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_api_docs_coverage.py`; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: evidence link and suggestions API`.

### Task 10: Web: Domain Owner panel and "Suggest text"

**Files:**
- Read first: `web/src/patterns/README.md`, `.claude/skills/agnes-conventions/references/ui.md`, `web-page.md`
- Create: a panel component in the artifact reader for artifacts owned by the Brain user (e.g. `web/src/routes/artifacts/reader/BrainSuggestionsPanel.tsx`), shown only when `/api/brain-pages/pages/{page_id}/suggestions` returns rows; Accept/Reject call `PATCH /api/memory/proposals/{id}` with `decision`.
- Modify: the reader's passage-comment menu to add "Suggest text" on Brain pages, which opens the comment box prefilled with `Suggested text: ` (the comment then flows through Task 7 unchanged).
- Test: component test next to the component (pattern of existing reader tests), `pnpm --dir web check`

- [ ] **Step 1:** Tests: panel renders nothing for an empty list; renders one row with current and proposed statement; Accept sends `{"decision": "approve"}`; "Suggest text" appears only on Brain-owned artifacts.
- [ ] **Step 2:** Run `pnpm --dir web test <file>`; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests and `pnpm --dir web check`; expect PASS.
- [ ] **Step 5:** Commit `Brain pages: Domain Owner panel and suggest text`.

### Task 11: Docs, glossary, verification on a test instance

**Files:**
- Modify: `GLOSSARY.md` (Brain Space, Area, Topic Page, Statement; link Domain Owner), `docs/corporate-memory-v2.md` (section "Brain pages"), `app/user_docs/brain.md` (how to read, comment, suggest text, approve), `.claude/rules/brain.md` (Deliver step: pages; comment intake path), `docs/c4/MODEL.md` if a new process/job relationship needs it (`python3 scripts/c4.py generate`)
- Run: `python3 scripts/verify_syncmap.py`, `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`

- [ ] **Step 1:** Update docs and glossary; run `verify_syncmap.py`; expect no errors.
- [ ] **Step 2:** Run the smoke lane; expect PASS.
- [ ] **Step 3:** Deploy the branch to a fleet test instance (pattern: `instances/brain-lab.tfvars` with `follow_tag = "dev-mj-brain-pages"`), enable `brain_pages`, `artifact_knowledge_spaces`, `corporate_memory_v2`, `session_analysis`; replay the WS7 synthetic company (`agnes-brain/ws7-brain-artifacts/feed/`).
- [ ] **Step 4:** Confirm that no excerpt from a session marked sensitive or private reaches a page (spec §3): mark one feed session private before it is analysed and check its words appear nowhere.
- [ ] **Step 5:** Verify as non-admins: (a) every item a person receives is on one page they can open, none they cannot; (b) person A comments on a statement, the thread gets Agnes's reply, the page shows the new statement and the old one under What changed, person B gets the new answer in a new session. Record both timings from the spec (auto: comment → answer; review: comment → suggestion ready, accept → answer).
- [ ] **Step 6:** Commit docs; open the PR as draft with before/after numbers, sessions used, judge, cost.
