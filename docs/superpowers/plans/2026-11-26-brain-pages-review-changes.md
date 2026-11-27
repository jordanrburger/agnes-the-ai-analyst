# Brain Pages review changes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Apply the direction review of PR #8211: Brains are memory domains plus Company, a protected `brain` origin, its own list, live access, agent reads, quotes for Domain Owners only, Markdown pages, a smaller first release.

**Architecture:** Builds on `src/brain_pages/`. Access for Brain artifacts moves from copied grants to one live rule in `src/brain_pages/access.py`, called from the artifact access funnel and the list SQL. Placement turns one item into zero or more Brains.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy/Postgres, Alembic, React + TypeScript (viewer), vanilla JS (reader frame helper).

**Spec:** `docs/superpowers/specs/2026-11-26-brain-pages-review-changes-design.md` (amends `2026-11-25-brain-pages-written-for-people-design.md`).

## Global Constraints

- Worktree `.claude/worktrees/brain-pages`, branch `mj/brain-pages`. Never commit to main, never merge, never `git stash`.
- No comments, TODOs or commented-out code in added or changed lines (CLAUDE.md rule 2).
- Postgres-only; schema changes go in one new Alembic revision `0676_brain_pages_brains` on top of `0675_brain_pages_for_people`, and `migrations/HEAD` names it.
- Every route keeps an explicit authorization policy and audit posture (rule 7); a new route is added to `docs/api-reference.md` and to the CLI/MCP surfaces or a reasoned `_EXEMPT`.
- Artifact writes go through `ArtifactsService` (rule 12).
- Tests: basic coverage of new behaviour only (rule 13); API tests use the shared app fixtures.
- Origin value is exactly `brain`. Brain keys are exactly `everyone` and `domain:<memory domain id>`. Space titles are exactly `Brain · Company` and `Brain · <domain name>`.
- Procedure exception: at least 3 numbered or bulleted steps in the statement, or at least 600 characters.
- Run `.venv/bin/pytest` on the touched test files and `ruff`/`mypy` (the post-edit hook does it); `pnpm --dir web check` when `web/` changes.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- A domain granted to the Everyone group and to Finance: its Brain is readable by members of either group, never by an account in neither.
- A person removed from a domain's group while holding a reader token: the next reader-host request is refused (share generation bumped).
- An agent whose memory scope is `selected` without domain `d`, run by someone who can read `d`'s Brain: the agent cannot read `d`'s pages.
- The same sentence text twice on one page: two dots, each opening its own card.
- `brain_pages` off: `origin=brain` list empty, global search shows no Brain group, a direct page link answers 404.

---

### Task 1: Protected `brain` origin and schema

**Files:**
- Create: `migrations/versions/0676_brain_pages_brains.py`, `migrations/shipped/` marker only if the repo's ratchet asks for one
- Modify: `migrations/HEAD`, `app/api/artifacts_models.py`, `src/artifacts/service.py` (`create`, comment hook), `src/artifacts/transfer.py` (`_check_origin`), `app/auth/system_users.py`, `app/artifacts/access.py`, `src/artifacts/content_access.py`, `app/api/brain_pages.py`, `app/api/artifacts.py` (`is_brain`), `src/brain_pages/entities.py`, `src/brain_pages/comments.py`, `src/brain_pages/publish.py`
- Test: `tests/db_pg/test_brain_pages_origin_pg.py`

**Interfaces:**
- Produces: `is_brain_artifact(artifact: Mapping) -> bool` in `app/auth/system_users.py`; `ArtifactsService.create(..., system_origin: str | None = None)`; `BRAIN_ORIGIN = "brain"`; table change `brain_assignments` PK `(audience_key, item_id)` with column `audience_key text not null`.

- [ ] Write tests: `test_brain_user_creates_with_brain_origin`, `test_other_actor_cannot_set_brain_origin` (403 `origin_not_allowed`), `test_import_refuses_brain_origin`, `test_is_brain_artifact_reads_origin_not_owner`, `test_backfill_marks_brain_owned_rows` (migration helper run on a seeded row).
- [ ] Run them; expect failures.
- [ ] Implement: the migration (origin backfill for rows owned by the Brain user; `brain_assignments.audience_key` added, filled from the topic's area, PK swapped), the service parameter and refusal, the import refusal, `is_brain_artifact` replacing `owned_by_brain` and the owner-email checks, `Publisher.create` passing `system_origin="brain"` and no keywords, `publish_version` with no keywords.
- [ ] Run the new tests plus `tests/db_pg/test_brain_pages_*` and `tests/brain_pages/`; green.
- [ ] Commit.

### Task 2: Brains are memory domains plus Company

**Files:**
- Modify: `src/brain_pages/audience.py`, `src/corporate_memory/sharing.py` (revert carrier), `src/brain_pages/naming.py`, `src/brain_pages/sync.py`, `src/brain_pages/place.py`, `src/brain_pages/build.py`, `src/brain_pages/panel.py`, `src/brain_pages/load.py` if needed, `src/repositories/brain_pages_pg.py` (assignments keyed by Brain), `app/api/knowledge_search.py`
- Test: `tests/brain_pages/test_audience.py`, `tests/db_pg/test_brain_pages_sync_pg.py`

**Interfaces:**
- Consumes: Task 1 schema.
- Produces: `Audience(key, everyone, group_ids, domain_id)`, `COMPANY = Audience("everyone", True, (), None)`, `brains_of(item, sharing, *, unchecked: set[str] | None = None) -> list[Audience]`, `item_in_brain(item, brain, sharing) -> bool`, `brain_from_key(key) -> Audience | None`, `page_urls_for_items(item_ids, subject) -> dict[str, str]`.

- [ ] Write tests: `test_everyone_item_goes_to_company`; `test_two_domain_item_lands_in_both_brains`; `test_group_scoped_item_only_in_single_group_domain`; `test_domain_without_grants_is_no_brain`; `test_everyone_group_grant_is_a_domain_brain` (carrier revert); sync test `test_item_in_two_brains_gets_a_page_in_each` (two Spaces titled `Brain · Finance`, `Brain · Sales`, no `Brain · Finance, Sales`).
- [ ] Run; expect failures.
- [ ] Implement per spec §1: placement buckets by Brain, an item may sit in several buckets, assignments keyed by `(audience_key, item_id)`, Space and page titles, every reach comparison through `item_in_brain`, `page_urls_for_items` picks a page the subject may read (uses Task 3's `brain_read` once it exists; until then, keep the first page and leave a passing test of the domain-first order).
- [ ] Run Brain tests and `tests/test_corporate_memory_sharing*.py` (or the sharing tests that exist); green.
- [ ] Commit.

### Task 3: Live access from the Brain

**Files:**
- Create: `src/brain_pages/access.py`
- Modify: `app/artifacts/access.py` (`effective_level`, `effective_levels`, `locked_level_reader`, `readable_artifact_ids`), `src/repositories/artifacts_pg.py` (`_reachable_sql` / `_list_view_where` take Brain ids), `src/brain_pages/publish.py` (`_share` → no grants), `app/api/access.py` and `app/services/library_sharing.py` (bump on domain grant change), `app/api/artifacts.py` and `app/api/artifacts_reader.py` (old-version rule)
- Test: `tests/db_pg/test_brain_pages_access_pg.py`

**Interfaces:**
- Consumes: Task 2 `brain_from_key`, Task 1 `is_brain_artifact`.
- Produces: `brain_key_of(artifact_id: str) -> str | None`, `brain_read(subject, brain_key: str) -> bool`, `readable_brain_ids(subject) -> frozenset[str]`, `close_tokens(domain_id: str) -> int`, `version_readable(subject, artifact_id: str, version: int) -> bool`.

- [ ] Write tests: `test_member_of_domain_group_reads_page`; `test_non_member_gets_no_access_even_with_old_grant`; `test_removing_domain_grant_closes_page_in_same_request` (grant delete → `effective_level` None and `share_generation` bumped, without running the sync); `test_company_page_readable_by_any_person`; `test_admin_reads_domain_brain`; `test_old_version_with_deleted_fact_is_curator_only`; `test_old_version_with_corrected_fact_stays_readable`; `test_list_shows_only_readable_brain_pages_for_origin_brain`.
- [ ] Run; expect failures.
- [ ] Implement per spec §4.
- [ ] Run new tests, `tests/db_pg/test_brain_pages_*`, the artifact access tests touching `effective_level` (`tests/db_pg/test_artifacts_access*`, `tests/test_artifacts_invariants.py`); green.
- [ ] Commit.

### Task 4: Agents read Brain pages

**Files:**
- Modify: `src/agent_scope_intersection.py`
- Test: `tests/db_pg/test_brain_pages_access_pg.py` (add), adjust `tests/db_pg/test_brain_pages_sync_pg.py` exclusion test

**Interfaces:**
- Consumes: Task 3 `brain_read`, `readable_brain_ids`.

- [ ] Write tests: `test_agent_with_domain_in_scope_reads_page`; `test_agent_without_domain_in_scope_cannot_read`; `test_agent_cannot_edit_brain_page`.
- [ ] Run; expect failures.
- [ ] Remove `_brain_artifact_ids`; Brain artifacts reach agents only through `brain_read(principal, key)`.
- [ ] Run the agent-scope tests (`tests/test_agent_scope_intersection*.py`) and the new tests; green.
- [ ] Commit.

### Task 5: Own list, labelled search, previews, off means hidden

**Files:**
- Modify: `app/api/artifacts.py` (`_list_filters`), `src/repositories/artifacts_pg.py` (`_list_view_where`, `review_view`), `web/src/chrome/AppRail.tsx`, `web/src/chrome/railActive.ts`, `web/src/chrome/railActive.test.ts`, `web/src/chrome/AppRail.test.tsx`, `app/web/static/js/global_search.js`, `src/artifacts/previews.py`, `app/render/previews.py`
- Test: `tests/db_pg/test_brain_pages_list_pg.py`

- [ ] Write tests: `test_plain_list_and_search_exclude_brain_pages`; `test_origin_brain_lists_them_with_switch_on`; `test_origin_brain_empty_with_switch_off`; `test_brain_page_gets_no_preview_job`; rail test: Brain lit on `/artifacts?origin=brain`, Artifacts lit otherwise.
- [ ] Run; expect failures.
- [ ] Implement per spec §3; global search adds the "Brain" group only while `can.brain_pages`.
- [ ] Run tests and `pnpm --dir web check`; green.
- [ ] Commit.

### Task 6: Source card quotes for Domain Owners only

**Files:**
- Modify: `src/brain_pages/cards.py`, `web/src/features/artifact-viewer/SourceNotes.tsx`, `SourceNotes.test.tsx`
- Test: `tests/db_pg/test_brain_pages_api_pg.py`

- [ ] Write tests: `test_card_hides_words_from_plain_reader` (keys `who`, `when`; `their_words` absent or null); `test_card_shows_words_to_curator_and_admin`; viewer test renders "who · when" without a quote.
- [ ] Run; expect failures. Implement. Run; green.
- [ ] Commit.

### Task 7: Markdown pages, provenance and sentence matching

**Files:**
- Modify: `src/brain_pages/render.py`, `src/brain_pages/publish.py`, `src/brain_pages/build.py` (`PAGE_FORMAT`, record with `section`), `app/api/brain_pages.py` (sentences route), `web/src/features/artifact-viewer/useArtifactViewer.tsx`, `web/src/features/artifact-viewer/bridge.ts`, `app/web/static/artifacts/review-helper.js`, `docs/api-reference.md`, route surface lists (audit posture, smoke, CLI/MCP or `_EXEMPT`)
- Test: `tests/brain_pages/test_render.py`, `tests/db_pg/test_brain_pages_api_pg.py`, `web/src/features/artifact-viewer/bridge.test.tsx`

**Interfaces:**
- Produces: `GET /api/brain-pages/pages/{artifact_id}/sentences?revision=` → `{"sentences": [{"id": str, "text": str}]}`; frame message `{"type": "pub-bp-report", "sentences": [{"sid", "text"}]}` (max 2000, text ≤ 2000 chars).

- [ ] Write tests: `test_render_is_markdown_without_spans_or_css`; `test_record_has_section_per_sentence`; `test_sentences_route_lists_page_order_and_checks_access`; bridge test for the extended `pub-bp-report` payload.
- [ ] Run; expect failures.
- [ ] Implement per spec §7; keep `[data-bp]` scanning as the fallback for older versions.
- [ ] Run tests and `pnpm --dir web check`; green.
- [ ] Commit.

### Task 8: Smaller first release

**Files:**
- Modify: `services/scheduler/__main__.py`, `tests/test_scheduler_brain_pages_row.py`, `src/brain_pages/build.py`, `src/brain_pages/render.py`, `src/brain_pages/place.py` / `assign.py` (procedure exception), `app/switches.py` (description), `tests/brain_pages/test_render.py`, `tests/db_pg/test_brain_pages_sync_pg.py`
- Test: `tests/brain_pages/test_place.py` (or the existing fold test file)

- [ ] Write tests: `test_audit_not_scheduled`; `test_no_twin_line_on_pages`; `test_single_procedure_item_keeps_its_page`; `test_two_short_items_still_fold`.
- [ ] Run; expect failures. Implement. Run; green.
- [ ] Commit.

### Task 9: Docs, glossary, changelog

**Files:**
- Modify: `changelog.d/brain-pages.md` (or the existing fragment), `GLOSSARY.md`, `docs/corporate-memory-v2.md`, `docs/artifacts.md`, `docs/api-reference.md`, `docs/feature-flags.md`, `docs/jobs-classification.md`, `app/user_docs/` page on Brain pages, `docs/c4/l3/worker/components.dsl` then `python3 scripts/c4.py generate`

- [ ] Update every listed file to the spec; run `python3 scripts/verify_syncmap.py` and `tests/test_changelog_integrity.py`; green.
- [ ] Commit.
