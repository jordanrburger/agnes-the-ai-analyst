# Super Admin and Internal Data Access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Only a super admin names admins, grants transcript access and audit log access, changes server configuration and system secrets, and manages protected accounts; with the switch on, today's admin becomes a "Content admin" without those powers.

**Architecture:** One new module `app/auth/super_admin.py` owns the mode, the super admin set, the two rights and three FastAPI dependencies; every later task swaps existing `require_admin` gates for those dependencies or adds a guard built from its predicates. The super admin set is a seeded system group plus an operator-owned `instance.yaml` list; the two rights are `resource_grants` rows of two new `CAPABILITY` types, checked without the Admin pass-through. No schema migration.

**Tech Stack:** FastAPI, SQLAlchemy/Postgres (DuckDB legacy backend kept behaving as off), React (`web/src/patterns/`), Typer CLI, pytest with `seeded_app`.

**Spec:** `docs/superpowers/specs/2026-10-22-super-admin-and-internal-data-design.md` (owner decisions 1–16). Read it before any task.

## Global Constraints

- Everything is behind the rollout switch `super_admin`: `Switch(name="super_admin", purpose="rollout", issue=5252, introduced="2026-10-22", config_keys=("access", "super_admin_enabled"), env_var="", kind="bool", default=False, effect="live", category="security", editable=False, lock_reason="Turned on by the operator in instance.yaml next to access.super_admins; an admin must not be able to turn it on after pre-seeding the role or turn it off.")`.
- The mode is on only when the switch is on **and** `access.super_admins` resolves to at least one email; otherwise every new check behaves exactly like today's `require_admin`.
- `access.super_admins` (list of emails, compared lowercased) is read live; no API ever writes the `access` section.
- 403 details are exactly `super_admin_required`, `transcript_access_required`, `audit_log_access_required`.
- Stored group names stay `Admin` and (new) `Super Admin`; with the mode on the shown labels are `Content admin` and `Super admin`; with it off `Admin` shows as `Admin`.
- New resource types: `ResourceType.TRANSCRIPT_ACCESS = "transcript_access"`, `ResourceType.AUDIT_LOG_ACCESS = "audit_log_access"`, family `CAPABILITY`, singleton id equal to the type value.
- No migration (new types satisfy `ck_resource_grants_per_type_fk`; the group is seeded at boot).
- CLAUDE.md rules: no comments in added code; one `changelog.d/super-admin.md` fragment; `GLOSSARY.md`, `docs/RBAC.md`, `docs/CONFIGURATION.md`, `docs/feature-flags.md`, `app/user_docs/admin-access.md`, `app/user_docs/privacy-and-your-data.md` change in this branch; every changed route keeps an audit posture; no customer-specific content.
- Locally run only the tests a task names plus `python3 scripts/verify_syncmap.py`; never the full suite. Tests use `.venv/bin/pytest <files> -q -n 4`, read the real exit status, never pipe into `tail`.
- Super admin management and the two rights are not exposed as MCP tools (authority changes stay interactive); record each in `tests/test_documentation_api_triple_surface.py` `_EXEMPT` with that reason.

## Review Focus

1. An admin adds themselves (or anyone) to a group that holds `transcript_access` or `audit_log_access` → refused with `super_admin_required` (Task 5 test `test_admin_cannot_join_a_group_that_carries_a_right`).
2. Switch on, `access.super_admins` empty → mode off, `/api/health` reports `super_admin: misconfigured`, admins keep today's powers (Task 1 test `test_switch_without_listed_super_admin_stays_off`).
3. A super admin entered via view-as by someone else, or the subject of a closed admin gate → not a super admin (Task 1 test `test_view_as_subject_is_never_super_admin`).
4. An admin creates, invites, resets or sets the password of an account whose email is listed in `access.super_admins`, while the switch is still off → refused (Task 7 test `test_listed_email_cannot_be_prepared_by_an_admin`).
5. An admin's chat sandbox replays a transcript or audit route through the broker → refused (Task 1 test `test_broker_treats_new_gates_as_admin_routes` plus Task 2/3 sweeps).

---

### Task 1: Mode, super admin set, the two rights and the dependencies

**Files:**
- Create: `app/auth/super_admin.py`
- Modify: `app/switches.py` (add the switch), `app/resource_types.py` (two types + specs), `src/db.py:3979-3988` (`SYSTEM_SUPER_ADMIN_GROUP = "Super Admin"`, not in `_SYSTEM_GROUPS_SEED`), `src/repositories/user_groups.py:117` and `src/repositories/user_groups_pg.py:116` (add `ensure_system_strict`), `app/main.py:~1976` (seed via strict), `app/api/broker.py:~173` (`_route_requires_admin`), `app/api/health.py` (report)
- Test: `tests/test_super_admin_core.py` (new), `tests/db_pg/test_super_admin_group_pg.py` (new)

**Interfaces:**
- Produces (all in `app/auth/super_admin.py`):
  - `access_settings() -> dict` — `get_value("access", default={}) or {}`; the single seam tests monkeypatch.
  - `listed_super_admin_emails() -> frozenset[str]`
  - `super_admin_mode() -> bool` — False on the DuckDB app-state backend (`not use_pg()`), whatever the switch says.
  - `super_admin_status() -> Literal["off", "on", "misconfigured", "unsupported_backend"]`
  - `is_super_admin(user_id: str, conn=None) -> bool` — mode off: `is_user_admin(user_id, conn)`; mode on: False for `is_narrowed_subject`/`is_admin_closed_subject`, else email in the listed set, member of `Super Admin`, or the scheduler system user (`app/auth/scheduler_token.py`, operator-held env secret).
  - `holds_right(user_id: str, right: ResourceType, conn=None) -> bool` — mode off: `is_user_admin`; on: `is_super_admin` or an explicit grant of `(right, right.value)` to one of the user's groups (Everyone included), never via the Admin pass-through.
  - `can_read_transcripts(user_id, conn=None) -> bool`, `can_read_audit_log(user_id, conn=None) -> bool` — `holds_right` with the matching type.
  - `is_protected_account(user_id: str, conn=None) -> bool` — mode on: super admin or holder of either right by explicit grant; off: False.
  - `is_protected_group(group: dict, conn=None) -> bool` — mode on: name `Admin` or `Super Admin`, or the group holds a grant of either right; off: False.
  - `group_display_name(group: dict) -> str`
  - Dependencies with `require_admin`'s calling convention (plain `def`, `user=Depends(get_current_user)`, `conn=Depends(_get_db)`, return `user`): `require_super_admin`, `require_transcript_access`, `require_audit_log_access`. Each hard-denies restricted principals and `admin_gate_closed` first; with the mode off each returns `require_admin(user, conn)`; with it on, a non-holder gets 403 with the detail above. `require_super_admin` also honours `elevation_paused()` like `require_admin`.
  - `SUPER_ADMIN_GATES: tuple = (require_super_admin, require_transcript_access, require_audit_log_access)`
- Produces in repos: `ensure_system_strict(name: str, description: str) -> dict | None` — returns the existing system row, creates one, or returns `None` and logs an error when a non-system group of that name exists (never promotes).

- [ ] **Step 1: Add the shared fixture and write the failing tests.** In `tests/conftest.py` add fixture `super_admin_on` returning a callable `enable(emails: Sequence[str]) -> None` that monkeypatches `app.auth.super_admin.access_settings` to `{"super_admin_enabled": True, "super_admins": list(emails)}`; every later task uses it. Tests in `tests/test_super_admin_core.py` (`seeded_app` users `admin1`, `analyst1`):
  - `test_mode_is_off_by_default` → `super_admin_mode() is False` and `is_super_admin("admin1") is True`, `can_read_transcripts("admin1") is True`.
  - `test_switch_without_listed_super_admin_stays_off` → enabled with `[]` gives `super_admin_status() == "misconfigured"`, `super_admin_mode() is False`.
  - `test_listed_email_is_super_admin` → with `["admin@test.com"]`, `is_super_admin("admin1") is True`, `is_super_admin("analyst1") is False`.
  - `test_admin_loses_rights_when_mode_on` → with `["root@test.com"]`, `can_read_transcripts("admin1") is False`, `can_read_audit_log("admin1") is False`, `is_user_admin("admin1") is True`.
  - `test_explicit_grant_gives_right_to_a_non_admin` → grant `(Everyone or a test group, "transcript_access", "transcript_access")` makes `can_read_transcripts("analyst1") is True` and `can_read_audit_log("analyst1") is False`.
  - `test_view_as_subject_is_never_super_admin` → with the subject narrowed (`app.auth.view_as` active ticket for `admin1`), `is_super_admin("admin1") is False`.
  - `test_dependencies_collapse_to_require_admin_when_off` and `test_dependencies_refuse_with_typed_detail_when_on` → call each dependency directly; assert `HTTPException.detail` values from Global Constraints.
  - `test_broker_treats_new_gates_as_admin_routes` → a throwaway route using `Depends(require_transcript_access)` makes `broker._route_requires_admin(app, "GET", path) is True`.
  - `test_access_section_is_never_server_config_editable` → `"access" not in app.api.admin._EDITABLE_SECTIONS`.
  - `test_duckdb_backend_reports_unsupported` → with `use_pg` patched False and the switch on, `super_admin_status() == "unsupported_backend"` and `super_admin_mode() is False`.
  - `test_scheduler_is_super_admin_in_mode` → the scheduler system user resolves `is_super_admin(...) is True`.
- [ ] **Step 2: Write** `tests/db_pg/test_super_admin_group_pg.py::test_ensure_system_strict_never_promotes` → a pre-created non-system `Super Admin` group makes `ensure_system_strict` return `None` and leaves `is_system` false; a clean DB gets a system row.
- [ ] **Step 3: Run both files, expect failures** (`ImportError` / missing names).
- [ ] **Step 4: Implement** the module, switch, resource types (display names "Transcript access", "Audit log access"; `list_blocks` returning the singleton like `_data_app_authoring_blocks`), `SYSTEM_SUPER_ADMIN_GROUP`, `ensure_system_strict` on both repos, seeding in `app/main.py`, broker recognition (`_route_depends_on` for each of `SUPER_ADMIN_GATES` in addition to `require_admin`), and `"super_admin": super_admin_status()` in the `/api/health` payload.
- [ ] **Step 5: Run the two files plus `tests/test_switches.py tests/test_broker_routes.py tests/test_resource_types*.py`, expect PASS.**
- [ ] **Step 6: Commit** `feat(auth): super admin mode, rights and gates (off by default)`.

### Task 2: Transcripts behind transcript access

**Files:**
- Modify: `app/api/admin_sessions.py` (every route), `app/api/admin_user_sessions.py:157/266/344`, `app/api/conversations_export.py:115`, `app/api/admin_session_analysis.py` (every route except `/audit`, which is Task 3), `app/api/admin_chat.py:328/374/408`, `app/agent_run_access.py:56` (`BASIS_ADMIN` only when `can_read_transcripts`), `src/corporate_memory/evidence_links.py:58`, `app/api/admin_telemetry_ingest.py:184`, the issues list/read routes for session-analysis-filed issues, `app/web/spa.py:~876` + `web/pages/admin.sessions*.json`, `admin.session-analysis.json`, `cli/commands/admin_sessions.py` help text
- Test: `tests/test_super_admin_transcript_gates.py` (new)

**Interfaces:**
- Consumes: `require_transcript_access`, `can_read_transcripts`, `super_admin_on` fixture (Task 1).
- Produces: `SpaRoute.requires: Literal["admin", "transcript_access", "audit_log_access", "super_admin"]` parsed from the page record key `"requires"` (default `"admin"` when `admin` is true); `_make_handler` picks the matching dependency.

Read routes use `Depends(require_transcript_access)` alone, so a non-admin holder can read. Write actions on these surfaces (annotation PUT/DELETE, reprocess, prune, download-all, session-analysis runs and taxonomy edits) keep `Depends(require_admin)` **and** add `Depends(require_transcript_access)`.

- [ ] **Step 1: Write the failing sweep** `test_transcript_routes_refuse_admin_without_the_right` — parametrized over a module-level `TRANSCRIPT_ROUTES` list of `(method, path_template)` built from the files above; with `super_admin_on(["root@test.com"])` each call as `admin1` returns 403 `transcript_access_required`; with the mode off each returns anything but 403.
- [ ] **Step 2: Write** `test_non_admin_holder_reads_but_cannot_act` (analyst with the grant: `GET /api/admin/sessions/list` → 200, `PUT …/annotation` → 403 `Admin access required`), `test_agent_run_transcript_admin_basis_needs_the_right`, `test_telemetry_identity_reassign_needs_the_right`, `test_session_analysis_issues_hidden_without_the_right`, `test_spa_route_requires_transcript_access`.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Swap the dependencies and predicates** listed above; keep each route's audit posture.
- [ ] **Step 5: Run the new file plus `tests/test_admin_sessions_*.py tests/test_api_admin_user_sessions.py tests/test_admin_session_analysis*.py tests/test_audit_read_posture.py tests/test_route_auth_guard.py tests/test_spa_*.py`, expect PASS.**
- [ ] **Step 6: Commit** `feat(auth): transcripts need transcript access in super admin mode`.

### Task 3: Audit log behind audit log access

**Files:**
- Modify: `app/web/router.py:5284` (`/admin/activity` page, via `requires`), `app/api/activity.py:119/276/290`, `app/api/observability.py:87/184/263`, `app/api/admin_user_sessions.py:429`, `app/api/admin_session_analysis.py:709`, `app/api/query.py:922` and `app/api/v2_sample.py:445` (the `agnes_audit` row filter), `web/pages/admin.activity.json`
- Test: `tests/test_super_admin_audit_gates.py` (new)

**Interfaces:**
- Consumes: `require_audit_log_access`, `can_read_audit_log`.
- Produces: `internal_rows_unscoped(user, table_id: str, conn) -> bool` in `app/api/query.py` (replaces the direct `is_unrestricted_admin` use): `is_unrestricted_admin(user, conn)` and, for `agnes_audit`, also `can_read_audit_log(user["id"], conn)`. `v2_sample.py` calls the same function.

All audit surfaces are reads: `Depends(require_audit_log_access)` alone, so a non-admin holder reads them; nothing else of the admin shell opens for that holder.

- [ ] **Step 1: Write the failing sweep** `test_audit_routes_refuse_admin_without_the_right` over `AUDIT_ROUTES`, same shape as Task 2.
- [ ] **Step 2: Write** `test_agnes_audit_rows_are_own_only_without_the_right` (admin1 on a full-surface token, mode on: `SELECT DISTINCT user_id FROM agnes_audit` via `/api/query` returns only `admin1`; other `agnes_*` tables still unscoped) and `test_holder_reads_everyones_audit_rows`.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement.** Per-object histories named in the spec's table (agent share history, marketplace history, store submission audit, usage aggregates) stay untouched.
- [ ] **Step 5: Run the new file plus `tests/test_activity_api.py tests/test_internal_tables_stack_gated.py tests/test_internal_data_source.py tests/db_pg/test_parity_internal_sample.py`, expect PASS.**
- [ ] **Step 6: Commit** `feat(auth): audit log needs audit log access in super admin mode`.

### Task 4: View-as needs transcript access

**Files:**
- Modify: `app/web/router.py:5602/5646` (enter), `app/auth/view_as.py` (refuse protected targets)
- Test: `tests/test_view_as_readonly.py` (extend)

- [ ] **Step 1: Write** `test_view_as_needs_transcript_access_in_super_admin_mode` (admin1 without the right → 403 `transcript_access_required`) and `test_view_as_into_a_protected_account_is_refused` (holder views as a super admin → 403 `super_admin_required`).
- [ ] **Step 2: Run, expect FAIL. Step 3: implement. Step 4: run `tests/test_view_as_readonly.py tests/test_chat_view_as_read_only.py`, expect PASS. Step 5: commit** `feat(auth): view-as needs transcript access in super admin mode`.

### Task 5: Membership, rights grants and directory mappings are super-admin only

**Files:**
- Modify: `app/auth/router.py:161` (`/auth/bootstrap` also adds the first user to `Super Admin` as `system_seed`), `cli/commands/admin.py:2372` (break-glass gains `grant-super-admin`, writing `source='cli_break_glass'`), `app/api/access.py:1218/1261/2304/2359` (membership), group create/rename (reserve `Super Admin`, case-insensitive), `/api/admin/grants`, `/grants:batch` `:2124` and grant delete (the two types), `app/api/admin_group_sources.py:257` and `app/api/admin_group_sources_entra.py:173` (whole config writes, which carry `admin_group`), group payloads (add `display_name` from `group_display_name`), `cli/commands/admin.py:1887/1900` messages, new `cli/commands/admin_super_admin.py` (`agnes admin super-admin list|add|remove` over new REST `GET/POST/DELETE /api/admin/super-admins[/{user_id}]`), delete dead `app/api/users.py:276 _set_admin_membership`
- Modify UI: `web/src/features/admin-access/` — a "Super admins" section and the two rights in the grant picker, both shown only when the session is a super admin; group rows use `display_name`
- Test: `tests/test_super_admin_membership.py` (new), `web/src/features/admin-access/*.test.tsx` (extend)

**Interfaces:**
- Consumes: `is_protected_group`, `require_super_admin`, `group_display_name`.
- Produces: `guard_protected_group(group: dict, user: dict, conn) -> None` in `app/auth/super_admin.py` — raises 403 `super_admin_required` when `is_protected_group(group)` and not `is_super_admin(user["id"])`. Also `GET /api/me` gains `is_super_admin: bool` for the UI.

- [ ] **Step 1: Write the failing tests:** `test_bootstrap_user_is_super_admin`, `test_break_glass_grants_super_admin`, `test_admin_cannot_add_or_remove_admins`, `test_admin_cannot_join_a_group_that_carries_a_right`, `test_admin_cannot_grant_or_revoke_a_right`, `test_super_admin_names_another_super_admin`, `test_listed_super_admin_cannot_be_removed_through_the_api`, `test_super_admin_group_name_is_reserved`, `test_group_sources_config_is_super_admin_only`, `test_group_payload_shows_content_admin_label` (mode on → `display_name == "Content admin"`, `name == "Admin"`; off → `"Admin"`).
- [ ] **Step 2: Run, expect FAIL. Step 3: implement REST, CLI, UI. Step 4: run the new file plus `tests/test_web_admin_access.py tests/test_groups_mapped_email.py tests/test_access_vocabulary.py tests/test_documentation_api_triple_surface.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py` and `pnpm --dir web check`, expect PASS. Step 5: commit** `feat(auth): only a super admin changes admins, super admins and rights`.

### Task 6: Server configuration and system secrets are super-admin only

**Files:**
- Modify: `app/api/admin.py:8904` (`POST /api/admin/server-config`), `:16591` (`POST /api/admin/configure`), every other overlay writer (`app/api/admin_group_sources.py:205`, `app/api/admin_kai_e2b_key.py:75`, `app/api/artifacts_admin.py:318`, `app/api/db_state.py:476/482`, and callers of `app/secrets.py:66 persist_overlay_token`: `admin_chat.py:225`, `marketplaces.py:419`, the initial-workspace PAT), system secret routes (`admin_ai_key.py`, `admin_chat.py:206/248`, `admin_kai_e2b_key.py`, `admin_sso.py:216/281/298`, `admin_group_sources_entra.py:213/233`, `admin_group_sources.py:313`, `admin_otlp_headers.py`, `artifacts_usage_telemetry_admin.py`, `admin_product_events.py:348/368`, Slack/Jira/support/voice/push secret routes, `admin_wallet_secrets.py`, `artifacts_store_credentials_admin.py`)
- Leave with admins: `admin_source_connections.py:2111/2168`, `admin_datasource_secrets.py`, `admin_mcp.py:1763/1800`, marketplace repository CRUD apart from its PAT
- Test: `tests/test_super_admin_config_and_secrets.py` (new)

**Interfaces:**
- Consumes: `require_super_admin`.
- Produces: `SUPER_ADMIN_CONFIG_ROUTES` and `SUPER_ADMIN_SECRET_ROUTES` (module-level lists of `(method, path)` in the test file, reused by Task 9's guard).

GET routes of server-config stay `require_admin` (secrets masked); every write moves to `require_super_admin`. Marketplace PATs are system secrets: the PAT field moves, the repository list does not.

- [ ] **Step 1: Write the failing sweeps** `test_config_writes_are_super_admin_only`, `test_system_secret_writes_are_super_admin_only`, `test_connection_secrets_stay_with_admins`, `test_config_reads_stay_with_admins`.
- [ ] **Step 2: Run, expect FAIL. Step 3: swap the gates. Step 4: run the new file plus `tests/test_admin_server_config*.py tests/test_cli_api_parity.py tests/test_route_auth_guard.py`, expect PASS. Step 5: commit** `feat(auth): server configuration and system secrets are super-admin only`.

### Task 7: Protected accounts and account links

**Files:**
- Modify: `app/api/users.py:346` (create, invite), `:696` delete, `:725` reset-password, `:757` set-password, `:780/:796` deactivate/activate, `:818` identity relink; `app/api/admin_sso.py:430`; binding deletes `app/api/admin_group_sources.py:411`, `admin_group_sources_entra.py:317`; `app/api/tokens.py:334/346`; `app/api/admin_user_sessions.py:488`; transfers `app/api/admin_agents.py:324` and the artifact transfer route; CLI `cli/commands/admin.py:1719/1733`
- Test: `tests/test_super_admin_accounts.py` (new)

**Interfaces:**
- Consumes: `is_protected_account`, `is_super_admin`, `listed_super_admin_emails`.
- Produces: `guard_protected_account(target_user_id: str, actor: dict, conn) -> None` (403 `super_admin_required`) and `guard_listed_email(email: str, actor: dict, conn) -> None` in `app/auth/super_admin.py`. `guard_listed_email` applies **whenever the email is listed, switch on or off**.

Rules (mode on): a reset, set-password or invite link is never in the response to an admin who is not a super admin; it is emailed to the person; when email is not configured the route answers 409 `link_needs_super_admin` for an admin and returns the link only to a super admin. `set-password` for another person is super-admin only. Every write in the file list targeting a protected account is super-admin only.

- [ ] **Step 1: Write the failing tests:** `test_reset_link_never_returned_to_an_admin`, `test_invite_link_never_returned_to_an_admin`, `test_super_admin_gets_the_link_without_email`, `test_set_password_for_others_is_super_admin_only`, `test_protected_account_writes_are_super_admin_only` (parametrized over the write routes), `test_listed_email_cannot_be_prepared_by_an_admin` (switch off, email listed: create/invite/reset/set-password/relink → 403).
- [ ] **Step 2: Run, expect FAIL. Step 3: implement. Step 4: run the new file plus `tests/test_api_users*.py tests/test_tokens*.py tests/test_admin_sso*.py`, expect PASS. Step 5: commit** `feat(auth): admins cannot take over protected accounts or receive account links`.

### Task 8: Code on the server and secret redirection

**Files:**
- Modify: `app/api/scripts.py:75/135`, `app/api/admin_mcp.py:1216` (create/update of a stdio source), `app/api/admin_mcp.py:234` (`auth_secret_env` through the same allowlist as `app/api/admin.py:806 _validate_secret_env_names_in_patch`), `app/api/db_state.py:476/482`
- Test: `tests/test_super_admin_code_paths.py` (new)

- [ ] **Step 1: Write** `test_scripts_are_super_admin_only`, `test_stdio_mcp_source_is_super_admin_only`, `test_http_mcp_source_stays_with_admins`, `test_mcp_secret_env_outside_allowlist_is_refused` (422, also with the mode off — this one is a plain security fix), `test_db_migrate_is_super_admin_only`.
- [ ] **Step 2: Run, expect FAIL. Step 3: implement. Step 4: run the new file plus `tests/test_scripts*.py tests/test_admin_mcp*.py tests/test_db_state*.py`, expect PASS. Step 5: commit** `feat(auth): server code paths are super-admin only`.

### Task 9: Whole-surface guard, docs and Content admin wording

**Files:**
- Create: `tests/test_super_admin_surface_guard.py`
- Modify: `GLOSSARY.md` (Super admin, Content admin, Transcript access, Audit log access, Protected account; "admin" for the restricted role on the avoid list), `docs/RBAC.md`, `docs/CONFIGURATION.md` (`access.super_admins`, `access.super_admin_enabled`, where to set them on a fleet VM: `/data/state/instance.yaml`), `docs/feature-flags.md`, `app/user_docs/admin-access.md`, `app/user_docs/privacy-and-your-data.md`, CLI help strings that name the role, `changelog.d/super-admin.md`
- Test: the new guard plus `tests/test_changelog_integrity.py tests/test_feature_flags_doc*.py tests/test_user_docs*.py`

- [ ] **Step 1: Write** `test_every_route_in_the_inventory_uses_its_gate` — imports the route lists from Tasks 2, 3, 5, 6, 7, 8 and asserts each route's dependency tree contains the expected gate (via `app.api.broker._route_depends_on`); and `test_no_new_admin_route_reads_transcript_tables` — any `require_admin`-only GET route whose handler module imports `chat_messages`/session export helpers fails with a message naming the route (a ratchet with today's allowlist empty).
- [ ] **Step 2: Run, expect PASS** (the gates are in place from earlier tasks; a FAIL names the missed route — fix it in the owning file).
- [ ] **Step 3: Write the docs** describing both states (switch off: Admin as today; on: Content admin, Super admin, the two rights, the accepted gaps from the spec's threat model).
- [ ] **Step 4: Run** `python3 scripts/verify_syncmap.py` and the doc tests, expect 0 blocking / PASS.
- [ ] **Step 5: Commit** `docs: super admin, content admin and internal data rights`.

---

## Execution notes

- Task 1 first; Tasks 2–8 touch disjoint route files and may run in parallel worktrees once Task 1 is on the branch; Task 9 last.
- Every task works on branch `zs/super-admin-internal-data-design` (draft PR #5252) or a child branch merged back into it.
- Before Task 9, merge `origin/main` once and rerun each task's test files.
