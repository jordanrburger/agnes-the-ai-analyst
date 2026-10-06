# Artifact Form Responses Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A published artifact can ask readers to send answers; each answer is confirmed by the reader in an Agnes-owned window and stored as a document comment marked `origin='form'`.

**Architecture:** Author script never writes. `Agnes.respond()` opens `/p/{share}/respond#<payload>` on the reader host; that Agnes page shows the exact text and, on the reader's click, POSTs same-origin with the reader's cookie session to `/p/{share}/responses`, which calls `ArtifactsService.create_comment(..., origin="form")`. A per-artifact switch `form_responses` gates it.

**Tech Stack:** FastAPI, SQLAlchemy/Alembic (PG-only), Jinja (`base_ds.html` is not used on the reader host — reader-host pages follow the review page's own template pattern), vanilla JS helper, Typer CLI, MCP foundation tools.

**Spec:** `docs/superpowers/specs/2026-10-03-artifact-form-responses-design.md`

## Global Constraints

- No comments in added code (CLAUDE.md "No comments in code"); route/MCP/Typer docstrings allowed.
- PG-only: one Alembic revision `0187_artifact_form_responses.py`, no `src/db.py` step.
- New limit `form_response_max_bytes`, default `32768`, lives in the artifacts limits dict in `app/instance_config.py` (next to `max_comments_per_hour`, line ~3201), read per call via the service's `self.limits`; documented in `config/instance.yaml.example`.
- Comment `origin` values exactly: `comment` (default) and `form`.
- Switch name exactly `form_responses` (bool, default false), settable by Editors and owner like `comments_visible`.
- Error codes exactly: `sign_in_required` (403), `view_as_read_only` (403), `form_responses_disabled` (409), `form_response_too_large` (422).
- Changelog fragment `changelog.d/artifact-form-responses.md`.
- Markdown rendering in the window only via `window.AgnesMarkdown.render` semantics — on the reader host use whatever sanitizer the review page already uses for comment bodies; never a second sanitizer.

## Review Focus

1. Author script calls `Agnes.respond` at page load (no click): browsers block the popup; helper must reject `popup_blocked`, never fall back to a same-tab navigation that loses the document. Test in helper unit test (Task 3).
2. Fragment payload that is not valid base64url/JSON, or JSON with wrong types: window shows "This answer could not be read" and no Send button. Test in Task 3.
3. Body containing HTML/script: rendered sanitized in the window; stored verbatim as Markdown. Test in Task 3.
4. Reader whose session is an admin view-as: Send refused `view_as_read_only` even though `may_comment` passes. Test in Task 3.
5. Artifact `final` or trashed: refused by the existing `create_comment` authority, surfaced as the service's error. Test in Task 3.

---

### Task 1: Storage, service and limit

**Files:**
- Create: `migrations/versions/0187_artifact_form_responses.py`
- Modify: `src/models/artifacts.py` (`Artifact` ~line 105, `ArtifactCommentThread` ~line 311)
- Modify: `src/repositories/artifacts_pg.py` (column list line ~41, settable list ~80, create ~299)
- Modify: `src/repositories/artifact_comments_pg.py` (`create_thread` line 79, `list_threads` line 135)
- Modify: `src/artifacts/service.py` (settings names ~202 and ~1157, `create_comment` 1804, `list_comments` 1876)
- Modify: `app/instance_config.py` (artifacts limits ~3201), `config/instance.yaml.example` (~2644)
- Test: `tests/db_pg/test_artifact_form_responses_pg.py`

**Interfaces:**
- Produces: `ArtifactsService.create_comment(..., origin: str = "comment") -> dict` (thread dict includes `"origin"`); `ArtifactsService.list_comments(..., origin: str | None = None)` filters threads by origin; `ArtifactsService.update_settings` accepts `form_responses: bool`; artifact dicts include `form_responses`; `self.limits["form_response_max_bytes"]`.

- [ ] **Step 1: Write failing tests** (PG fixture used by the neighbouring `tests/db_pg/test_artifacts_*` files):
  - `test_form_responses_defaults_false_and_is_settable_by_editor` — new artifact has `form_responses is False`; after settings update by an Editor it is `True`.
  - `test_create_comment_default_origin_is_comment` — `thread["origin"] == "comment"`.
  - `test_create_comment_form_origin_persisted_and_listed` — `origin="form"` round-trips; `list_comments(origin="form")` returns only it.
  - `test_create_comment_rejects_unknown_origin` — `origin="x"` raises `ArtifactError` with code `invalid_origin`, status 422.
  - `test_form_response_limit_default` — service `limits["form_response_max_bytes"] == 32768`.
- [ ] **Step 2: Run** `source .venv/bin/activate && .venv/bin/pytest tests/db_pg/test_artifact_form_responses_pg.py -q` — expect FAIL.
- [ ] **Step 3: Implement** migration (`artifacts.form_responses BOOLEAN NOT NULL DEFAULT false`, `artifact_comment_threads.origin TEXT NOT NULL DEFAULT 'comment'` with a CHECK `origin IN ('comment','form')`), models, repo column plumbing, service validation, limit default.
- [ ] **Step 4: Run** the same tests plus `tests/test_artifacts_invariants.py` and the existing `tests/db_pg/test_artifact*comment*` — expect PASS.
- [ ] **Step 5: Commit** `feat(artifacts): form_responses switch and comment origin`.

### Task 2: Settings and read surfaces (REST, CLI, MCP, People & access)

**Files:**
- Modify: `app/api/artifacts.py` (settings bodies ~168, ~243), `app/api/artifacts_models.py` (~132)
- Modify: `app/api/artifact_comments.py` (`list_comments` line 130: `origin` query param; payload carries `origin`)
- Modify: `cli/commands/artifact.py` (`settings` ~1157/1248/1322: `--form-responses/--no-form-responses`; `comments` 859: `--origin comment|form`; create ~220 optional)
- Modify: `app/api/mcp/foundation_tools.py` (`artifact_settings` ~8670: `form_responses: bool | None`; `artifact_comments` 7667: `origin` arg; field list ~7356)
- Modify: `app/web/templates/artifact_detail.html` (~657: third `ds.drawer_checkbox` id `pd-access-form-responses`, label "The document may ask readers to send answers", note line like ~661) and its JS that saves the two existing toggles
- Modify: `app/api/artifacts_reader.py` comment payload projections (~781, ~2624) to include `form_responses` / `origin`
- Test: `tests/test_artifact_form_responses_settings.py`, extend `tests/test_mcp_tool_parity.py` expectations only if it fails

**Interfaces:**
- Consumes: Task 1 service API.
- Produces: REST `PATCH /api/artifacts/{id}` accepts `form_responses`; `GET /api/artifacts/{id}/comments?origin=form`.

- [ ] **Step 1: Failing tests** (use `seeded_app`, never `create_app()` per test):
  - `test_patch_settings_form_responses` — Editor PATCH `{"form_responses": true}` → 200 and GET shows `true`; Reader → 403.
  - `test_list_comments_origin_filter` — two threads (one per origin) → `?origin=form` returns one, each item has `origin`.
  - `test_list_comments_origin_invalid` — `?origin=x` → 422.
  - `test_cli_settings_form_responses_flag` — CliRunner sends `form_responses: true` in the body (mock the HTTP client the neighbouring CLI tests mock).
  - `test_mcp_artifact_settings_form_responses` — tool passes the field through.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** all surfaces listed.
- [ ] **Step 4: Run** the new tests, `tests/test_mcp_tool_parity.py`, `tests/test_design_system_contract.py`, `--lane impacted` — expect PASS.
- [ ] **Step 5: Commit** `feat(artifacts): form_responses setting across REST, CLI, MCP and web`.

### Task 3: Reader-host confirmation window and helper

**Files:**
- Modify: `app/api/artifacts_reader.py` — new `GET /p/{share_id}/respond` and `POST /p/{share_id}/responses` (both `dependencies=[Depends(_require_host_scope)]`, `ctx: ReaderContext = _READ`); helper tag injection where `_live_data_tag` returns `None` for `data_mode='none'` (~1835): when `form_responses` is on, inject the tag without a token.
- Modify: `app/artifacts/pages.py` — `live_data_script_tag(..., form_responses: bool = False, version: int | None = None)` adds `data-form-responses="1"` and `data-version`; new `render_respond_page(...) -> str`.
- Create: reader-host template/static for the window following the review page's pattern (`/_static/artifacts/respond.js` registered in the `_STATIC` map at `artifacts_reader.py:144`).
- Modify: `app/web/static/artifacts/agnes-artifact.js` — `Agnes.respond({title, body})`, `Agnes.formResponses()`; works with an empty token.
- Modify: `src/audit_posture.py` — `"GET /_pub/p/{share_id}/respond": "exempt:noise"` (match neighbour wording/vocabulary), `"POST /_pub/p/{share_id}/responses": "artifact.comment.create"`.
- Test: `tests/test_artifacts_form_responses_reader.py`, `tests/js/` helper test if the repo has a JS test harness for `agnes-artifact.js` (check `tests/` for an existing one; otherwise assert on behaviour via the Python-served page only).

**Interfaces:**
- Consumes: Task 1 service (`create_comment(origin="form")`, `limits["form_response_max_bytes"]`, artifact `form_responses`).
- Produces: payload format `base64url(JSON {"v":1,"title":str|null,"body":str,"version":int|null})` in the fragment.

- [ ] **Step 1: Failing tests:**
  - `test_respond_page_signed_in_renders_with_chrome_headers` — 200, `x-frame-options: DENY`, `cross-origin-opener-policy: same-origin`, contains the reader's display name.
  - `test_respond_page_switch_off_shows_disabled_state` — page states answers are not accepted; no send control marker.
  - `test_post_responses_creates_form_comment` — 201/200, thread `origin == "form"`, author is the session user, `version` falls back to head when invalid.
  - `test_post_responses_refusals` — parametrized: anonymous → 403 `sign_in_required`; view-as session → 403 `view_as_read_only`; switch off → 409 `form_responses_disabled`; comments limited for a Reader → 403; body of 32769 bytes → 422 `form_response_too_large`; empty body → 422.
  - `test_post_responses_refuses_null_and_foreign_origin` — `Origin: null` and `Origin: https://evil.example` refused by `CsrfOriginMiddleware`.
  - `test_post_responses_charges_rate_limit_once` — one POST increments the hourly counter by exactly 1.
  - `test_helper_tag_injected_for_data_mode_none_when_switch_on` and `..._absent_when_off`.
  - `test_respond_page_on_final_artifact_refuses_send` — POST answers the service's existing refusal.
  - Window JS (Review Focus 1–3): invalid fragment → "could not be read" state; HTML in body rendered sanitized. If no JS harness exists, cover by keeping decode/render in small pure functions in `respond.js` and testing them with the repo's existing JS test runner, or record the gap in the PR description.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.** Window: read `location.hash`, `history.replaceState(null, "", location.pathname)`, decode, render, Send → `fetch("/p/<share>/responses", {method:"POST", credentials:"same-origin", headers:{"content-type":"application/json"}, body})`, disable button while in flight, show "Saved" + review link, `setTimeout(window.close, 2500)`. Helper: in `respond()`, encode payload; if encoded URL length > 60000 reject `too_large`; `const w = window.open(url, "_blank")`; `if (!w) reject popup_blocked`.
- [ ] **Step 4: Run** new tests, `tests/test_artifacts_headers.py`, `tests/test_audit_catalog.py`, `tests/test_audit_route_posture.py`, `tests/test_audit_read_posture.py`, `tests/test_artifacts_reader_host_cannot_csrf_main_origin.py` — expect PASS.
- [ ] **Step 5: Commit** `feat(artifacts): reader confirmation window for form responses`.

### Task 4: Documentation, glossary, skill recipe, changelog

**Files:**
- Modify: `docs/artifacts.md` — *Form responses* subsection under Comments; settings table row; Security model paragraph (author code never writes; fragment transport; COOP reason).
- Modify: `app/user_docs/artifacts.md` — the toggle and the confirmation window.
- Modify: `GLOSSARY.md` — **Form response** (via `agnes-domain-language` rules).
- Modify: `src/_builtin_marketplace/plugins/artifact-publisher/skills/artifact-publisher/SKILL.md` — "Feedback form" recipe: call `Agnes.respond` only from a click handler after `DOMContentLoaded`, turn on `form_responses` + `comments_visible=false`, summarise the latest non-withdrawn `origin=form` comment per author.
- Modify: `docs/api-reference.md` if it lists artifact settings/comment params.
- Create: `changelog.d/artifact-form-responses.md` (`### Added`).
- [ ] **Step 1:** Write the docs.
- [ ] **Step 2: Run** `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py -q` — expect PASS; plus any marketplace/skill guard the impacted lane selects.
- [ ] **Step 3: Commit** `docs(artifacts): form responses`.

### Task 5: Verify

- [ ] Run `verify-agnes-change` loop: `--lane impacted`, then one `--lane fast`; `/agnes-review`. Fix findings.
