# Artifact Access Requests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A signed-in person who opens a current artifact link without access sees "You need access to this artifact" and can send the owner an access request with a message; owner/Admin approves (adds one Reader grant) or declines.

**Architecture:** One PG-only table + repo, one service module (`src/artifacts/access_requests.py`) that owns eligibility, lifecycle and the atomic approve, one notify module, a thin REST router, a Jinja request page on the main origin that the handoff and reader host redirect to instead of 404, an owner panel on the artifact detail page, CLI and MCP wrappers over REST.

**Tech Stack:** FastAPI, SQLAlchemy + Alembic (Postgres), Jinja2 `base_ds.html`, vanilla JS, Typer CLI, FastMCP foundation tools, pytest.

**Spec:** `docs/superpowers/specs/2026-10-05-artifact-access-requests-design.md`

## Global Constraints

- No comments in added/changed code (FastAPI/MCP/Typer docstrings that become runtime text are allowed).
- PG-only: Alembic revision only, no `src/db.py` step; DuckDB backend answers typed 501 `requires_postgres_backend`.
- Limits, verbatim from spec: message max **1000** chars; notification excerpt **500** chars; requester quota **150**/day; owner notification cap **20**/day; re-request after decline after **7** days.
- Copy: page headline exactly "You need access to this artifact."; never "shared with you". No artifact title, owner, preview or metadata in the request page HTML or in any requester-facing API response.
- Approval grants only level `read`; must never drop or change any other grant.
- Message bodies never go into audit params or telemetry.
- Every new route declares audit posture; every audit action is in `CATALOG`; writes go through `log_safe`.
- `changelog.d/` fragment, user docs page update, `GLOSSARY.md` entry in the same PR.
- No customer-specific content in shipped files.

## Review Focus

1. A Reader who lost access and an existing reader re-opening the link — existing reader must get the artifact, never the request page (Task 5 test `test_existing_reader_gets_artifact_not_request_page`).
2. Owner approves while another person was shared in parallel — both grants survive (Task 2 test `test_approve_preserves_concurrent_grant`).
3. Request page response must not contain the title or owner name even in `<title>` or JSON (Task 5 test `test_request_page_leaks_no_metadata`).
4. Message with `<script>`, `<@U123>`, `@channel`, a URL — escaped in email HTML, neutralised in Slack/Telegram text (Task 3 test `test_message_is_neutralised_per_channel`).
5. Rotated share link — old link gives today's 404, never the request page (Task 5 test `test_rotated_link_keeps_404`).

---

### Task 1: Table, model, repository

**Files:**
- Create: `migrations/versions/0196_artifact_access_requests.py` (revision `0196_artifact_access_requests`, down `0195_group_sync_state`; append id to `migrations/shipped_revision_ids.txt`)
- Create: `src/models/artifact_access_requests.py`; Modify: `src/models/__init__.py`
- Create: `src/repositories/artifact_access_requests_pg.py`; Modify: `src/repositories/__init__.py` (`_REGISTRY` PG-only entry `"artifact_access_requests"`, factory `artifact_access_requests_repo()`, `__all__`)
- Test: `tests/db_pg/test_artifact_access_requests_repo_pg.py`

**Interfaces:**
- Produces table `artifact_access_requests`: `id` String PK (uuid4 hex), `artifact_id` String FK → artifacts.id ON DELETE CASCADE, `requester_user_id` String FK → users.id ON DELETE CASCADE, `message` Text NOT NULL default '', `status` String NOT NULL check in (`pending`,`approved`,`declined`,`resolved`,`cancelled`,`withdrawn`), `created_at` timestamptz default now(), `decided_at` timestamptz null, `decided_by` String null, `granted_level` String null. Partial unique index (`artifact_id`,`requester_user_id`) WHERE status='pending'; index (`artifact_id`,`status`).
- Produces `ArtifactAccessRequestsPgRepository` (rows as `dict`):
  - `create(conn, *, artifact_id: str, requester_user_id: str, message: str) -> dict | None` — `INSERT … ON CONFLICT DO NOTHING`, returns `None` when a pending row exists.
  - `get(request_id: str, *, conn=None) -> dict | None`
  - `pending_for(artifact_id: str, requester_user_id: str, *, conn=None) -> dict | None`
  - `latest_for(artifact_id: str, requester_user_id: str) -> dict | None` (newest by created_at, any status)
  - `list(*, artifact_id: str | None = None, status: str | None = "pending", limit: int = 100) -> list[dict]` — joins requester `name`, `email`.
  - `transition(conn, request_id: str, *, to: str, decided_by: str | None, granted_level: str | None = None) -> bool` — `UPDATE … WHERE id=:id AND status='pending'`, sets `decided_at=now()`, returns rowcount == 1.
- Engine access mirrors `share_requests_pg.py`.

- [ ] **Step 1:** Write tests: `test_create_returns_none_when_pending_exists`, `test_transition_only_from_pending` (second transition returns False), `test_new_request_allowed_after_decided`, `test_list_filters_by_artifact_and_status`, `test_duckdb_backend_raises_requires_postgres` (factory on DuckDB raises `RequiresPostgresBackend`). Use `state_backend` + `_skip_unless_pg` pattern from `tests/db_pg/test_artifacts_api_pg.py`.
- [ ] **Step 2:** Run `pytest tests/db_pg/test_artifact_access_requests_repo_pg.py -q` → FAIL (import error).
- [ ] **Step 3:** Implement migration, model (copy shape of `src/models/share_requests.py`), repo, registry.
- [ ] **Step 4:** Run the test file plus `pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(artifacts): access request table and repository`.

### Task 2: Service — eligibility, lifecycle, atomic approve

**Files:**
- Create: `src/artifacts/access_requests.py`
- Modify: `src/artifacts/errors.py` (new errors if missing)
- Test: `tests/db_pg/test_artifact_access_requests_service_pg.py`

**Interfaces:**
- Consumes: Task 1 repo; `artifacts_repo()` (`get_by_share_id`, `get`, `reach_lock`, `user_grants_for`, `replace_user_grants`, `bump_share_generation`, `bump_counter`, `engine`); `app.artifacts.access.effective_level`, `audience_ok`; `users_repo().get_by_id`; `src.artifacts.share_notify.notify_new_grantees`.
- Produces:
  - Constants `MESSAGE_MAX = 1000`, `REQUESTER_DAILY_QUOTA = 150`, `DECLINE_COOLDOWN = timedelta(days=7)`.
  - `class RequestState(str, Enum)`: `FORM`, `PENDING`, `DECLINED`, `HAS_ACCESS`.
  - `eligible_artifact(share_id: str, user: dict) -> dict | None` — returns the artifact row only when: share id resolves (current id only), status != `trashed`, user is active (`active is not False`), and `effective_level(user, artifact) is None`. Returns `None` otherwise (caller keeps today's 404 / normal read). Caller is responsible for the person-credential check.
  - `page_state(artifact: dict, user: dict) -> tuple[RequestState, dict | None]` — `HAS_ACCESS` if level not None; `PENDING` with the row; `DECLINED` if latest is `declined` and `decided_at` within cooldown; else `FORM`. Resolves a stale pending row to `resolved` when access exists.
  - `create_request(share_id: str, user: dict, message: str) -> tuple[dict, bool]` — returns `(row, created)`; repeat submit returns the existing pending row with `created=False`. Raises `ArtifactNotFound` when not eligible, `InvalidRequest` (422 `message_too_long`) over 1000 chars, `QuotaExceeded` over 150/day (`bump_counter(conn, "access_requests", user_id, utc_day)`), `Conflict` 409 `request_declined_recently` inside cooldown. Message stripped; stored as plain text.
  - `list_requests(user: dict, *, artifact_id: str | None, status: str = "pending") -> list[dict]` — owner (current `owner_user_id`) or Admin per artifact; Admin with `artifact_id=None` gets all; non-admin with `artifact_id=None` gets requests on artifacts they own. Lazily marks rows `resolved` (requester has access) or `cancelled` (artifact trashed/missing, requester inactive) before returning pending ones.
  - `approve(request_id: str, decider: dict) -> dict` — inside `artifacts_repo().reach_lock(artifact_id)` and one `engine.begin()` transaction: re-read artifact (missing/trashed → transition `cancelled`, raise 409 `request_closed`); decider must be current owner or Admin (else 404 `not_found`); requester inactive → `cancelled` + 409; requester already has level → transition `resolved`, no grant; check `audience_ok(artifact, user_ids=[requester])` else 409 via existing audience error; else `grants = {g["user_id"]: g["level"] for g in user_grants_for(id)}`, `grants[requester] = "read"`, `diff = replace_user_grants(conn, id, grants, actor_id=decider_id)`, `bump_share_generation`, `transition(… to="approved", granted_level="read")` — if transition returns False, raise 409 `request_closed` (transaction rolls back). After commit: `notify_new_grantees(artifact, diff, sharer=decider)` in try/except. Returns updated row.
  - `decline(request_id: str, decider: dict) -> dict` — same authority check; `transition(to="declined")`; after commit call `access_request_notify.notify_declined(row)` (Task 3).
  - `withdraw(request_id: str, user: dict) -> dict` — requester only; `transition(to="withdrawn")`. Cooldown is computed from the latest `declined` row, so withdrawal never resets it.
- Error codes are the artifacts error classes in `src/artifacts/errors.py` (add `RequestClosed` 409 `request_closed`, `RequestDeclinedRecently` 409 `request_declined_recently` if absent).

- [ ] **Step 1:** Write tests: `test_create_repeat_returns_existing_without_new_row`, `test_create_rejects_1001_chars`, `test_quota_150_per_day` (151st raises `QuotaExceeded`; monkeypatch constant to 2 for speed is fine), `test_cooldown_after_decline` (and `test_withdraw_does_not_reset_cooldown`), `test_not_eligible_trashed_rotated_or_has_access`, `test_approve_adds_reader_and_keeps_other_grants` (pre-existing Editor + Commenter user grants survive unchanged), `test_approve_preserves_concurrent_grant` (share another user via `replace_user_grants` after request creation, then approve → both present), `test_double_approve_second_raises_request_closed`, `test_approve_by_non_owner_editor_404`, `test_approve_when_access_via_group_marks_resolved_no_grant`, `test_approve_after_owner_transfer_requires_new_owner`, `test_approve_trashed_cancels`, `test_list_owner_sees_own_admin_sees_all`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file plus `pytest tests/db_pg/test_artifacts_reach_races_pg.py tests/db_pg/test_artifacts_audience_rule.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(artifacts): access request service`.

### Task 3: Notifications

**Files:**
- Create: `src/artifacts/access_request_notify.py`
- Test: `tests/artifacts/test_access_request_notify.py` (pattern: `tests/artifacts/test_share_notify.py`)

**Interfaces:**
- Consumes: `share_notify.send_user_email(user, subject, text, html_body) -> bool`, `share_notify.send_user_chat(user_id, text) -> str`, `app.notifications.publish_notification(user, payload)`, `artifacts_repo().bump_counter`, `app.auth.public_url.public_base_url()`.
- Produces:
  - `OWNER_DAILY_NOTIFY_CAP = 20`, `EXCERPT_MAX = 500`.
  - `notify_owner(request: dict, artifact: dict, requester: dict) -> None` — never raises. Resolves current owner via `users_repo().get_by_id(artifact["owner_user_id"])`; inactive/missing → return (Admin queue). Increments counter `("access_request_notify", owner_id, utc_day)`; above 20 → return. Sends email (subject `"{requester_name} requests access to “{title}”"`, HTML with every value `html.escape`d, plain-text alternative), chat text, and `publish_notification(owner_id, {"kind": "artifact_access_request", "artifact_id", "request_id", "url": "/artifacts/{id}#access-requests"})`. Link in email/chat: `{public_base_url}/artifacts/{id}#access-requests`.
  - `notify_declined(request: dict) -> None` — never raises; requester active → email subject "Your access request was declined", one neutral sentence, no artifact title, no reviewer, no reason; chat text with the same sentence.
  - `neutralise_chat(text: str) -> str` — truncate to 500 chars (append "…"), escape `&`, `<`, `>` as `&amp;`, `&lt;`, `&gt;` (Slack's own escaping), break `@` mentions by inserting a zero-width space after `@`, and break URL autolinking by replacing `://` with `:/​/`.
- [ ] **Step 1:** Write tests: `test_message_is_neutralised_per_channel` (email HTML contains `&lt;script&gt;`, chat text contains no `<@U123>`, no raw `@channel`, no clickable `https://`), `test_excerpt_truncated_at_500`, `test_owner_cap_20_per_day` (21st sends nothing), `test_inactive_owner_no_send`, `test_decline_notice_has_no_reviewer_or_title`, `test_send_failure_never_raises`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Wire `notify_owner` into `create_request` (only when `created=True`) and `notify_declined` into `decline`, both after commit; extend Task 2 tests with monkeypatched spies `test_create_notifies_owner_once`. Commit `feat(artifacts): access request notifications`.

### Task 4: REST API, audit, posture

**Files:**
- Create: `app/api/artifacts_access_requests.py`; Modify: `app/main.py` (router registration next to other artifacts routers)
- Modify: `src/audit_events.py`, `src/audit_posture.py`
- Modify: `tests/test_documentation_api_triple_surface.py` (`_COHORT` entries after Task 7; `_EXEMPT` for the create route: "human-only action, no MCP tool by design")
- Modify: `docs/api-reference.md` if routes are listed there
- Test: `tests/db_pg/test_artifact_access_requests_api_pg.py`

**Interfaces:**
- Routes (all `Depends(require_person_credential)`; service errors map through the existing artifacts error handler):
  - `POST /api/artifacts/access-requests` body `{share_id: str, message: str = ""}` → 201 `{id, status, created_at}` (200 when existing pending returned). No title/owner in response.
  - `GET /api/artifacts/access-requests?artifact_id=&status=pending` → `{items: [{id, artifact_id, artifact_title, requester: {id, name, email}, message, status, created_at, decided_at}]}` (owner/Admin only — this is the decider view).
  - `GET /api/artifacts/access-requests/mine?share_id=` → `{state: "form"|"pending"|"declined"|"has_access", request: {id, created_at}|null}`; non-eligible → 404 `artifact_not_found`.
  - `POST /api/artifacts/access-requests/{request_id}/approve` → updated row.
  - `POST /api/artifacts/access-requests/{request_id}/decline` → updated row.
  - `POST /api/artifacts/access-requests/{request_id}/withdraw` → updated row.
- Audit actions (category `mutation`, params ids only): `artifact.access_request.create`, `.approve`, `.decline`, `.withdraw`; lazy transitions log `artifact.access_request.resolve` / `.cancel` from the service with `user_id=None`. Posture: writes map to these actions; GET list/mine → `exempt:ui_support`.
- [ ] **Step 1:** Tests: `test_create_201_then_200_same_id`, `test_create_404_for_no_artifact_trashed_rotated`, `test_agent_pat_rejected_403`, `test_create_response_has_no_title_or_owner`, `test_list_requires_owner_or_admin`, `test_approve_flow_then_requester_can_read` (requester GET `/api/artifacts/{id}` 200 after approve), `test_decline_then_mine_state_declined`, `test_duckdb_501` (DuckDB backend → `requires_postgres_backend`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run file + `pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py -q` → PASS.
- [ ] **Step 5:** Commit `feat(artifacts): access request API`.

### Task 5: Request page and redirects

**Files:**
- Modify: `app/web/router.py` (`artifacts_handoff` ~:15005; new route `GET /artifacts/request-access` registered before the `/{full_path:path}` catch-all)
- Create: `app/web/templates/artifact_request_access.html` (`{% extends "base_ds.html" %}`, `ds.*` macros, `--ds-*` tokens, CSS in `head_extra`)
- Create: `app/web/static/js/artifact_request_access.js`
- Modify: `app/artifacts/reader_auth.py` (:762-767)
- Modify: `src/audit_posture.py` (`"GET /artifacts/request-access": "exempt:ui_support"`)
- Test: `tests/db_pg/test_artifact_request_access_page_pg.py`

**Interfaces:**
- Consumes: `eligible_artifact`, `page_state` (Task 2), `require_person_credential` semantics, `GET …/mine` and `POST /api/artifacts/access-requests` (Task 4).
- `artifacts_handoff`: where it raises 404 for `reader_level is None`, instead, when the user is a person credential and `eligible_artifact(share, user)` returns a row, `RedirectResponse(f"/artifacts/request-access?share={quote(share)}", 302)`; otherwise unchanged 404.
- `GET /artifacts/request-access?share=` (`get_optional_user`): anonymous → login redirect with `next` back to this URL; not eligible (incl. non-person principal) → same 404 as today; `HAS_ACCESS` → 302 to the reader URL (`service().reader_urls(artifact)["url"]`); else render template with context `{**_chrome_ctx(request, user), "share_id", "state", "requested_at", "message_max": 1000}` and headers `Cache-Control: no-store`, `Referrer-Policy: no-referrer`. Page `<title>` is "Request access". Copy (exact): headline "You need access to this artifact."; "Signed in as {email}." with a "Switch account" link to the existing sign-out-then-login path; textarea label "Message to the owner (optional)"; note "Your name, email and message will be visible to the owner and instance administrators."; button "Request access"; pending: "Request sent on {date}."; declined: "Your request was declined."; after submit success the JS swaps to the pending state.
- `reader_auth._credentials`: when signed in with no level, if the request is a top-level browser navigation (`GET`, `Sec-Fetch-Dest: document` or `Accept` contains `text/html`) and `eligible_artifact(share_id, user)` is truthy, raise a redirect to `{main_origin()}/artifacts/request-access?share=…` using the module's existing redirect/exception mechanism (same way `HandoffRequired` produces a redirect); API/raw/data requests keep `NotFound`.
- [ ] **Step 1:** Tests: `test_handoff_no_access_redirects_to_request_page`, `test_existing_reader_gets_artifact_not_request_page`, `test_request_page_leaks_no_metadata` (body lacks title and owner name/email), `test_rotated_link_keeps_404`, `test_trashed_keeps_404`, `test_anonymous_redirects_to_login`, `test_pending_state_rendered`, `test_reader_host_signed_in_html_redirects`, `test_reader_host_raw_keeps_404`, `test_no_store_and_no_referrer_headers`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Run file + `pytest tests/test_artifacts_web.py tests/test_design_system_contract.py -q` → PASS.
- [ ] **Step 5:** Verify in browser (launch config `agnes-dev`): screenshot of form and pending state. Commit `feat(artifacts): request-access page`.

### Task 6: Owner panel on artifact detail

**Files:**
- Modify: `app/web/templates/artifact_detail.html` (section `id="access-requests"`, rendered only for owner/Admin; check `web/mirrors.json` for a twin)
- Create: `app/web/static/js/components/access_requests_panel.js`
- Test: extend `tests/db_pg/test_artifact_request_access_page_pg.py` with `test_detail_panel_only_for_owner_and_admin`

**Interfaces:**
- Panel loads `GET /api/artifacts/access-requests?artifact_id={id}`; hidden when empty. Each row: requester name + email, message rendered as text (`textContent`, never `innerHTML`), relative date, buttons "Approve as Reader" and "Decline" calling Task 4 POSTs with `credentials: 'same-origin'`, then removing the row. Heading "Access requests".
- [ ] Steps: test → fail → implement → pass → browser check → commit `feat(artifacts): access requests panel`.

### Task 7: CLI and MCP

**Files:**
- Create: `cli/commands/artifact_access.py`; Modify: `cli/commands/artifact.py` (add_typer `access-requests` next to the artifact_decision/artifact_watch imports)
- Modify: `app/api/mcp/foundation_tools.py` (+ `FOUNDATION_TOOL_NAMES`), `src/audit_posture.py` `MCP_TOOL_POSTURE`
- Modify: `tests/test_documentation_api_triple_surface.py` `_COHORT`
- Test: `tests/test_cli_artifact_access_requests.py`, extend `tests/test_artifacts_mcp.py`

**Interfaces:**
- CLI: `agnes artifact access-requests list [ARTIFACT] [--status pending] [--json]`, `approve REQUEST_ID`, `decline REQUEST_ID`. `ARTIFACT` accepts id, share id or reader link like other artifact commands.
- MCP: `artifact_access_requests(artifact: str | None = None, status: str = "pending")` (read_only), `artifact_access_request_decide(request_id: str, decision: Literal["approve","decline"])`. Both call REST with `headers_fn()`; agent credentials are refused by `require_person_credential` server-side.
- [ ] Steps: tests (CLI with mocked `api_get/api_post`, MCP tool registered + parity) → fail → implement → pass (`pytest tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q`) → commit `feat(artifacts): access requests CLI and MCP`.

### Task 8: Docs, glossary, changelog

**Files:**
- Modify: `app/user_docs/artifacts.md` (section "Requesting access" and "Answering access requests"; no screen-position directions)
- Modify: `docs/artifacts.md` (Sharing section: existence disclosure decision and lifecycle)
- Modify: `GLOSSARY.md` `## Artifacts`: **Access request** — a signed-in person's request to an artifact's owner for Reader access, sent from a link they cannot open.
- Create: `changelog.d/artifact-access-requests.md` (`### Added`)
- [ ] Run `python3 scripts/verify_syncmap.py` and `pytest tests/test_changelog_integrity.py tests/test_document_links.py -q` → PASS. Commit `docs(artifacts): access requests`.

### Final verification

- [ ] `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`, then `--lane fast`.
- [ ] `/agnes-review`.

---

## Amendments after adversarial review (gpt-6-astra) — these OVERRIDE the task text above

A1. **Feature gate first.** Every new entry point (service `eligible_artifact`, REST router, request page, reader redirect) calls the existing `ensure_artifacts_enabled` (`app/artifacts/access.py:104`) before any lookup. Test `test_disabled_feature_404_everywhere`.

A2. **View-as excluded.** `require_person_credential` does not reject view-as. Request creation, decisions and the request page reject an active view-as session (`_view_as.active_ticket()` on main origin; the reader's own session `read_only`/view-as state on the reader host) with today's 404 (page) / 403 (API). Test `test_view_as_cannot_request_or_decide`.

A3. **No mutation on GET.** `page_state` and `list_requests` are pure projections: they compute effective state (requester already has access → shown as `has_access`/omitted from the pending list; artifact trashed or requester inactive → omitted) without writing. Transitions to `resolved`/`cancelled` happen only inside `approve`/`decline`. Add cookie-auth POST tests proving the CSRF/origin middleware (`app/middleware/csrf_origin.py`) rejects a cross-origin POST to the new routes.

A4. **Audience check is for the full resulting set.** Approval calls `audience_ok(artifact, user_ids=<all retained direct grantee ids> + [requester])`. Better: extract the sharing write path in `app/api/sharing.py` (`_validate_and_write_artifact_shares`, ~:686) into a reusable function `add_artifact_user_grant(artifact_id: str, user_id: str, level: str, *, actor: dict) -> GrantDiff` that runs under the same reach lock, re-checks owner/Admin live (as `sharing.py:716` does), guards audience, writes and bumps generation in one transaction; the service's approve uses it (passing the open connection or a callback for the request transition so grant + transition commit together). The PUT route keeps its behaviour.

A5. **Order of checks in decisions:** load request → authorize decider (current owner or Admin; else 404 `not_found`, no state hint) → under the lock re-read artifact/requester/access → if closed-by-reality, transition to `cancelled`/`resolved` and **commit**, then return 409 `request_closed` (do not raise inside the transaction that holds the transition). A failed `transition()` (already decided) always yields 409 `request_closed`, including on the "already has access" branch. `decline` applies the same reconciliation.

A6. **Split lookup from eligibility.** `resolve_link(share_id) -> dict | None` (gate + current share id + not trashed) and `request_eligible(artifact, user) -> bool` (person, active, not view-as, `reader_level(user, artifact) is None` — use `app.artifacts.reader_auth.reader_level`, which includes public-link readability, not `effective_level`). The page shows `has_access` (→ redirect to reader URL) for existing readers.

A7. **Reader-host redirect needs route handling.** `HandoffRequired` renders a 401 sign-in page, not a redirect (`app/api/artifacts_reader.py:433`). Add a dedicated exception (e.g. `AccessRequestable(share_id)`) raised from `_credentials` and handled in `_ReaderRoute` only for the document routes `/p/{share_id}` and `/p/{share_id}/review` (GET) as a 302 to `{main_origin()}/artifacts-access?share=…`; every other reader route (raw, meta, data, frame, export, source) keeps `NotFound`. Test both.

A8. **Explicit error translation.** The new REST router catches `ArtifactError` and maps it with the existing `_translate` (`app/api/artifacts.py:118`) — import or reuse, never assume a global handler. Test that 404/409/422/429 come back typed, not 500.

A9. **Route order.** Register the access-request API router before `app/api/artifacts.py`'s router (its `/api/artifacts/{artifact_id}` would swallow `/api/artifacts/access-requests`); test through the full app.

A10. **The request page is a React SPA page** (rule: new pages are React, `"spa": true, "legacy": false`, no Jinja twin, no new global JS/CSS under `app/web/static/`). Path **`/artifacts-access?share=<share_id>`** (avoids `/artifacts/{artifact_id}`), file route under `web/src/routes/`, entry in `web/spa-routes.json`; follow `docs/frontend-spa.md` and the `artifacts-preview` route as the pattern (incl. its test file). Handoff and reader redirect target this path. Anonymous handling and 404 rendering follow whatever the SPA shell does for authenticated pages; a 404 from the state endpoint renders the shell's standard not-found view. Remove `app/web/templates/artifact_request_access.html` and `app/web/static/js/artifact_request_access.js` from Task 5. `Cache-Control: no-store` + `Referrer-Policy: no-referrer` on the state endpoint response and, if the shell allows per-route headers, on the page.

A11. **Detail panel stays Jinja** but adds no new static file: its script lives inside `artifact_detail.html`'s existing page script/`head_extra` block. Check `web/mirrors.json` first.

A12. **Notification reloads ownership.** `notify_owner(request_id: str) -> None` reloads request, artifact (current `owner_user_id`) and requester right before sending; skips if the request is no longer pending.

A13. **Chat delivery without links/unfurls.** Neutralise also bare domains (insert a zero-width space before every `.` in tokens that look like `word.tld`), and send Slack with `unfurl_links=False, unfurl_media=False` and Slack-escaped text; if the shared sender (`services/slack_bot/sender.py:129`) cannot pass those flags, extend it with optional keyword parameters (default unchanged). Test asserts on the outgoing transport payload.

A14. **Owner listing filtered in SQL.** Repo `list(*, owner_user_id: str | None, artifact_id: str | None, status: str, limit: int, offset: int)` joins `artifacts` and filters `artifacts.owner_user_id = :owner` before `LIMIT`; Admin passes `owner_user_id=None`.

A15. **Endpoint obligations (CONTRIBUTING.md sync-map):** `response_model` on every route; `tests/test_endpoints_smoke.py` coverage on both backends (DuckDB → typed 501); `docs/api-reference.md` updated (not conditional); OpenAPI snapshot regenerated if the repo keeps one; CLI mutation parity cases. Tasks 4 and 7 are executed together as one unit so `test_documentation_api_triple_surface.py` is green at the end of the unit.

A16. **Cut `withdraw` from v1** (route, CLI, status). Status set: `pending|approved|declined|resolved|cancelled`. Keep `GET /api/artifacts/access-requests/mine?share_id=` (the SPA page needs its state); classify it in `_EXEMPT` as "requester's own browser-flow state; no CLI/MCP by design". Classification is path-based: `POST`+`GET /api/artifacts/access-requests` share one `_COHORT` entry (`artifact access-requests list`, `artifact_access_requests`).

A17. **List reads are audited.** `GET /api/artifacts/access-requests` → new action `artifact.access_request.list` (ids only) in `CATALOG` and `READ_POSTURE`; matching `MCP_TOOL_POSTURE` for the MCP list tool.

A18. **Real concurrency test.** `test_approve_preserves_concurrent_grant` runs approve and a sharing PUT on two threads with a barrier (pattern: `tests/db_pg/test_artifacts_reach_races_pg.py`) and asserts both grants survive; same for approve vs ownership transfer.

Execution units (sequential, same branch): U1 = Tasks 1-3; U2 = Tasks 4+7; U3 = Task 5; U4 = Tasks 6+8.
