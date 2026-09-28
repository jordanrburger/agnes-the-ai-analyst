# Artifacts: people sharing, status bars, presentation mode — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an owner share an artifact with individual Agnes users. Show Agnes-owned draft, validity and data-held bars on the reader host. Let any reader present an artifact as slides.

**Architecture:**
- **Direct grants.** Stored in a new PG-only `artifact_user_grants` table and folded into the single access resolver (`effective_level`) plus the handful of places that derive sharing state on their own.
- **Sharing PUT.** One transaction behind the existing reach lock.
- **Reader host.** Bars and presenter are two appended `<script src>` helpers following the reader-menu pattern: data attributes in, inline `<style>`, no author bytes modified.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Alembic, Jinja + vanilla JS (main origin), vanilla JS (reader host), pytest (+ node for the DOM-free slide model), Click CLI, MCP foundation tools.

**Spec:** `docs/superpowers/specs/2026-09-25-artifact-people-sharing-presentation-bars-design.md`. Read it before any task. Section references below (§1, §2, §3) point there.

## Global Constraints

- Postgres-only (A3): new table and column via Alembic `0167_artifact_user_grants` (down_revision `0166_merge_upload_graphrename`), no `src/db.py` step, no DuckDB repo.
- Everything stays behind the existing artifacts feature gate; no new flag, no new env var.
- Levels are the stored values `read` / `contribute` / `manage`; role aliases go through `app/artifacts/access.py::normalize_level`.
- Reader-host scripts: `<script src>` from `/_static/…`, registered in `app/api/artifacts_reader.py::_STATIC_FILES`. CSS is injected as an inline `<style>` byte-identical to its `.css` file, pinned by a test. No CSP/sandbox/Permissions-Policy header changes.
- Untrusted strings (titles, display names, emails) are escaped in every `data-*` attribute server-side (as `pages.py` does today), rendered with `textContent` client-side, and HTML-escaped in email bodies.
- Notifications never carry passwords, data tokens, query data, review findings or document content.
- UI copy on the reader host is English; exact strings are in spec §2 table.
- New audit actions registered in `src/audit_events.py`; every new route declares its posture in `src/audit_posture.py`.
- One `changelog.d/artifact-people-sharing-presentation.md` fragment (`### Added`).
- Run tests with the venv activated: `source .venv/bin/activate && .venv/bin/pytest <paths> -q`.

## Review Focus

1. **People-only PUT from an old client or the web panel.** A PUT that omits `group_ids` must leave groups exactly as they were. Also test an explicit `group_ids: []` sent together with `users`, which clears groups on purpose (Task 4).
2. **The same person reachable directly and through a group.** They appear once in *Shared with me*, at the stronger level, and the "New" badge follows only the direct grant (Task 7).
3. **An author document that already uses `.slide` for something unrelated** (e.g. a carousel inside one section): nested `.slide` elements fall back to rule 2/3, never to hiding the whole page (Task 12).
4. **Expiry set to today.** It shows "Valid until" today and turns "Expired" exactly at next-day 00:00Z, not at local midnight (Tasks 10 and 11).
5. **A page opened by an anonymous public-link reader.** No draft "Mark as final" action, no author email beyond what the owner already exposes. The held bar never appears (no viewer data for anonymous readers) (Task 11).

---

### Task 1: Schema and repository — direct grants and `expires_at`

**Files:**
- Create: `migrations/versions/0167_artifact_user_grants.py`
- Modify: `src/models/artifacts.py` (new `ArtifactUserGrant` model; `expires_at` on `Artifact`), `src/models/__init__.py` (export)
- Modify: `src/repositories/artifacts_pg.py` (selected columns incl. `expires_at`; new methods)
- Test: `tests/db_pg/test_artifact_user_grants_pg.py`, `tests/db_pg/test_alembic_0167_artifact_user_grants.py`

**Interfaces:**
- Produces, on `ArtifactsPgRepository`:
  - `user_grants_for(artifact_id: str) -> list[dict]` — rows `{user_id, email, name, level, assigned_by, assigned_at}`, joined to `users`.
  - `user_level(artifact_id: str, user_id: str) -> str | None`
  - `replace_user_grants(conn: Connection, artifact_id: str, grants: dict[str, str], *, actor_id: str) -> GrantDiff`. `grants` maps user_id to level and is the full desired end state.
  - `GrantDiff` is a dataclass in `src/artifacts/grants.py` (new, tiny) with fields `added`, `raised`, `lowered` and `removed`, each a `list[tuple[str, str]]` of `(user_id, level)`.
  - `share_user_ids(artifact_id: str) -> list[str]`
  - `expires_at` included in `get`, `list_view` rows and every column whitelist that feeds `ArtifactOut`.

- [ ] **Step 1: Write failing tests.**
  - `test_replace_user_grants_end_state`: set {u1: read, u2: manage}, then {u2: contribute, u3: read} → diff `added=[(u3,read)]`, `lowered=[(u2,contribute)]`, `removed=[(u1,read)]`; `user_grants_for` returns u2, u3.
  - `test_raise_is_reported`: read → manage → `raised=[(u,manage)]`.
  - `test_cascade_on_artifact_and_user_delete`.
  - `test_level_check_constraint` rejects `'owner'`.
  - `test_expires_at_roundtrip`.
  - `test_upgrade_downgrade_0167`, following `tests/db_pg/test_alembic_0162_artifact_code_review.py`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/db_pg/test_artifact_user_grants_pg.py tests/db_pg/test_alembic_0167_artifact_user_grants.py -q` — expect FAIL.
- [ ] **Step 3: Implement the migration.** Table per spec §1 Data: PK `(artifact_id, user_id)`, both FKs `ON DELETE CASCADE`, CHECK `level IN ('read','contribute','manage')`, index on `user_id`. Add `artifacts.expires_at timestamptz NULL`. The downgrade drops both.
- [ ] **Step 4: Implement the model, export and repository methods.** `replace_user_grants` computes the diff against the current rows inside `conn` and writes only the differences.
- [ ] **Step 5: Run the tests** — expect PASS. Also run `.venv/bin/pytest tests/db_pg/test_artifacts_pg.py tests/test_repository_registry.py -q`.
- [ ] **Step 6: Commit** `feat(artifacts): direct user grants table and expires_at column`.

### Task 2: Access resolver honours direct grants

**Files:**
- Modify: `app/artifacts/access.py` (`effective_level`, new `_level_for_user`)
- Test: `tests/test_artifacts_access.py`

**Interfaces:**
- Consumes: `user_level` (Task 1).
- Produces: `effective_level(user, artifact)` returns the strongest of: user grant, group level, read grant, instance/everyone. The order before it is unchanged: principal → admin → owner.

- [ ] **Step 1: Write failing tests.**
  - `test_direct_read_grant_opens`.
  - `test_direct_manage_beats_group_read`.
  - `test_group_manage_beats_direct_read`.
  - `test_removed_direct_grant_revokes`.
  - `test_restricted_principal_ignores_direct_grant`: an `AgentPrincipal` whose owner has a direct manage grant gets only what `_principal_level` gives today.
  - `test_reader_level_uses_direct_grant`: through `app/artifacts/reader_auth.py::reader_level`.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.** Take the max via `_rank` over the user level and the existing group/read result. Do not touch `_principal_level`.
- [ ] **Step 4: Run** `tests/test_artifacts_access.py tests/test_artifacts_principal_gate.py tests/test_artifacts_sharing_levels.py` — expect PASS.
- [ ] **Step 5: Commit.**

### Task 3: Live-data audience and reach summary include people

**Files:**
- Modify: `src/artifacts/audience.py`, `app/artifacts/access.py::audience_ok`, `src/artifacts/service.py` (`share_user_ids` next to `share_group_ids` :914), `app/artifacts/reach_summary.py`
- Test: `tests/db_pg/test_artifacts_audience_rule.py`, `tests/artifacts/test_reach_summary.py`

**Interfaces:**
- Produces:
  - `audience_covers(artifact, grant_group_ids=None, *, grant_user_ids: Iterable[str] | None = None, …existing kwargs)`. `None` means the stored direct grants; `[]` means none.
  - `uncovered_users(artifact, allowed_group_ids, grant_user_ids=None) -> list[str]` (user ids). A user is covered by Everyone in allowed, by an intersection with `_member_group_ids(user)`, or by being an admin.
  - `audience_ok(artifact, group_ids=None, user_ids=None) -> bool`.
  - `compose_reach_summary(...)` / `reach_summary_for(...)` take `people: list[dict]` (`{user_id, name}`) next to groups and report `uncovered_people`.

- [ ] **Step 1: Write failing tests.**
  - `test_shared_mode_refuses_uncovered_person`.
  - `test_person_covered_via_group_intersection`.
  - `test_prospective_empty_user_list_ignores_stored_uncovered_user`.
  - `test_viewer_mode_always_covered`.
  - `test_reach_summary_names_people_separately`: the summary lists "Alice" under people, never as "Only people in: Alice".
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.** Keep every existing caller's behaviour when `grant_user_ids` is omitted, apart from the stored direct grants now being checked.
- [ ] **Step 4: Run** the two test files plus `tests/db_pg/test_artifacts_data_settings_api.py` — expect PASS.
- [ ] **Step 5: Commit.**

### Task 4: Sharing API — people, omitted-groups semantics, one transaction, ownership transfer

**Files:**
- Modify: `app/api/sharing.py` (`SetSharesRequest`, `ShareStateResponse`, `_validate_and_write_shares`, `set_shares_endpoint` :502, `_guard_artifact_audience` :387)
- Modify: `app/services/library_sharing.py` (`set_shares(..., conn: Connection | None = None)` connection-taking variant)
- Modify: `app/api/artifacts_admin.py::transfer_ownership` (:62)
- Modify: `src/audit_events.py` (params doc only if the catalog records params)
- Test: `tests/db_pg/test_artifacts_sharing_people_api_pg.py` (new), `tests/test_artifacts_sharing_levels.py`

**Interfaces:**
- Consumes: Task 1 `replace_user_grants` / `GrantDiff`; Task 3 `audience_covers(..., grant_user_ids=...)`.
- Produces:
  - Request (artifact only): `users: list[ShareUser] | None`, where `ShareUser = {email: str, level: str}`. `group_ids: list[str] | None`, where `None` means leave groups untouched. Non-artifact types still treat `None` as `[]`, so their behaviour is unchanged.
  - Response gains `users: list[{user_id, email, name, level}]`.
  - `_validate_and_write_shares` returns `(ShareStateResponse, GrantDiff | None)`. The diff is consumed by Task 6 after commit.
  - Errors:
    - `422 {"error":"unknown_user","email":…}` for an email that is unknown, inactive or a service account;
    - `409 audience_exceeded` gains `uncovered_people: [{user_id, name}]`.

- [ ] **Step 1: Write failing tests** (PG app fixture, as in `tests/db_pg/test_artifacts_api_pg.py`).
  - `test_put_users_end_state`.
  - `test_put_without_group_ids_keeps_groups`.
  - `test_put_explicit_empty_group_ids_clears_groups`.
  - `test_unknown_email_422`.
  - `test_service_account_422`.
  - `test_owner_in_users_is_noop`.
  - `test_uncovered_person_409_names_them`.
  - `test_removing_uncovered_person_allowed`.
  - `test_failure_mid_write_rolls_back_everything`: monkeypatch `replace_user_grants` to raise after the group writes, then assert groups, levels, users and `share_generation` are all unchanged.
  - `test_data_token_refused_after_user_grant_change`: `share_generation` bump.
  - `test_audit_params_include_user_ids`.
  - `test_transfer_ownership_bumps_generation_and_drops_new_owner_grant`.
  - `test_transfer_and_share_serialise`: hold `_artifact_reach_lock` in a thread, start the transfer, and assert it waits.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
  - Move the ownership check inside `_artifact_reach_lock`.
  - Open one `repo.engine.begin()` and pass `conn` through the group read grants, the level writes (make `_apply_artifact_levels` accept `conn`), `replace_user_grants` and `bump_share_generation`.
  - Audit via `log_safe` with `user_ids` and `removed_user_ids`.
  - Transfer: take the same lock and re-read the owner inside it, re-validate `audience_covers` for the new owner, delete the new owner's direct grant, and bump the generation, all in one transaction.
- [ ] **Step 4: Run** the new file plus `tests/test_artifacts_sharing_levels.py tests/test_web_library_sharing.py tests/test_audit_catalog.py tests/test_audit_route_posture.py` — expect PASS.
- [ ] **Step 5: Commit.**

### Task 5: People search endpoint

**Files:**
- Modify: `src/repositories/users_pg.py` (+ the matching method on `src/repositories/users.py` raising `RequiresPostgresBackend`, only if the registry's parity guard requires the symbol; otherwise PG only)
- Modify: `app/api/artifacts.py` (route + rate check), `src/audit_posture.py`, the MCP/CLI `_EXEMPT` map named in `CONTRIBUTING.md` "API coverage"
- Test: `tests/db_pg/test_artifacts_people_search_pg.py`

**Interfaces:**
- Produces:
  - `UsersPgRepository.search_people(q: str, *, exclude_user_id: str, limit: int) -> list[dict]`, returning `{user_id, email, name}` only. It is a literal substring `ILIKE … ESCAPE '\'` on name or email, restricted to active non-service users, with the caller excluded before `LIMIT`.
  - `GET /api/artifacts/people?q=&limit=`:
    - any signed-in human (`require_person`);
    - `q` trimmed and 2–64 characters, else `422 invalid_query`;
    - `limit` defaults to 10 and is capped at 10;
    - 30 requests per minute per user through a `_check_people_rate` sibling of `_check_suggest_rate` (:590), else `429 rate_limited`.

- [ ] **Step 1: Write failing tests.**
  - `test_min_length`.
  - `test_percent_and_underscore_are_literal`: a user named `a_b` matches `_b`, `%%` matches nobody.
  - `test_excludes_service_inactive_and_caller`.
  - `test_cap_10`.
  - `test_only_three_fields`.
  - `test_anonymous_401`.
  - `test_non_admin_allowed`.
  - `test_rate_limited_after_30`.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new test file plus `tests/test_audit_read_posture.py tests/test_mcp_tool_parity.py` — expect PASS.
- [ ] **Step 5: Commit.**

### Task 6: Telling the new grantee

**Files:**
- Create: `src/artifacts/share_notify.py`
- Modify: `app/api/sharing.py` (call after commit)
- Test: `tests/artifacts/test_share_notify.py`

**Interfaces:**
- Consumes: `GrantDiff` (Task 1), the post-commit hook point (Task 4); `app/auth/_common.py::send_smtp_email`; `app/artifacts/watch_delivery.py::send_telegram` / `send_slack`; `reader_urls` for the link.
- Produces: `notify_new_grantees(artifact: dict, diff: GrantDiff, *, sharer: dict) -> None`.
  - It notifies `added ∪ raised` only.
  - Before each send it re-reads `user_level` and the user's active flag and skips if either changed.
  - It never raises; failures are logged.
  - Email: subject `"{sharer name} shared “{title}” with you"`. The body carries the role name (Reader/Commenter/Editor) and the link, with every value `html.escape`d in the HTML part.
  - Telegram/Slack: the same text, plain.

- [ ] **Step 1: Write failing tests** with fakes for the three senders.
  - `test_added_and_raised_notified_removed_and_lowered_not`.
  - `test_revoked_before_send_skips`.
  - `test_malicious_title_escaped_in_html`.
  - `test_no_smtp_still_sends_telegram`.
  - `test_sender_exception_swallowed`.
  - `test_put_succeeds_when_notify_raises`: API level, reusing the Task 4 fixture.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.** Run sends off the request path the way watch delivery does (reuse its thread/job pattern; do not block the PUT on SMTP).
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit.**

### Task 7: Sharing-state projections — list, badges, "New", shared-with rows

**Files:**
- Modify: `src/repositories/artifacts_pg.py::list_view` (`reachable` :398–404, `_EDITS` :109–113, `via_group_ids` :464–476)
- Modify: `app/services/library_sharing.py` (`visibility_for` artifact branch)
- Modify: `app/web/router.py` (list grouping ~:15078–15107; `_artifact_shared_with` :14863)
- Modify: `app/web/templates/` list template (a "Shared with you directly" group and a "New" badge)
- Test: `tests/db_pg/test_artifacts_list_api_pg.py`, `tests/test_artifacts_web.py`

**Interfaces:**
- Consumes: Task 1 table.
- Produces:
  - `list_view` rows gain `shared_directly: bool` and `new_for_me: bool`. `new_for_me` is true when a direct grant exists with no `artifact_reads` row for this user where `last_read_at >= assigned_at`.
  - `visibility_for("artifact", id)` returns `"shared"` when any direct grant exists.

- [ ] **Step 1: Write failing tests.**
  - `test_direct_only_artifact_listed_under_shared_with_me`.
  - `test_direct_and_group_listed_once`.
  - `test_new_badge_clears_after_read`.
  - `test_direct_manage_counts_open_comments_like_editor`.
  - `test_direct_only_visibility_is_shared`.
  - `test_detail_shared_with_lists_people`.
  - `test_grouping_bucket_not_everyone`.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit.**

### Task 8: Web — People & access panel

**Files:**
- Modify: `app/web/templates/artifact_detail.html` (:438–510), `app/web/static/js/artifacts.js` (:819–1039)
- Test: `tests/test_artifacts_web.py` (server-rendered structure); manual browser check

**Interfaces:**
- Consumes: `GET /api/artifacts/people` (Task 5), the PUT/GET shape (Task 4).
- Produces:
  - An "Add person" input: debounce 250 ms, a query only at ≥2 characters, a listbox of `name <email>`.
  - Picking a person adds a row with a role select (Reader default) and Remove.
  - A people change PUTs `{users: [...]}` without `group_ids`; a group change PUTs without `users`.
  - `409 audience_exceeded` shows the named people inline.

- [ ] **Step 1: Write failing test** `test_detail_page_has_people_section` (ids `pd-people-add-input`, `pd-people-list`) for the owner, absent for a Reader.
- [ ] **Step 2: Run** — expect FAIL. **Step 3: Implement.** Use `textContent` for names and emails, and reuse the existing group row styles and `--ds-*` tokens.
- [ ] **Step 4: Run** the test — PASS. Then `preview_start` `agnes-dev`, share with a second seeded user, and screenshot the panel.
- [ ] **Step 5: Commit.**

### Task 9: CLI and MCP — sharing with people

**Files:**
- Modify: `cli/commands/artifact.py` (`share` :783; options :790)
- Modify: `app/api/mcp/foundation_tools.py` (`artifact_share` :7311, `artifact_share_get` ~:8006, `artifact_unshare` ~:8025)
- Test: `tests/test_cli_artifacts.py`, `tests/test_artifacts_mcp.py`

**Interfaces:**
- Consumes: the Task 4 API.
- Produces:
  - CLI: `--user EMAIL` (repeatable, level from `--level`) and `--remove-user EMAIL` (repeatable). The CLI does GET → modify `users` → PUT with `users` only, and prints people in the share listing.
  - MCP:
    - `artifact_share(..., users: list[str] | None, level)`;
    - `artifact_unshare(..., users: list[str] | None)`;
    - `artifact_share_get` returns `users`.

- [ ] **Step 1: Write failing tests.**
  - `test_cli_share_user_adds_without_touching_groups`.
  - `test_cli_remove_user`.
  - `test_mcp_share_users`.
  - `test_mcp_share_get_lists_users`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the tests plus `tests/test_mcp_tool_parity.py` — PASS.
- [ ] **Step 5: Commit.**

### Task 10: Expiry lifecycle

**Files:**
- Modify: `src/artifacts/service.py` (`update_settings` :712, `_write_settings` :772, `trash` :1000, `restore` :1011, reopen paths :716 and :1022)
- Modify: `app/api/artifacts.py` (settings body; the null-stripping at :206 special-cases `expires_at`), `app/api/artifacts_models.py` (`ArtifactOut.expires_at`), `app/api/artifacts_reader.py` meta payload (:674)
- Modify: `cli/commands/artifact.py` (`settings` :862 `--expires YYYY-MM-DD|none`), `app/api/mcp/foundation_tools.py` settings tool (:7999)
- Modify: `app/web/templates/artifact_detail.html` + `artifacts.js` (a date input next to the status control, enabled only when final)
- Test: `tests/artifacts/test_service.py`, `tests/db_pg/test_artifacts_api_pg.py`, `tests/test_cli_artifacts.py`, `tests/test_artifacts_mcp.py`

**Interfaces:**
- Produces:
  - `expires_at: datetime | None` (UTC) on artifact dicts, `ArtifactOut` and `/p/{s}/meta`.
  - Service error `422 expiry_requires_final`.
  - `parse_expiry(value: str) -> datetime` in `src/artifacts/service.py`: `YYYY-MM-DD` becomes the next day 00:00:00Z; a full ISO datetime is taken as given.

- [ ] **Step 1: Write failing tests.**
  - `test_expiry_refused_on_draft`.
  - `test_final_and_expiry_in_one_request`.
  - `test_reopen_clears_expiry`.
  - `test_trash_clears_expiry`.
  - `test_restore_leaves_no_expiry`.
  - `test_parse_expiry_date_only_is_next_day_utc`: `2026-12-31` → `2027-01-01T00:00:00Z`.
  - `test_api_null_clears_omitted_keeps`.
  - `test_cli_expires_none_clears`.
  - `test_mcp_expires_null_clears`.
  - `test_meta_exposes_expires_at`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** The `(status, expires_at)` validation reads the row `FOR UPDATE` inside the settings transaction.
- [ ] **Step 4: Run** — PASS. **Step 5: Commit.**

### Task 11: Reader-host status bars

**Files:**
- Create: `app/web/static/artifacts/status-bar.js`, `app/web/static/artifacts/status-bar.css`
- Modify: `app/artifacts/pages.py` (new `status_bar_script_tag(...)` next to `reader_menu_script_tag` :670)
- Modify: `app/api/artifacts_reader.py` (`_STATIC_FILES` :111; a `_status_tail(ctx, number)` included in `_tail` :1579; the `/review/frame` route ~:1842 appends it next to the review helper; `?raw=1`, `/raw` and embeds unchanged)
- Test: `tests/test_artifacts_reader_pages.py`, `tests/test_artifacts_host.py`

**Interfaces:**
- Consumes: `expires_at` (Task 10); `viewer_hold(artifact, number)` (`src/artifacts/code_review.py:204`); the owner name and email via `users_repo`; `instance.support` via `get_value("instance", "support")` (truthy → show the "Agnes support" link to the main-host home).
- Produces:
  - `status_bar_script_tag(*, status: str, owner_name: str, owner_email: str | None, may_finalize: bool, detail_url: str, expires_at: str | None, hold_state: str | None, hold_message: str | None, support_url: str | None) -> str`. Every attribute is escaped.
    - `owner_email` is set only for signed-in readers.
    - `may_finalize` is true only when the reader level is at least `manage`.
    - `hold_*` is set only when `data_mode='viewer'` and the reader is signed in.
  - JS: `window.AgnesStatusBar` with `collapse(bool)` and `refresh(state)`, for Task 12.
    - It subscribes to `window.AgnesArtifact.onData` when present, including a late load (poll for the global for up to 10 s, then give up).
    - It schedules the valid → expired switch with `setTimeout` (re-armed after 24 h for far dates).
  - Copy: exactly the spec §2 table. The held reason is: "This document shows data under your own identity, so every version is checked first."

- [ ] **Step 1: Write failing tests.**
  - `test_route_matrix`, parametrised over route × state: head and `/v/{n}` carry the tag; `/raw`, `/v/{n}?raw=1` and embeds do not; `/review/frame` carries it and still has no data token.
  - `test_draft_attrs_name_owner`.
  - `test_final_without_expiry_tag_present_but_inert`.
  - `test_held_attrs_only_for_signed_in_viewer_mode`.
  - `test_anonymous_gets_no_owner_email_no_finalize`.
  - `test_attribute_escaping`, with a title/name containing `"><script>`.
  - `test_status_bar_css_byte_identical`, mirroring the menu.css pin.
  - `test_static_file_registered`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement the tag, the tail and the script.** The z-index is 2147483000 (below the menu's 2147483100). Add `body` `padding-top` equal to the stack height, and recompute it on resize.
- [ ] **Step 4: Run** the tests plus `tests/test_artifacts_headers.py tests/test_artifacts_reader_view_as_public.py` — PASS. Then, in the browser on `agnes-dev`: a draft, a final with a past and a future expiry, and a viewer-mode artifact with a pending review. Screenshot each.
- [ ] **Step 5: Commit.**

### Task 12: Presentation mode

**Files:**
- Create: `app/web/static/artifacts/present.js`, `app/web/static/artifacts/present.css`, `app/web/static/artifacts/slide-model.js` (DOM-free; assigns `globalThis.AgnesSlideModel`)
- Modify: `app/artifacts/pages.py` (`present_script_tag(share_id)`), `app/api/artifacts_reader.py` (`_STATIC_FILES`; `_tail` on head and `/v/{n}` only)
- Modify: `app/web/static/artifacts/reader-menu.js` (a "Present" item that dispatches `agnes:present`; Esc handling untouched), and `menu.css` if the item needs style (keep the byte-identity pin green)
- Test: `tests/_slide_model_js.py` (node runner, a copy of the `tests/_transcript_js.py` pattern), `tests/test_artifacts_slide_model.py`, `tests/test_artifacts_reader_pages.py`

**Interfaces:**
- Consumes: `window.AgnesStatusBar.collapse` (Task 11), when present.
- Produces:
  - `AgnesSlideModel.detect(nodes) -> {rule: "explicit"|"hr"|"heading"|"single", slides: Array<{nodeIndexes: number[], title: string|null}>}`. `nodes` is a list of `{kind: "element"|"text", tag, level, isSlide, depth, parentIndex, text}` in document order; `depth` 0 means a direct child of the content root.
  - Rules, first with at least 2 slides wins, per spec §3:
    1. Explicit slides, none nested in another. Nested marks make rule 1 inapplicable, so fall through.
    2. Depth-0 `<hr>` runs.
    3. Depth-0 headings, the highest level occurring more than once.
    4. `single`.
  - Titles: the first heading in the slide, else `null`, rendered as "Slide N".
  - `present.js`:
    - enters on `agnes:present` or `#present[=N]`;
    - builds descriptors from the content root (`main`/`article` if exactly one, else `body`; skip nodes with `data-agnes-chrome`, which Tasks 11 and 12 set on their own roots);
    - wraps depth-0 non-whitespace text in `<span data-agnes-slide-text>` for the hr/heading rules;
    - shows a slide by tagging the path and hiding siblings;
    - dispatches `window` `resize` after each change;
    - exit restores everything.

- [ ] **Step 1: Write failing node tests.**
  - `test_explicit_slides_at_depth`.
  - `test_nested_slide_marks_fall_through`: this is Review Focus 3.
  - `test_hr_runs`.
  - `test_heading_highest_repeated_level`.
  - `test_preamble_before_first_heading_is_slide_1`.
  - `test_single_wrapper_is_single`.
  - `test_bare_text_nodes_counted`.
  - `test_titles`.
- [ ] **Step 2: Write failing reader tests.**
  - `test_present_tag_on_head_and_version_only`.
  - `test_present_css_byte_identical`.
  - `test_menu_has_present_item`.
- [ ] **Step 3: Run** — FAIL.
- [ ] **Step 4: Implement `slide-model.js`.** It is loaded by `present.js` via a second `<script src>` tag emitted by `present_script_tag`, before `present.js`.
- [ ] **Step 5: Implement `present.js`.**
  - Keys: Right/Space/PageDown, Left/PageUp, Home/End.
  - Esc exits full screen first, then the presentation; it is ignored while the reader menu panel is open (check its open state attribute).
  - Chrome: a counter, prev/next and a slide list toggle. Focus is trapped in the chrome.
  - A "Full screen" button calls `requestFullscreen` on a click only, and is hidden if the call rejects or `document.fullscreenEnabled` is false.
  - `history.replaceState` for `#present=N`.
  - Call `AgnesStatusBar.collapse(true/false)` on enter and exit.
- [ ] **Step 6: Run** the tests — PASS.
- [ ] **Step 7: Browser acceptance on `agnes-dev`**, recorded in the PR:
  - the Markdown artifact with `---` pages;
  - a live-data chart on slide 3 renders when shown;
  - resize;
  - exit leaves `document.body.innerHTML` equal to before (compare via `javascript_tool`);
  - Esc with the menu open;
  - fullscreen allowed or refused (note which);
  - `#present=2` entry;
  - response headers unchanged.
- [ ] **Step 8: Commit.**

### Task 13: Docs, authoring guidance, changelog, final gates

**Files:**
- Modify: `docs/artifacts.md` (permission table and sharing section; *Presenting* section; status bars; expiry), `docs/api-reference.md` or the generated OpenAPI artefact per `CONTRIBUTING.md`
- Modify: the artifact-publisher skill/agent instructions shipped in this repo (locate with `grep -rl "artifact_publish" .claude/ app/ --include=*.md`) — one paragraph: for a presentation, wrap each slide in `<section class="slide">` or separate Markdown slides with `---`
- Create: `changelog.d/artifact-people-sharing-presentation.md`
- Test: the doc guards

- [ ] **Step 1: Write the docs, the guidance and the fragment.** The fragment has `### Added` bullets: sharing with people, the draft/validity/data-held bars, expiry for final artifacts, presentation mode.
- [ ] **Step 2: Run** `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_mcp_tool_parity.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q` — PASS.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`, then `--lane fast` — PASS. Record in the PR any unrelated failure reproduced on `origin/main`.
- [ ] **Step 4: Commit**, then `/agnes-review`.
