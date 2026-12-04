# Brain Artifacts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Marking an artifact Final lets its owner add it to the Brain: it is stored as a Brain Artifact, routed to a Memory Domain, listed on that Brain's page and ranked first by artifact search.

**Architecture:** Four nullable columns on `artifacts` hold the state. `ArtifactsService._write_settings` (the one Draft↔Final↔trash choke point) and a new `set_brain` apply it; a small `src/artifacts/brain.py` owns routing and the result shape. Brain pages add a kept group per Brain; search gets an `in_brain` filter and boost. Web, CLI and MCP all go through the same PATCH/PUT.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy Core on Postgres, Alembic, Typer CLI, React + TypeScript (`web/`).

**Spec:** `docs/superpowers/specs/2026-12-03-brain-artifacts-design.md` (read it first; Part 2 has file:line pointers).

## Global Constraints

- Postgres only (A3): one Alembic revision `0732_artifact_brain`, down revision `0731_ontology_draft_auto`. No DuckDB side.
- No comments in added code; no new environment variable; no new switch. Availability = `artifact_status` and `corporate_memory_v2` on, else `409 brain_unavailable`.
- Term in every user-visible string: **Brain Artifact**. Never "Brain reference", "indexed", "Library".
- Search parameter is `in_brain` (CLI `--in-brain`), never `brain` (already means Brain Pages).
- Only owner or admin may add. Remove: owner, admin, or Domain Owner of `brain_domain_id`. An editor setting Final with `brain=true` gets Final, state untouched, `result: "owner_only"`, no error.
- Nothing is pushed into sessions; `src/corporate_memory/delivery.py` and the memory budget do not change.
- Domain routing is word matching (`curator_routing`), never a model call, and never on the event loop (sync service code in the threadpool; compute after the transaction commits).
- Tests are the exception (CLAUDE.md rule 13): only the tests named in this plan.
- Audit events: `artifact.brain.add`, `artifact.brain.remove`.

## Review Focus

1. Re-sending `status: final` on an artifact already Final with `brain=true` must not duplicate audit events or reset `brain_changed_at` (result `unchanged`). Test in Task 3.
2. An artifact with no summary on any version: added anyway, `description` null, message asks for a description; backfill skips it. Tests in Tasks 3 and 5.
3. Trash then restore: restore writes draft directly (`service.py:3701`); state must already be null from the trash write. Test in Task 3.
4. A Brain Artifact whose readers do not cover the Brain's audience never appears in that Brain Space (title would leak as a locked row). Covered by `covers()` assertions in Task 2.
5. Bulk "Mark as final" on rows the caller only edits: each row returns `owner_only`; the summary toast counts them separately, nothing errors. Checked in Task 6 verification.

---

### Task 1: State columns

**Files:**
- Create: `migrations/versions/0732_artifact_brain.py`
- Modify: `src/repositories/artifacts_pg.py` (`_PUB_COLS_BASE` at :50, `update_settings_in` at :2839, plus two new methods)

**Interfaces:**
- Produces: artifact row dict keys `brain_state` (`"added" | "declined" | None`), `brain_changed_at`, `brain_changed_by`, `brain_domain_id`.
- Produces: `ArtifactsPg.set_brain_in(conn, artifact_id: str, *, state: str | None, by: str | None, domain_id: str | None) -> None` (sets `brain_changed_at = now()`).
- Produces: `ArtifactsPg.list_brain_added() -> list[dict]` — non-trashed, `status='final'`, `brain_state='added'`, ordered `brain_changed_at desc`; keys `id, title, brain_domain_id, brain_changed_at, visibility, instance_audience`.
- Produces: `ArtifactsPg.brain_backfill_candidates(limit: int) -> tuple[list[dict], int]` — Final, non-trashed, `brain_state is null`, oldest `finalized`/status-change first; returns rows (with `head_summary` = newest non-null version summary) and the total remaining count.
- Produces: `ArtifactsPg.brain_description(artifact_id: str) -> str | None` — newest non-null `summary` across versions.

- [ ] **Step 1:** Write the revision: four `op.add_column("artifacts", …)` (pattern: `0605_artifact_link_words.py:34`), check constraint `brain_state in ('added','declined')`, partial index `ix_artifacts_brain_added on artifacts (brain_state) where brain_state = 'added'`; downgrade drops them.
- [ ] **Step 2:** Add the columns to `_PUB_COLS_BASE` and the four repo methods above.
- [ ] **Step 3:** Run `alembic upgrade head` against the local Postgres, then `.venv/bin/pytest tests/test_backend_split_guard.py -q`. Expected: upgrade clean, guard PASS.
- [ ] **Step 4:** Commit `feat(artifacts): brain state columns`.

### Task 2: Brain pages list Brain Artifacts

**Files:**
- Create: `src/brain_pages/brain_artifacts.py`
- Modify: `src/brain_pages/build.py:613-635` (`_spaces`)

**Interfaces:**
- Consumes: `list_brain_added()` (Task 1); `Audience`, `COMPANY`, `domain_brain(domain_id, sharing)` from `src/brain_pages/audience.py`; `current_share_group_ids` from `app/services/library_sharing.py`.
- Produces: `GROUP_LABEL = "Brain Artifacts"`.
- Produces: `brain_of(domain_id: str | None, sharing) -> Audience` — `domain_brain(...)` or `COMPANY` when it returns None or `domain_id` is None.
- Produces: `covers(artifact: Mapping, audience: Audience) -> bool` — True if `visibility == "public"` or `instance_audience == "everyone"`; for a non-everyone audience also True if `set(audience.group_ids) <= current_share_group_ids("artifact", id)`; else False.
- Produces: `members_for(audience: Audience, sharing) -> list[tuple[str, str]]` — `(artifact_id, GROUP_LABEL)` for added artifacts whose `brain_of` is this audience and that `covers` it, newest first.
- Produces: `listed_on_brain_page(artifact: Mapping) -> bool` — `brain_pages` switch on and `covers(artifact, brain_of(...))`. (Whether the Brain has pages yet is not checked: the window says "listed" meaning eligible.)

- [ ] **Step 1:** Implement the module.
- [ ] **Step 2:** In `_spaces`, extend each audience's `members` with `members_for(audience, sharing)` before `curate_space`, trimmed so the total stays ≤ `MAX_SPACE_MEMBERS` (Brain Pages first). Do not create a space for an audience that has no live pages.
- [ ] **Step 3:** Run `.venv/bin/pytest tests/brain_pages -q -n 4`. Expected: PASS (existing curation tests unchanged).
- [ ] **Step 4:** Commit `feat(brain-pages): list Brain Artifacts in their Brain Space`.

### Task 3: Service, API and audit

**Files:**
- Create: `src/artifacts/brain.py`
- Modify: `src/artifacts/service.py` (`_SETTINGS_FIELDS` :262, `update_settings` :2383, `_write_settings` :2731; new `set_brain`)
- Modify: `app/api/artifacts.py` (PATCH at :1892 accepts `brain`, `brain_description`; new `PUT /api/artifacts/{id}/brain`), `app/api/artifacts_models.py`
- Modify: `src/audit_events.py`, `src/audit_posture.py` (two events, PUT route posture)
- Test: `tests/db_pg/test_artifacts_brain_pg.py`

**Interfaces:**
- Consumes: Task 1 repo methods; `listed_on_brain_page` (Task 2); `domain_profiles`, `domain_from_wording(texts, profiles, confident=True)` from `src/corporate_memory/curator_routing.py`; `memory_domains_repo` for the label; `set_version_summary` for the description.
- Produces in `src/artifacts/brain.py`:
  - `available() -> bool`
  - `route(title: str, description: str | None, profiles=None) -> str | None`
  - `@dataclass BrainResult(state: str | None, result: Literal["added","declined","removed","owner_only","unchanged"], domain_id: str | None, domain_label: str | None, listed_on_brain_page: bool, description: str | None, message: str)`; `as_dict()`.
  - `message(result: BrainResult, artifact_id: str) -> str`, exact copy:
    - added: `Added to the Brain · {domain_label or "Company"}. Search shows: "{description}". Remove: agnes artifact brain remove {id}` + (if not listed) ` Not listed on the Brain page: not everyone there can open it.` + (if no description) ` Add a description so search can show it: agnes artifact brain add {id} --description "..."`
    - declined: `Not in the Brain. Add it later: agnes artifact brain add {id}`
    - removed: `Removed from the Brain.`
    - owner_only: `Only the owner or an admin can add it to the Brain.`
    - unchanged: same text as the current state.
- Produces on the service: `set_brain(*, actor, artifact_id: str, added: bool, description: str | None = None) -> BrainResult`.
- Produces on the API: PATCH response gains `"brain": BrainResult.as_dict()` when the patch carried `brain` or moved status; `PUT /api/artifacts/{id}/brain` body `{"added": bool, "description"?: str}` → `BrainResult.as_dict()`. Page data for an artifact exposes `brain_state`, `brain_domain_label`, `brain_available`, `can_add_to_brain`.

Rules (`_write_settings`, pop `brain` / `brain_description` from the patch before `update_settings_in`):
- Draft→Final, `brain=true`, owner/admin → `added` (by = actor id); `brain=false` → `declined`; missing → untouched.
- `brain` present while resulting status ≠ final → `422 brain_requires_final`.
- Final→Draft or →trashed with `added` → state null, audit `artifact.brain.remove`.
- `brain` present and `not available()` → `409 brain_unavailable`.
- Routing and description write happen after commit; description over 2000 chars → `422`.

- [ ] **Step 1: Write the failing tests** in `tests/db_pg/test_artifacts_brain_pg.py` (use `seeded_app` / service fixtures per `CONTRIBUTING.md#testing-conventions`):
  - `test_final_with_brain_adds`: draft with a version → PATCH `{status:"final", brain:true}` as owner → `brain_state == "added"`, response `brain.result == "added"`.
  - `test_final_without_brain_choice_leaves_null`: PATCH `{status:"final"}` → `brain_state is None`.
  - `test_editor_gets_owner_only`: editor PATCH `{status:"final", brain:true}` → status `final`, `brain_state is None`, `brain.result == "owner_only"`, HTTP 200.
  - `test_refinal_is_unchanged`: added artifact, PATCH `{status:"final", brain:true}` again → `result == "unchanged"`, `brain_changed_at` equal before/after.
  - `test_reopen_and_trash_clear`: added → PATCH `{status:"draft"}` → `brain_state is None`; add again, trash, restore → `brain_state is None`.
  - `test_brain_on_draft_refused`: PATCH `{brain:true}` on a draft → 422 `brain_requires_final`.
  - `test_no_summary_added_with_hint`: no version summary → added, `description is None`, `"--description" in message`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_artifacts_brain_pg.py -q`. Expected: FAIL (field unknown).
- [ ] **Step 3:** Implement `src/artifacts/brain.py`, the service changes, the PUT route (`require_resource_access` manage, plus Domain Owner path for `added=false`), models, audit catalog + posture.
- [ ] **Step 4:** Run the new file plus `tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_artifacts_invariants.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(artifacts): add a Final artifact to the Brain`.

### Task 4: Search filter and boost

**Files:**
- Modify: `src/repositories/artifacts_pg.py` (WHERE builder ~:2455, `relevance` ordering :171), `src/artifacts/semantic_search.py` (`fuse` :59), `app/api/artifacts.py` (list params :719, `list_kwargs` ~:828), `app/api/mcp/foundation_tools.py` (`artifact_list` :18382), `cli/commands/artifact.py` (`list` :1356)

**Interfaces:**
- Consumes: `brain_state` column (Task 1).
- Produces: `GET /api/artifacts?in_brain=true|false`; MCP `artifact_list(in_brain: bool | None)`; CLI `agnes artifact list --in-brain/--not-in-brain`. List rows carry `brain_state`. Constant `BRAIN_ARTIFACT_BONUS` in `semantic_search.py` added to the fused score of `added` rows; word relevance orders `added` first among equal ranks.

- [ ] **Step 1:** Implement filter, boost, and the three surfaces; CLI list prints a `Brain` marker column for added rows.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_mcp_tool_parity.py -q` and `python3 scripts/verify_syncmap.py`. Expected: PASS / clean.
- [ ] **Step 3:** Commit `feat(artifacts): in_brain search filter and boost`.

### Task 5: CLI, MCP and backfill

**Files:**
- Modify: `cli/commands/artifact.py` (`settings` :2916–3136; new `brain` sub-app with `add`, `remove`)
- Modify: `app/api/mcp/foundation_tools.py` (`artifact_settings` :22549)
- Create: `app/api/admin_brain_artifacts.py` (router), `cli/commands/admin_brain_artifacts.py`; register both where sibling admin routers/commands are registered
- Modify: `src/audit_posture.py` (backfill route)
- Test: extend `tests/db_pg/test_artifacts_brain_pg.py`

**Interfaces:**
- Consumes: PATCH `brain` + response `brain.message`; `PUT /api/artifacts/{id}/brain` (Task 3); `brain_backfill_candidates` (Task 1); `ArtifactsService.set_brain` (Task 3) with actor `backfill`.
- Produces: `agnes artifact settings … --status final [--brain/--no-brain] [--description TEXT]` — sends `brain: true` unless `--no-brain`, prints `brain.message`. `agnes artifact brain add <id> [--description]`, `agnes artifact brain remove <id>`.
- Produces: MCP `artifact_settings(…, brain: bool | None = None, brain_description: str | None = None)`; when `status == "final"` and `brain is None`, send `true`; return text includes `brain.message`.
- Produces: `POST /api/admin/brain-artifacts/backfill` body `{"limit": int (1–100, default 20), "dry_run": bool}` → `{"added": [{id,title,domain_label}], "skipped_no_description": [{id,title}], "remaining": int}`; `require_admin`; synchronous, `domain_profiles()` computed once per call. CLI `agnes admin brain-artifacts backfill [--limit 20] [--dry-run]` prints one line per artifact and `N left`.

- [ ] **Step 1: Write the failing test** `test_backfill_adds_in_batches`: 3 Final artifacts with summaries + 1 without, `brain_state` null → backfill `limit=2` → `len(added)==2`, `remaining==1` (the no-summary one does not count as remaining work: `remaining` counts candidates with a summary); second call → 1 added, `skipped_no_description` has the 4th, `remaining==0`; `dry_run` writes nothing.
- [ ] **Step 2:** Run it. Expected: FAIL (404).
- [ ] **Step 3:** Implement endpoint, CLI commands, MCP params.
- [ ] **Step 4:** Run the test file, `tests/test_mcp_tool_parity.py`, `tests/test_route_auth_guard.py`, `python3 scripts/verify_syncmap.py`. Expected: PASS / clean.
- [ ] **Step 5:** Commit `feat(artifacts): Brain choice in CLI and MCP, admin backfill`.

### Task 6: Web window on every Final entry point

**Files:**
- Create: `web/src/features/artifact-brain/MarkFinalDialog.tsx`, `web/src/features/artifact-brain/useMarkFinal.ts`, `web/src/features/artifact-brain/BrainArtifactBadge.tsx`
- Modify: `web/src/features/artifact-viewer/settings/sections.tsx:187`, `web/src/features/artifact-viewer/bar.tsx:81`, `web/src/features/artifact-viewer/useArtifactViewer.tsx:2595`, `web/src/features/artifacts-filters/columns.tsx:889`, `web/src/features/artifacts-filters/ArtifactsFiltersPage.tsx:1163,2097`, `web/src/features/artifact-detail/SettingsPanel.tsx:55`, `app/web/static/artifacts/status-bar.js:431,446`

**Interfaces:**
- Consumes: page data `brain_state`, `brain_available`, `can_add_to_brain`, `head_summary`, reach text; PATCH response `brain` (Task 3); `PUT …/brain`.
- Produces: `useMarkFinal(): { open(targets: MarkFinalTarget[]): void; element: ReactNode }` with `MarkFinalTarget = { id: string; title: string; summary: string | null; canAddToBrain: boolean; reach: string }`. One target → checkbox (default on) + description textarea (≤2000) + reach line; several → checkbox only, title `Mark {n} as Final`. Editor (`canAddToBrain` false) → no checkbox, line `Ask the owner to add it to the Brain.` `brain_available` false → plain Final confirm-free (current behaviour, no window).
- Toast after confirm: single → `brain.message`'s first sentence; bulk → `{a} added to the Brain, {b} not added` (+ `, {c} only the owner can add` when > 0).
- Badge `Brain Artifact` on Final artifacts with `brain_state == "added"`, with `Remove` for owner/admin/Domain Owner (PUT `added:false`).
- Reader status bar Final action navigates to the app artifact URL with `?mark=final`; the viewer opens the window when it sees that parameter.

- [ ] **Step 1:** Read `web/src/patterns/README.md`, `.claude/skills/agnes-conventions/references/ui.md`; build the dialog on `DialogShell`.
- [ ] **Step 2:** Route every entry point listed above through `useMarkFinal`; `rg "status: ['\"]final" web/src` must show no direct PATCH left outside the hook.
- [ ] **Step 3:** Run `pnpm --dir web check`. Expected: PASS.
- [ ] **Step 4:** Run the `agnes-reviewer-ui` agent on the diff; fix what it reports.
- [ ] **Step 5:** Commit `feat(web): confirm adding a Final artifact to the Brain`.

### Task 7: Session line, docs, glossary, changelog

**Files:**
- Modify: `config/claude_md_template.txt` (~:909) and its sync-map siblings (`app/initial_workspace_default/CLAUDE.md`, per `CONTRIBUTING.md#sync-map`)
- Modify: `GLOSSARY.md` (new **Brain Artifact**, update **Final Artifact** at :549), `docs/artifacts.md` (lifecycle, invariants), `app/user_docs/artifacts.md` (Mark as final ~:1283), `app/user_docs/brain.md`, `.claude/rules/brain.md` (A.8 Deliver: Brain Artifacts are found by search, not pushed), `web/src/features/artifact-detail/PARITY.md:275`
- Create: `changelog.d/brain-artifacts.md`

**Interfaces:**
- Consumes: final names from Tasks 3–5 (`in_brain`, `agnes artifact brain add|remove`, `agnes admin brain-artifacts backfill`).
- Template line (exact): `Brain Artifacts are Final artifacts the company added to the Brain as reference. Before answering from scratch, search them: artifact_list with in_brain=true (CLI: agnes artifact list --in-brain "<words>"), then read one with artifact_knowledge.`

- [ ] **Step 1:** Write the docs and the fragment; glossary text from the spec's *Docs and bookkeeping*.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_changelog_integrity.py -q`. Expected: clean / PASS.
- [ ] **Step 3:** Commit `docs: Brain Artifacts`.

### Final verification (after all tasks)

- [ ] `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q` → PASS.
- [ ] `verify-agnes-app`: two non-admin people and one outsider, per the spec's *Verification*; screenshots of the window (single, bulk, editor), the Brain Space group, CLI messages, backfill dry run and two runs.
