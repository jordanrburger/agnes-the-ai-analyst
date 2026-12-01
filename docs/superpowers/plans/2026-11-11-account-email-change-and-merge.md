# Account Email Change and Merge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An Agnes account survives a change of the person's email at the identity provider: admins can change an account's email and merge a duplicate account completely, and an External SSO Sign-in follows the IdP's new email by itself.

**Architecture:** A new `src/accounts/` package owns one reference registry (every column that points at an account by id or by email, classified move/keep), a move engine that rewrites references inside one Postgres transaction with a savepoint fallback for conflicts, and two services built on it — `change_account_email` and `merge_accounts`. REST endpoints in `app/api/users.py`, CLI commands in `cli/commands/admin.py`, and a hook in `bind_external_identity` call those services. A guard test keeps the registry complete as the schema grows.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core on Postgres, Alembic, Typer CLI, pytest with the `tests/db_pg` pgserver harness.

**Spec:** `docs/superpowers/specs/2026-11-11-account-email-change-and-merge-design.md`

## Global Constraints

- Rollout switch `account_email_change_and_merge`: `purpose="rollout"`, `default=False`, `effect="live"`, `kind="bool"`, `category="product"`, `config_keys=("features", "account_email_change_and_merge")`, `env_var=""`, `editable=True`, `introduced="2026-11-11"`, `issue=<the feature's GitHub issue, else the PR number>`.
- Switch off: the SSO callback behaves exactly as before; `POST /api/users/{user_id}/email` and `POST /api/users/{user_id}/merge` answer `404 feature_disabled`.
- Postgres only: on DuckDB both services raise `RequiresPostgresBackend` (the app answers 501).
- Privileged addresses: an address in `listed_super_admin_emails()` or equal to `normalize_email(SEED_ADMIN_EMAIL)` is never renamed onto or away from, for any actor → `409 privileged_address`.
- Tombstone address of a merged account: `f"{merged_id}@merged.invalid"`.
- The audit trail (`audit_log`) is never rewritten.
- Nothing is deleted by a merge; a colliding row stays on the merged account. The only replaced rows are orphan rows in `user_workdirs` under a new address no account holds.
- No comments in added code (CLAUDE.md rule 2); the why goes in the PR.
- Not MCP-exposed: both routes get a reasoned entry in `tests/test_documentation_api_triple_surface.py`, like `/api/users/{user_id}/identity-relink`.
- Authorization: `require_super_admin` (falls back to `require_admin` when super admin mode is off).
- Audit catalog actions: `user.email_change`, `user.merge`, `sso.identity.email_drift`. Params carry ids, counts, `source`, `relink`, `kept_email`, reason codes — never email addresses.
- No customer names or domains anywhere; examples use `example.com`.

## Review Focus

1. **A colliding email-keyed row under the final address in a merge with `keep_email="merged"`** — the survivor's row must win, the duplicate's stay under the tombstone (Task 6, `test_merge_keep_merged_email_survivor_rows_win`).
2. **Both accounts hold a Linked identity** — the most recently used one ends on the survivor, and the person's next SSO sign-in reaches the survivor, not the deactivated account (Task 6, `test_merge_swaps_to_most_recent_linked_identity`).
3. **A PAT minted on the duplicate** keeps authenticating after the merge, now as the survivor (Task 6, `test_merge_moves_pat_and_it_authenticates_as_survivor`).
4. **An IdP rename onto a super-admin-listed address** never renames, and the sign-in still lands on the original account (Task 5, `test_sso_follow_refuses_listed_address`).
5. **A failure halfway through a merge** leaves both accounts exactly as before (Task 6, `test_merge_rolls_back_on_self_check_mismatch`).

---

### Task 1: Switch, data model, package skeleton

**Files:**
- Modify: `app/switches.py` (append a `Switch` after `memory_check_recovery`)
- Create: `migrations/versions/0704_account_merges.py`
- Create: `src/repositories/account_merges_pg.py`
- Modify: `src/repositories/__init__.py` (factory `account_merges_repo()`, PG-only like `user_external_identities_repo`)
- Create: `src/accounts/__init__.py` (empty), `src/accounts/errors.py`
- Test: `tests/db_pg/test_account_merges_repo_pg.py`

**Interfaces:**
- Produces: `class AccountChangeRefused(Exception)` with attributes `code: str`, `message: str`, `status: int` (409 default, 404 for missing accounts) in `src/accounts/errors.py`.
- Produces: `def feature_on() -> bool` in `src/accounts/__init__.py` → `bool(switch_value("account_email_change_and_merge"))`.
- Produces: table `account_merges(merged_user_id TEXT PK REFERENCES users(id), survivor_user_id TEXT NOT NULL REFERENCES users(id), merged_by TEXT NOT NULL, merged_at TIMESTAMPTZ NOT NULL DEFAULT now(), kept_email TEXT NOT NULL CHECK (kept_email IN ('survivor','merged')), report JSONB NOT NULL, files_status TEXT NOT NULL CHECK (files_status IN ('pending','done','partial')), files_report JSONB NOT NULL DEFAULT '{}')` plus index on `survivor_user_id`. `down_revision = "0522_data_app_owner_alerts"`.
- Produces: `AccountMergesPgRepository` with `insert(conn, *, merged_user_id, survivor_user_id, merged_by, kept_email, report) -> None` (takes the caller's open connection, so it joins the merge transaction), `get(merged_user_id) -> dict | None`, `merged_into(user_id) -> str | None`, `set_files(merged_user_id, status, files_report) -> None`.

- [ ] **Step 1: Write the failing repo test** — `test_insert_get_and_files_round_trip(pg_engine)`: insert a merge for two seeded users inside `pg_engine.begin()`, assert `get()` returns `kept_email == "merged"` and `files_status == "pending"`, `merged_into(merged) == survivor`, `merged_into(survivor) is None`; `set_files(merged, "done", {"moved": 2})` then `get()["files_status"] == "done"`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/db_pg/test_account_merges_repo_pg.py -q` — expect ImportError/failure.
- [ ] **Step 3: Implement** the migration, repo, factory, switch, errors, `feature_on`.
- [ ] **Step 4: Run** the test (PASS) and `.venv/bin/pytest tests/test_switches.py tests/test_backend_split_guard.py -q` (PASS).
- [ ] **Step 5: Commit** `feat(accounts): merge record table and rollout switch`.

### Task 2: Reference registry and its guard

**Files:**
- Create: `src/accounts/catalog.py`
- Create: `src/accounts/references.py`
- Test: `tests/db_pg/test_account_references_guard.py`

**Interfaces:**
- Produces in `catalog.py`:
  - `def fk_user_id_columns(conn) -> list[tuple[str, str]]` — every `(table, column)` with a foreign key to `users(id)`, from `pg_constraint`.
  - `def candidate_user_columns(conn) -> list[tuple[str, str]]` — base-table columns in `public` whose name matches `USER_COLUMN_PATTERN` (exported regex: `user_id`, `*_user_id`, `owner_id`, `*_by`, `*_by_user`, `actor*`, `principal_*`, `*email*`, `*_emails`), excluding `users` itself.
  - `def json_columns(conn) -> list[tuple[str, str]]` — base-table `json`/`jsonb` columns.
- Produces in `references.py`:
  - `@dataclass(frozen=True) class Ref: table: str; column: str; kind: Literal["user_id", "email", "principal", "handler"]; policy: Literal["move", "keep"]; reason: str = ""; principal_type_column: str = ""; principal_user_value: str = ""; handler: str = ""`.
  - `REFS: tuple[Ref, ...]` — one entry per non-FK candidate column and per FK column whose policy is `keep` or needs a handler.
  - `HANDLERS: dict[str, Callable[[Connection, str, str], int]]` keyed by `Ref.handler`; each takes `(conn, old, new)` and returns rows changed. Handlers named: `agent_exchange_allowed_emails`, `workflow_person_bindings`, `source_connection_user_email`, `artifact_authorship` (delegates to Task 6's service method; registered there).
  - `def id_refs(conn) -> list[Ref]` — FK columns (default `move`) merged with `REFS` of kind `user_id`/`principal`/`handler`, `REFS` overriding.
  - `def email_live_refs() -> list[Ref]` — `REFS` with `kind == "email"` and `policy == "move"`.
  - `IDENTITY_TABLES: dict[str, str]` — `{"user_external_identities": "last_login_at", "group_sync_state": "synced_at", "teams_identities": "bound_at"}` (recency column per table; these are moved by Task 6's swap rule, so their refs are `keep` with reason `identity swap`).
- Classification rules (spec, Part 4): ids `move` (attribution columns included); `audit_log.user_id` and any tamper-evident record `keep: audit trail`; email live keys `move` — exactly the list in the spec's *Why* §3 minus `user_org_attributes.email` / `manager_email` (`keep: import-owned`); email labels (`added_by`, `assigned_by`, `updated_by`, `resolved_by`, `registered_by`, `muted_by`, `decided_by` when they hold emails, `issue_reports.created_by_email`, `issue_comments.author_email`, `store_submissions.submitter_email`, `marketplace_registry.curator_email`, `session_annotations.updated_by_email`, `user_external_identities.email_at_link`, `group_sync_state.login_at_link`) `keep: historical label`; false positives (`partition_by`, `clustered_by`, `email_sent_at`, `email_mode`, `email_domain`, `allowed_email_domains`, `sp_*` SharePoint principal snapshots of remote principals) `keep: not a user reference`. For each `*_by` column, read one INSERT site to see whether it stores an id or an email before classifying.

- [ ] **Step 1: Write the guard test** `test_every_user_reference_column_is_classified(pg_engine_at_head)`: every column in `candidate_user_columns(c)` that is not in `fk_user_id_columns(c)` must have a `Ref` in `REFS`; failure message lists each `table.column` and says "classify it in src/accounts/references.py (move/keep with a reason)". Second test `test_every_registry_entry_names_a_real_column`: each `Ref` exists in `information_schema.columns`; every `keep` has a non-empty `reason`; every `handler` ref names a key of `HANDLERS` (artifact handler excepted until Task 6 — assert after Task 6 lands).
- [ ] **Step 2: Run** — expect FAIL listing ~250 columns.
- [ ] **Step 3: Implement** `catalog.py` and classify every listed column in `REFS`.
- [ ] **Step 4: Run** the guard (PASS).
- [ ] **Step 5: Commit** `feat(accounts): registry of every column that references an account`.

### Task 3: Move engine

**Files:**
- Create: `src/accounts/moves.py`
- Test: `tests/db_pg/test_account_moves_pg.py`

**Interfaces:**
- Consumes: `Ref`, `HANDLERS` (Task 2).
- Produces:
  - `@dataclass class ColumnResult: before: int; moved: int; kept_conflict: int` (`before` = rows matching `old` at start).
  - `def move_ref(conn, ref: Ref, old: str, new: str) -> ColumnResult` — `user_id`/`email` kinds: count, then `UPDATE t SET c = :new WHERE c = :old` inside `conn.begin_nested()`; on `sqlalchemy.exc.IntegrityError` roll the savepoint back and update row by row (`SELECT ctid … WHERE c = :old`, one savepoint per `ctid`), counting the rows that still fail as `kept_conflict`. `principal` kind adds `AND <principal_type_column> = :principal_user_value`. `handler` kind calls `HANDLERS[ref.handler](conn, old, new)` and reports `moved` = its return.
  - `def move_all(conn, refs: list[Ref], old: str, new: str) -> dict[str, ColumnResult]` keyed `"table.column"`, skipping `policy == "keep"`.
  - `def remaining(conn, refs: list[Ref], value: str) -> dict[str, int]` — rows still equal to `value`, per move-policy ref (used by the self-check).
  - `def scan_unhandled_json(conn, needles: list[str], json_cols: list[tuple[str, str]], exclude: set[str]) -> dict[str, int]` — `col::text LIKE '%' || needle || '%'` counts, skipping `audit_log` and tables in `exclude`.

- [ ] **Step 1: Write failing tests** (exception 3 — non-obvious logic): `test_move_ref_bulk_moves_all_rows`; `test_move_ref_conflicting_row_stays_and_is_counted` — two `user_group_members` rows for `old` (groups g1, g2), one for `new` (g1): result `before == 2, moved == 1, kept_conflict == 1`, and the `old` row in g1 still exists; `test_principal_ref_moves_only_user_principals` on `data_app_collaborators` (a `group` principal with the same id string is untouched).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `moves.py`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(accounts): reference move engine with conflict fallback`.

### Task 4: Change an account's email — service, endpoint, CLI

**Files:**
- Create: `src/accounts/email_change.py`, `src/accounts/files.py`, `src/accounts/guards.py`
- Modify: `app/api/users.py` (new route; extract the body of `_stop_before_purge` into `stop_user_sessions(request, conn, user_id, user_email, *, actor_id)` reused by delete, rename and merge)
- Modify: `src/audit_events.py` (`user.email_change`), `src/audit_posture.py` (`"POST /api/users/{user_id}/email": "user.email_change"`)
- Modify: `cli/commands/admin.py` (`change-email` in `_SECTION_USERS`)
- Modify: `tests/test_documentation_api_triple_surface.py`, `tests/test_super_admin_accounts.py` (`SUPER_ADMIN_ACCOUNT_ROUTES`), `tests/db_pg/test_endpoints_smoke.py`, `docs/api-reference.md`
- Test: `tests/db_pg/test_account_email_change_pg.py`

**Interfaces:**
- Consumes: `move_all`, `email_live_refs`, `account_merges_repo`, `AccountChangeRefused`, `feature_on`.
- Produces in `guards.py`: `def privileged_addresses() -> frozenset[str]` (listed super admins ∪ normalized `SEED_ADMIN_EMAIL` / local-dev email as `app/main.py` computes it); `def require_person(user: dict | None) -> dict` (refuses missing → 404 `user_not_found`, `kind` not human → `not_a_person`, merged → `account_merged`).
- Produces in `email_change.py`:
  - `@dataclass class EmailChangeReport: user_id: str; old_email: str; new_email: str; rewritten: dict[str, ColumnResult]; orphans_replaced: int; files: dict[str, str]; relinked: bool; linked_identity_warning: bool; dry_run: bool`.
  - `def change_account_email(user_id: str, new_email: str, *, actor_id: str, source: Literal["admin", "sso"], relink: bool = False, dry_run: bool = False) -> EmailChangeReport` — refusals: `invalid_email`, `same_email`, `email_taken`, `privileged_address` (old or new), plus `require_person`. One `engine.begin()` with `SELECT pg_advisory_xact_lock(hashtext(:id))`; replaces orphan `user_workdirs` rows under the new address, `move_all(email_live_refs())`, `UPDATE users SET email`, and with `relink` deletes the account's `user_external_identities` and `group_sync_state` rows and calls `sharepoint_memberships_repo().drop_user_snapshot` after commit. `dry_run` runs the same transaction and rolls it back.
  - `def rewrite_email_keys(conn, old: str, new: str) -> dict[str, ColumnResult]` — the shared step merge reuses.
- Produces in `files.py`: `def move_email_paths(old_email: str, new_email: str) -> dict[str, str]` (moves `DATA_DIR/users/<_safe_email_dir>` and the `local_md_filename` file; an existing target is moved aside to `orphaned-<UTC timestamp>` first; returns `{path: "moved" | "absent" | "error:<type>"}`), `def merge_user_paths(merged_id: str, survivor_id: str, merged_email: str, final_email: str) -> dict[str, str]` (Task 6 uses it; `merged_email` is the merged account's former address, for the email-named paths; id-named dirs `user_sessions/<id>`, `user_artifacts/<id>`, `_session_data_dir()/<id>`; collisions go under `merged-<merged_id>/`).
- Route: `POST /api/users/{user_id}/email`, body `ChangeEmailRequest{email: str, relink: bool = False, dry_run: bool = False}`, `Depends(require_super_admin)`, `404 feature_disabled` when off, `AccountChangeRefused` → `HTTPException(status, {"code", "message"})`; non-dry-run calls `stop_user_sessions` first. Response model mirrors `EmailChangeReport` (`rewritten` as `{column: {before, moved, kept_conflict}}`).
- CLI: `agnes admin change-email USER_REF NEW_EMAIL [--relink] [--dry-run]`; prints rewritten counts per column, file outcomes and the linked-identity warning.

- [ ] **Step 1: Write failing API tests** (basic coverage, through `seeded_app_both`-style PG client with the switch on via `POST /api/admin/server-config {"features": {"account_email_change_and_merge": true}}`): `test_change_email_moves_chats_uploads_and_workdir` — seed a `chat_sessions` row, a `chat_uploads` row and a `DATA_DIR/users/<slug>/workspace/x.txt` for the analyst, change to `new@example.com`; `GET /api/chat/sessions` as the analyst lists the chat, the file is under the new slug, `users.email` is new. `test_change_email_refuses_taken_address` (409 `email_taken`). `test_change_email_refuses_listed_address` (instance config `access.super_admins: [new@example.com]` → 409 `privileged_address`). `test_change_email_dry_run_writes_nothing`. `test_change_email_404_when_switch_off`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** guards, service, files, route, audit, posture, CLI, exemption, super-admin route list, smoke (`TestAccountEmailChangeSmoke.test_round_trip_behind_the_switch`: 404 off; on: PG 200, DuckDB 501), api-reference entry.
- [ ] **Step 4: Run** the new tests, `tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py tests/test_super_admin_accounts.py tests/test_api_docs_coverage.py`, the smoke class, then `make update-openapi-snapshot` — all PASS.
- [ ] **Step 5: Commit** `feat(accounts): admin can change an account's email`.

### Task 5: The account follows the IdP at sign-in

**Files:**
- Modify: `app/auth/providers/sso.py` (`bind_external_identity` returns a third value; `sso_callback` schedules the rename; `preview_binding` gains the `rename` outcome; `_render_test_result` carries `binding_rename_refusal`)
- Modify: `src/audit_events.py` (`sso.identity.email_drift`)
- Modify: `docs/auth-sso-okta.md`, `docs/auth-sso-entra.md` (replace "drift is logged, never rewritten")
- Modify: the SSO test-result page if it renders `binding_outcome` values (`web/src` — add the `rename` label in the existing outcome map only)
- Test: extend `tests/db_pg/test_sso_binding_pg.py` (or the existing file covering `bind_external_identity`; find with `grep -l bind_external_identity tests/db_pg`)

**Interfaces:**
- Consumes: `change_account_email`, `privileged_addresses`, `feature_on`.
- Produces: `def email_follow_decision(user: dict, asserted_email: str) -> tuple[bool, str | None]` in `src/accounts/email_change.py` — `(True, None)` to rename, `(False, reason)` with reason in `{"email_taken", "privileged_address", "not_a_person"}`, `(False, None)` when there is no drift or the switch is off.
- `bind_external_identity(...) -> tuple[dict | None, str | None, str | None]` — third value is the email to follow to (or `None`). Callers updated (`sso_callback` only).
- In `sso_callback`, when the third value is set, the response's `BackgroundTask` becomes a `BackgroundTasks` running `on_identity_bound` and then `follow_idp_email(user_id, email, request)` (defined in `sso.py`), which stops the person's sessions (`stop_user_sessions`) and calls `change_account_email(..., actor_id=user_id, source="sso")`, catching and logging every exception. On `(False, reason)` the subject-hit path logs WARNING and writes `sso.identity.email_drift` with `{"reason": reason, "other_user_id": <id when email_taken>}`.

- [ ] **Step 1: Write failing tests**: `test_sso_follow_renames_on_subject_hit` — link a subject to the analyst, call `bind_external_identity` with the same subject and `renamed@example.com`, switch on → third value is `renamed@example.com`; run `follow_idp_email` synchronously → `users.email` updated. `test_sso_follow_refuses_listed_address` (Review Focus 4: listed `renamed@example.com` → third value `None`, user returned is the analyst, audit row `sso.identity.email_drift` with `reason == "privileged_address"`). `test_sso_follow_off_when_switch_off` (third value `None`, no audit row). `test_preview_binding_reports_rename`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the SSO tests already in `tests/db_pg` that touch `bind_external_identity`/`preview_binding` plus the new ones — PASS.
- [ ] **Step 5: Commit** `feat(sso): an account follows the email its identity provider asserts`.

### Task 6: Merge a duplicate account

**Files:**
- Create: `src/accounts/merge.py`
- Modify: `src/artifacts/service.py` (`ArtifactsService.reattribute_merged_author`), `src/accounts/references.py` (register the `artifact_authorship` handler and its refs: `artifact_versions.author_user_id` and the approval/review author columns the builder found in Task 2)
- Modify: `tests/test_artifacts_invariants.py` (allow the method by name), `docs/artifacts.md` (ART-2 exception for a merge)
- Modify: `app/api/users.py` (merge route; `activate_user` refuses a merged account with `409 account_merged`; `UserResponse` gains `merged_into: str | None`)
- Modify: `src/audit_events.py` (`user.merge`), `src/audit_posture.py`, `cli/commands/admin.py` (`merge-accounts`), `tests/test_documentation_api_triple_surface.py`, `tests/test_super_admin_accounts.py`, `tests/db_pg/test_endpoints_smoke.py`, `docs/api-reference.md`
- Test: `tests/db_pg/test_account_merge_pg.py`

**Interfaces:**
- Consumes: Tasks 1–4 (`move_all`, `remaining`, `scan_unhandled_json`, `rewrite_email_keys`, `id_refs`, `email_live_refs`, `IDENTITY_TABLES`, `merge_user_paths`, `account_merges_repo`, guards).
- Produces:
  - `@dataclass class MergeReport: survivor_id: str; merged_id: str; final_email: str; kept_email: str; moved: dict[str, ColumnResult]; identity_swaps: dict[str, str]; user_fields: dict[str, str]; unhandled_json: dict[str, int]; files_status: str; files: dict[str, str]; dry_run: bool`.
  - `def merge_accounts(survivor_id: str, merged_id: str, *, keep_email: Literal["survivor", "merged"], actor_id: str, dry_run: bool = False) -> MergeReport`.
  - `ArtifactsService.reattribute_merged_author(conn, merged_id: str, survivor_id: str) -> int`.
- Algorithm (spec Part 3, in this order inside one transaction, advisory-locked on both ids in sorted order): count `before` for every id and email ref; tombstone (`email = tombstone`, `active=false`, `deactivated_at`, `deactivated_by=actor_id`) and `rewrite_email_keys(M → T)`; when `F != S` `rewrite_email_keys(S → F)`; `move_all(id_refs, merged_id, survivor_id)`; `move_all(email_live_refs, T, F)`; identity swap per `IDENTITY_TABLES` (when both hold a row, swap `user_id` of the two rows via a temporary value in one statement sequence if the merged row's recency column is newer; when only the merged account holds one, move it); `users` link fields (`slack_user_id`) move only into an empty survivor field; `UPDATE users SET email = F WHERE id = survivor`; own group: re-point the merged account's own-group `resource_grants` to the survivor's own group where that grant does not already exist; insert `account_merges`. **Self-check:** for every ref, `remaining(merged_id)` and `remaining(T)` must equal that ref's `kept_conflict`; otherwise raise `AccountChangeRefused("self_check_failed", "<table.column>")` (500) so the transaction rolls back. `dry_run` rolls back after the self-check. After commit: `revoke_sessions(merged_id)`, `merge_user_paths`, `account_merges_repo().set_files`, `publish_invalidation()`.
- Refusals: `same_account`, `user_not_found`, `not_a_person`, `account_merged` (either side), `survivor_inactive`, `actor_is_merged`, `privileged_address` (either account's address or `F`).
- Re-run on an already merged pair (same survivor) with `files_status != "done"` redoes only the files and returns the stored report.
- Route `POST /api/users/{user_id}/merge` body `MergeRequest{merged_user_id: str, keep_email: Literal["survivor", "merged"] = "merged", dry_run: bool = False}`; non-dry-run stops the merged account's sessions first.
- CLI: `agnes admin merge-accounts DUPLICATE_REF --into ORIGINAL_REF [--keep-email merged|survivor] [--dry-run] [--yes]` — without `--yes` and `--dry-run`, runs a dry run, prints it, asks `typer.confirm`, then merges.

- [ ] **Step 1: Write failing tests**: `test_merge_moves_everything_and_deactivates_duplicate` (chat, upload, group membership, artifact owned + authored, PAT; after merge the survivor owns/sees each, the duplicate is inactive with the tombstone email, `GET /api/users/{dup}` has `merged_into`). `test_merge_keep_merged_email_survivor_rows_win` (Review Focus 1: both have a `user_workdirs` row; after merge the survivor's row sits under the final address and the duplicate's under the tombstone). `test_merge_swaps_to_most_recent_linked_identity` (Review Focus 2: survivor linked to subject `old-sub` last used yesterday, duplicate to `new-sub` used today; after merge `bind_external_identity(subject="new-sub")` returns the survivor). `test_merge_moves_pat_and_it_authenticates_as_survivor` (Review Focus 3: `GET /api/me` with the duplicate's PAT returns the survivor id). `test_merge_rolls_back_on_self_check_mismatch` (Review Focus 5, exception 3: monkeypatch `remaining` to report one stray row → 500 `self_check_failed`, both accounts unchanged). `test_merge_refuses_privileged_address`. `test_activate_refuses_merged_account`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests, the registry guard, `tests/test_artifacts_invariants.py`, and the route/audit/surface guards from Task 4 — PASS; `make update-openapi-snapshot`.
- [ ] **Step 5: Commit** `feat(accounts): merge a duplicate account into the original`.

### Task 7: Documentation and rollout text

**Files:**
- Modify: `app/user_docs/admin-guide.md` (section "When a person's email changes": the runbook from the spec, vendor-neutral)
- Modify: `GLOSSARY.md` (**Account merge**, **Merged account**; avoid "account linking", "deduplication")
- Create: `changelog.d/account-email-change-and-merge.md`
- Modify: `docs/feature-flags.md` if its switch table is hand-maintained (check `scripts/verify_syncmap.py` output)
- Modify: `docs/superpowers/specs/2026-11-11-account-email-change-and-merge-design.md` only if the build changed a decision

- [ ] **Step 1: Write** the docs and fragment.
- [ ] **Step 2: Run** `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_switches.py -q` — clean.
- [ ] **Step 3: Commit** `docs(accounts): admin guide, glossary and changelog`.

### Task 8: Live verification and PR

- [ ] **Step 1:** Local Postgres server (pgserver, `alembic upgrade head`), app on port 9000 with the switch on in `<DATA_DIR>/state/instance.yaml`; seed two accounts and fill the duplicate with a chat, an upload, a PAT, an artifact, a group membership.
- [ ] **Step 2:** CLI with an isolated `AGNES_CONFIG_DIR`: `change-email --dry-run`, `change-email`; `merge-accounts --dry-run`, then `--yes`. Check as the survivor through the API: chats, upload file, artifact, group access, the duplicate's PAT on `GET /api/me`.
- [ ] **Step 3:** `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`, `pnpm --dir web check` if `web/` changed.
- [ ] **Step 4:** Resolve the Linear ticket with the user, open the PR (ticket in `## Ticket`, the tests' rule-13 exceptions named, `issue=` on the switch set to the PR number if there is no GitHub issue), run `python3 scripts/dev/pr_next_step.py <N>`.
