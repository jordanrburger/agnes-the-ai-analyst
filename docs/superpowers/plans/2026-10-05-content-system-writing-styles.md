# Content-system writing styles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add writing styles as a second, combinable kind of content system, three new document types, and worked examples published as real artifacts.

**Architecture:** One content-system pipeline (payload file, Store skill, resolver, digest pinning) dispatching on an optional payload `kind`; a deterministic sentence-level style check; a second pinned ref slot (`writing_style`) on artifact versions; shipped HTML examples imported by an admin and tracked in a Postgres-only table.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy + Alembic (Postgres), Typer CLI, MCP foundation tools, Jinja + vanilla JS web pages, pytest.

**Spec:** `docs/superpowers/specs/2026-10-05-content-system-writing-styles-design.md` (revision 2). Every task reads the spec section it names.

## Global Constraints

- No comments in added or changed lines (CLAUDE.md "No comments in code"); runtime-read docstrings for routes, MCP tools and CLI commands are allowed.
- New app-state is Postgres-only: Alembic revision + `_pg.py` repo through `*_repo()`; DuckDB backend answers the typed `501`.
- No new environment variable or config key.
- REST × CLI × MCP parity for every new parameter and endpoint; audit posture + catalog for every new route/tool; OpenAPI snapshot and `web/src/api/schema.d.ts` regenerated.
- Historical payloads, manifests, digests and legacy `SKILL.md` rendering stay byte-identical.
- No ASD-STE100 dictionary content, no "compliant" wording anywhere.
- One `changelog.d/content-system-writing-styles.md` fragment for the whole PR (Task 7 owns it).
- Commit messages carry no AI attribution trailers.

## Review Focus

1. A pinned Store content system published before this change still resolves after it (digest unchanged) — Task 1 test `test_legacy_store_payload_digest_unchanged`.
2. A style ref passed as `content_system` (or a type ref as `writing_style`) fails with a hint naming the right field, on REST, CLI and MCP — Task 3 tests.
3. A Czech document checked against an English-only style without `--language`: limits still run, advisory checks reported as skipped, no crash — Task 2 test `test_unknown_language_skips_advisory`.
4. Importing examples twice, or after an admin edited one, never duplicates or overwrites — Task 6 tests.
5. A new artifact version that omits `writing_style` inherits it; deleting the head version mirrors both refs back correctly — Task 3 tests.

---

### Task 1: Kind dispatch in the content-system core (spec §4, §4.1, §4.2)

**Files:**
- Modify: `src/content_systems/schema.py`, `resolve.py`, `render.py`, `starters.py`, `check.py` (structure check refuses a style payload)
- Modify: `src/store_guardrails/content_system_check.py`, `app/api/store.py` (kind immutability at the version-write boundary), `app/api/marketplace.py` (`_content_systems_for`), `app/api/content_systems.py` (list `?kind=`), `cli/commands/content_system.py` (`list --kind`), `app/api/mcp/foundation_tools.py` (`content_system_list(kind=)`)
- Test: `tests/content_systems/test_schema.py`, `test_resolve.py`, `test_render.py`, `tests/content_systems/test_kind_stability.py` (new), store guardrail tests, `tests/db_pg/test_content_systems_api_pg.py`

**Interfaces — Produces:**
- `schema.validate_payload(raw) -> dict` dispatches on `raw.get("kind")`; absent kind is NOT added to the output.
- `schema.content_kind(payload: dict) -> Literal["structure", "style"]`.
- Style payload keys exactly as spec §4.1 (`sentence.max_words_in_lists`, `sentence.max_words_in_paragraphs`, `paragraph.max_sentences`, `avoid[{text, use}]`, `advisory` enum `passive_voice|progressive`, `languages`, `rules`, `examples[{before, after}]`, `checklist`). Limits: words 5–200, sentences 1–200, avoid ≤150, rules/checklist 1–25, examples ≤8.
- `ResolvedContentSystem.content_kind: str`; `resolve.list_available(viewer, *, content_kind: str | None = None, offset, limit)` filters before slicing.
- `render.render_brief(payload, header)` dispatches; structure output byte-identical to today; style brief renders purpose, languages, limits, rules, avoid list, before/after, checklist and the precedence rule (spec §7).
- Store error code `content_system_kind_changed` (422).

- [ ] Step 1: Tests: every `versions/*/v*.json` in the manifest resolves to its recorded digest; a schema-1 Store payload without `kind` validates to bytes identical to its input canonical JSON; `render_plugin_skill` for current starters equals the committed plugin files; style payload valid/invalid cases (missing `rules`, `sections` present, `advisory: ["foo"]`, `paragraph.max_sentences: 0`, `true` as a limit); kind change refused via payload endpoint, ZIP upload and import path; `list_available(content_kind="style")` returns only styles; marketplace projection does not crash on a style.
- [ ] Step 2: Run, see failures.
- [ ] Step 3: Implement.
- [ ] Step 4: Run `tests/content_systems tests/test_builtin_marketplace.py tests/db_pg/test_content_systems_api_pg.py` and the store guardrail tests — PASS.
- [ ] Step 5: Commit.

### Task 2: Style check (spec §8)

**Files:**
- Create: `src/content_systems/style_check.py`
- Modify: `app/api/content_systems.py` (check dispatch, `language`, typed style finding/result fields), `cli/commands/content_system.py` (`check --language`), `app/api/mcp/foundation_tools.py` (`content_system_check(language=)`)
- Test: `tests/content_systems/test_style_check.py`, API/CLI/MCP check tests

**Interfaces:**
- Consumes: Task 1 `content_kind`, style payload shape.
- Produces: `check_style(payload: dict, markdown: str, *, ref: str, digest: str, language: str | None) -> dict` returning the existing result shape plus `segmenter_version: 1`, `effective_language`, `skipped_checks: list[str]`; findings codes `sentence_too_long`, `paragraph_too_long`, `avoid_word`, `passive_voice`, `progressive`, all severity `warning`, with `line`, `kind` (`list_item`|`paragraph`), `observed`, `limit`, `suggestion`.

- [ ] Step 1: Tests: abbreviations (`e.g.`, `Dr.`, `atd.`, `např.`) and decimals (`3.5`, `1.5 %`) do not split; nested list items use the list limit; code fences, inline code, URLs, headings, tables, block quotes and `<!-- cs:x -->` excluded; avoid-word hit carries `suggestion`; `language=None` → `effective_language: "unknown"`, `skipped_checks` contains `passive_voice`; `language="cs"` with advisory → skipped; `language="en"` flags "The valve is closed by the operator." as `passive_voice`; clean text → `status` checked, zero findings; REST/CLI/MCP pass `language` through and dispatch by kind.
- [ ] Step 2–4: fail, implement, pass.
- [ ] Step 5: Commit.

### Task 3: `writing_style` slot on artifacts (spec §6)

**Files:**
- Create: `migrations/versions/<next>_artifact_writing_styles.py` (revision after the actual head; append to `migrations/shipped_revision_ids.txt` only per repo rules), `tests/db_pg/test_alembic_<next>_artifact_writing_styles.py`
- Modify: `src/models/artifacts.py`, `src/repositories/artifacts_pg.py` (projection, inserts, `_mirror_head_refs` incl. recovery path), `src/artifacts/service.py` (generalise `resolve_content_system_ref` over a slot; kind enforcement), `src/artifacts/errors.py` (`writing_style_invalid` 422, `writing_style_unavailable` 409, kind-mismatch hint), `app/api/artifacts.py`, `app/api/artifacts_models.py`, `app/api/collections.py`, `app/api/chat_session_files.py`, `cli/commands/artifact.py`, `app/api/mcp/foundation_tools.py`, `app/chat/approval_preview.py`, `app/web/static/js/components/approval_preview.js`, `app/api/artifacts_reader.py` (`/meta`), `app/web/templates/artifacts.html` + `app/web/static/js/artifacts.js` (New artifact dialog: labels *Document type*, *Writing style*, *Design system*)
- Test: `tests/artifacts/test_service.py`, `tests/test_artifacts_api.py`, `tests/test_artifacts_mcp.py`, CLI tests, approval preview tests

**Interfaces:**
- Consumes: Task 1 `ResolvedContentSystem.content_kind`.
- Produces: columns `artifacts.writing_style_ref`, `artifact_versions.writing_style_ref`, `artifact_versions.writing_style_digest`, CHECK `ck_artifact_versions_writing_style_pinned`; request field `writing_style`; MCP `writing_style` / `clear_writing_style`; CLI `--writing-style` / `--no-writing-style`; output fields `writing_style_ref`, `writing_style_digest`.

- [ ] Step 1: Tests: create with a style; version omits → inherits; clear → null; replace; style sent as `content_system` → 422 naming `writing_style`; type sent as `writing_style` → 422 naming `content_system`; pinned style whose digest changed → 409 `writing_style_unavailable`; delete head version mirrors both refs; approval preview shows inherited/replaced/cleared; reader `/meta` exposes `writing_style`; migration up/down.
- [ ] Step 2–4: fail, implement, pass (`tests/artifacts tests/test_artifacts_api.py tests/test_artifacts_mcp.py tests/db_pg -k "artifact or alembic"`).
- [ ] Step 5: Regenerate OpenAPI snapshot and `web/src/api/schema.d.ts`; commit.

### Task 4: Starter content — three document types and six writing styles (spec §5, §9, §10.1 Markdown)

**Files:**
- Create: `src/content_systems/starters/source/{company-strategy,product-feature,e2e-test-plan}.yaml`, `src/content_systems/starters/source/{simple-technical-english,simple-technical-english-strict,plain-language,plain-language-cs,concise-executive,explainer}.yaml`
- Create: `src/content_systems/starters/examples/{company-strategy,product-feature,e2e-test-plan}.md`; `src/content_systems/starters/showcase/data-freshness-alert/<style-slug>.md` (six renditions)
- Generated: `versions/…`, `manifest.json`, plugin skill references (via `scripts/build_content_system_starters.py`)
- Test: `tests/content_systems/test_starter_examples.py` (extend), `tests/content_systems/test_showcase.py` (new)

**Interfaces:**
- Consumes: Task 1 (style schema, build), Task 2 (`check_style`).
- Produces: refs `agnes/<slug>@1` for the nine new starters; `starters.showcase_renditions() -> dict[str, str]` (style slug → Markdown).

- [ ] Step 1: Tests: every type example has zero findings of any severity against its pinned ref; every showcase rendition has zero findings against its style (language `en`, `cs` for `plain-language-cs`); all six renditions share identical section headings order and identical numbers (12 datasets, 09:00, 30 minutes, seven days).
- [ ] Step 2–4: author YAML (independent wording, no ASD text, "inspired by"), build, author examples (Copper Finch Meals continues for the types; original data-freshness article for the showcase), pass.
- [ ] Step 5: Commit.

### Task 5: HTML renditions of every example and the showcase (spec §10.1)

**Files:**
- Create: `src/content_systems/starters/examples/<slug>.html` for all nine types; `src/content_systems/starters/showcase/data-freshness-alert/index.html`
- Test: `tests/content_systems/test_example_html.py`

**Interfaces:**
- Consumes: the Markdown of Task 4 and the six existing examples.
- Produces: `starters.example_html(slug) -> str | None`, `starters.showcase_html() -> str`.

- [ ] Step 1: Tests: each HTML is self-contained (no `<script src`, no external `href`/`src` except `#` anchors), contains every Markdown heading text and every number of its source; showcase switcher script uses no `localStorage`, `parent`, `fetch`, `XMLHttpRequest`; showcase contains one rendition block per style slug.
- [ ] Step 2–4: author pages with inline SVG charts/diagrams per each type's `visuals` guidance; pass.
- [ ] Step 5: Commit.

### Task 6: Example import (spec §10.2, §10.3)

**Files:**
- Create: `migrations/versions/<next+1>_content_system_example_imports.py` (after Task 3's revision), `src/repositories/content_system_example_imports_pg.py` (+ `_REGISTRY` PG-only entry), model in `src/db_pg.py` or `src/models/`, `app/api/content_system_examples.py` (`POST /api/admin/content-systems/import-examples`, `require_admin`)
- Modify: `app/main.py` (router), `cli/commands/content_system.py` (`import-examples`), `app/api/mcp/foundation_tools.py` (`content_system_import_examples`), `src/audit_events.py` (`content_system.import_examples`), `src/audit_posture.py`, `docs/api-reference.md`
- Test: `tests/db_pg/test_content_system_example_imports_pg.py`, alembic test, endpoint smoke

**Interfaces:**
- Consumes: Task 3 (`writing_style` on create), Task 5 (`example_html`, `showcase_html`), Task 4 Markdown, `ArtifactsService.create/submit_version`.
- Produces: `content_system_example_imports_repo()` with `get(slug)`, `upsert(slug, artifact_id, version_number, content_digest, imported_by)`; endpoint result `{imported, updated, skipped, conflicts}`; `example_artifact_for(slug, viewer) -> artifact_id | None` for Task 7.

- [ ] Step 1: Tests: first import publishes 9 type examples + 1 showcase (instance/everyone, content system pinned to the tested starter version); second import → all skipped; changed shipped content with head still the recorded version → updated; any later version → conflict, untouched; deleted artifact → re-imported; two concurrent imports → no duplicates; non-admin 403; artifacts disabled; DuckDB 501.
- [ ] Step 2–4: fail, implement, pass.
- [ ] Step 5: Regenerate OpenAPI/schema; commit.

### Task 7: Web, docs and agent text (spec §3, §7, §11, §12)

**Files:**
- Modify: `app/web/router.py` (gallery groups by kind, style detail, example-artifact links via Task 6, admin "Import worked examples" button), `app/web/templates/artifacts_content_systems.html`, `artifacts_content_system_detail.html`, `_content_system_add_modal.html`, `app/web/static/js/artifacts_content_systems.js`
- Modify: `src/content_systems/starters.py` SKILL template (style section, precedence), `app/chat/profiles.py` (both paragraphs), `app/user_docs/artifacts.md`, `docs/artifacts.md`, web guide `user-pages.md` (both copies), `GLOSSARY.md` (via `agnes-domain-language`), `changelog.d/content-system-writing-styles.md`
- Test: `tests/test_artifacts_web.py`, `tests/test_web_guide_skill_sync.py`, `tests/test_user_docs.py`, `tests/test_changelog_integrity.py`

**Interfaces:** Consumes Tasks 1, 4, 6.

- [ ] Step 1: Tests: gallery renders "Document types" and "Writing styles" groups with correct counts; style detail shows limits, avoid list and before/after; example link present when an import row exists and the viewer may open the artifact, absent otherwise; import button only for admins and only when examples are missing.
- [ ] Step 2–4: fail, implement, pass.
- [ ] Step 5: Commit.

## Execution order

- Wave 1 (parallel): Task 1, Task 4a (three type YAMLs + their Markdown examples; structure schema already exists), Task 5a (HTML for the six existing type examples).
- Wave 2 (after Task 1): Task 2, Task 3.
- Wave 3 (after Task 2): Task 4b (styles + showcase Markdown), then Task 5b (HTML for three new types + showcase).
- Wave 4: Task 6 (after Tasks 3 and 5), then Task 7.
- Integration: fast lane, GPT-6 Astra review of the full diff, `/agnes-review`, PR.
