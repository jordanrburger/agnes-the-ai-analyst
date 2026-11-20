# W11b: One Directory Sync and Plain Missing-Permission Reports — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read each identity provider once: group sync keeps the person's profile and writes it to the directory, the company-wide pass runs on the group-source clients and credentials, and a missing permission is reported in plain words on every surface.

**Architecture:** The per-person profile rides on the group fetch (`Groups.person`) and is handed to a one-worker directory thread that calls the existing one-person write path (`apply_listed` + `finish_sweep(header=False)`), so it never blocks groups and never moves the pass clock. The company-wide listing modules move from `app/auth/directory_sync/` to `app/auth/group_sources/*_people.py` and use the group-source clients (one client and token when there is no custom address). One permission map next to `MISSING_SCOPE` feeds a single report builder (`groups` part + `people` part) that REST, CLI, MCP, the web and the docs all read.

**Tech Stack:** FastAPI, Pydantic, SQLAlchemy/Alembic on Postgres, httpx, google-auth (already approved, #7678), Typer, React + TanStack Query, vitest.

**Spec:** `docs/superpowers/specs/2026-11-18-directory-sync-in-group-sync-design.md` — section "W11b: one sync, and plain reports of missing permissions", plus Intent, Goals 2–4, the anti-goals about group sync and the missing-permission table. Executors read both.

**Base:** W11a (sources of people) lands first. Start this branch from W11a's tip. W11b never changes `resolve()`, pairing or the departure rule; it calls the existing one-person write path, and W11a's `resolve()` keeps provider-only people unlisted while a main source exists.

## Commands

Every Bash call starts with:

```bash
V=/private/tmp/claude-501/-Users-zdeneksrotyr-Sources-VsCode-component-factory-tmp-oss--claude-worktrees-agnes-audio-playback-e17159/ee933106-ab12-4e39-9a94-f3d330a666c4/scratchpad/venv
PYTEST="env AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest -n 4 -q -p no:cacheprovider"
```

- Python tests: `$PYTEST <paths> [-k <name>]`
- Lint: `$V/bin/ruff check <files>` and `$V/bin/ruff format --check <files>`
- Sync-map: `PYTHONPATH=$PWD $V/bin/python scripts/verify_syncmap.py`
- OpenAPI: `PYTHONPATH=$PWD $V/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json`, then in `web/`: `node scripts/generate-api.mjs api`
- Web (in `web/`): `./node_modules/.bin/tsc --noEmit -p .`, `./node_modules/.bin/vitest run <paths>`, `./node_modules/.bin/oxfmt --check <files>` (pnpm refuses here)
- Never the full suite (disk is nearly full). Stage explicit paths, never `git add -A`.

## Global Constraints

- No comments, `TODO`s or commented-out code in added or changed lines; the why goes in the PR description (CLAUDE.md rule 2).
- One changelog fragment `changelog.d/teag-1705-w11b-one-directory-sync.md`; never edit `CHANGELOG.md` (rule 3).
- App state is Postgres-only; the one schema change is an Alembic revision chained after W11a's head, with its `migrations/shipped/` marker and `migrations/HEAD` written by `scripts/dev/renumber_migration.py` (rule 4).
- No new setting, secret, environment variable or rollout switch: everything sits behind `features.people` and `directory.sync.enabled` (spec non-goal, rule 5).
- No new route. Changed routes keep `require_admin` and their audit posture (rule 7).
- REST, CLI, MCP, web and docs change in this PR together (rule 8).
- Tests: basic coverage plus the anti-goal tests the spec lists; API tests go through the seeded client (`tests/db_pg/_parity_sweep_util.build_seeded_client`); no source-grep tests (rule 13).
- Domain words from `GLOSSARY.md` ("Group Source", "Directory sync", "Departure"); the "Directory sync" entry is updated (rule 17).
- No new cloud dependency; the Google SDK use is already approved (#7678) (rule 1).
- Directory sync off: no wider `$select`, no `$expand`, no Google `users.get`, no new token scope.
- A refused or failed profile read never stops groups from syncing, never signs anyone out, is never re-raised into group sync and never moves the company-wide clock (`last_sweep_at`, `last_error_at`).
- A `UserGone` writes nothing to the directory. Okta's suspended status, a login conflict and a failed login search are not departures. Status changes come only from the company-wide pass.
- The per-person read runs only while directory sync is on and the provider has no custom address (`base_url` or `login_url`).
- A missing permission is stored once per provider (`org_sources.missing_scope`), audited once when it appears (`directory.permission_missing`) and once when it clears (`directory.permission_granted`), and cleared on the next good read.
- The worker kind keeps its name `directory-sweep`; the job keeps its `org_sources` clock, cursor, `interval_minutes`, `departure_grace_days` and the empty-listing refusal.
- Custom addresses (`directory.sources.<provider>.base_url`, `login_url`) apply to the company-wide pass and to photos; the clients that decide sign-in access never use them.
- The permission table, verbatim from the spec:

| Provider | Permission | Where to grant it | Without it |
|---|---|---|---|
| Entra | `User.Read.All` (application) | App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent | No titles, managers, units or status changes from Entra; no "Only in Entra" list |
| Okta | `okta.users.read` | Applications → the Agnes app → Okta API Scopes → Grant | The same for Okta; in group mode, only people in the mirrored groups |
| Google | `https://www.googleapis.com/auth/admin.directory.user.readonly` | Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope | The same for Google |

## Review Focus

1. **Directory sync turned off, or a custom address added, after a profile was handed over but before it is written** — the write must re-check `people_wanted()` and write nothing. Test in Task 4.
2. **Okta group mode with a membership cache read before directory sync was on** — the cached groups hold no profiles; the next refresh must read the group again instead of handing over nothing for 15 minutes. Test in Task 4.
3. **Okta's group client and directory client in one module cache** — a lookup miss in one must never discard the other (today `_client()` discards every client and the membership cache on a miss), or a pass between two refreshes rebuilds clients and re-reads every group. Test in Task 2.
4. **A Google user read per person while suspended or archived** — the profile must not depart them (`suspended` is a leaver for `sync:google`); the per-person write drops `status`. Test in Task 5.
5. **Okta group mode while `okta.users.read` is missing** — profiles read from the group listings prove nothing about `okta.users.read`, so a good per-person write must not clear the recorded gap (the people part stays `partial`). Test in Task 4.

---

### Task 1: Permission map, permission record and the per-person error columns

**Files:**
- Modify: `src/directory/sync.py` (next to `MISSING_SCOPE`, lines 11–16)
- Create: `migrations/versions/<next>_directory_person_read_error.py` (revision after W11a's head)
- Modify: `src/models/directory.py` (`OrgSource`, lines 28–53)
- Modify: `src/repositories/directory_pg.py` (`_SYNC_SOURCE_COLUMNS` line 62, `_update_sync_header`/`_write_sync_header` lines 82–109, `record_sync_profile`/`mark_sync_stale` lines 1457–1517, `record_sync_error` lines 1540–1558)
- Create: `app/auth/directory_sync/permission.py`
- Modify: `app/auth/directory_sync/sweep.py` (`_record_error` lines 62–65, success path of `sweep_provider`)
- Modify: `src/audit_events.py` (append two `CATALOG` entries next to `directory.sweep`, line 5300)
- Modify: `docs/migrations.md` ("The People and Directory downgrade stash", one line)
- Modify: `tests/db_pg/test_people_api_pg.py:315-350`
- Create: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `src/directory/sync.py`: `@dataclass(frozen=True) class Permission: name: str; where_to_grant: str; without_it: str`; `PEOPLE_PERMISSIONS: dict[str, Permission]` (keys `entra`, `okta`, `google`); `GROUP_PERMISSIONS: dict[str, Permission]` (keys `entra`, `okta`, `okta_groups`); `GROUP_PERMISSION_CODES: dict[str, frozenset[str]]`; `MISSING_SCOPE` becomes `{p: PEOPLE_PERMISSIONS[p].name for p in PROVIDERS}` (values unchanged); `people_permission(provider: str, *, service_account: str | None = None, client_id: str | None = None) -> Permission`.
  - `DirectoryPgRepository.record_sync_error(self, source: str, *, code: str, detail: str | None = None) -> None` (no `missing_scope` parameter any more).
  - `DirectoryPgRepository.set_missing_permission(self, source: str, permission: str | None) -> tuple[bool, str | None]` — `(changed, previous)`.
  - `DirectoryPgRepository.record_person_error(self, source: str, *, code: str | None, detail: str | None = None) -> bool` — `True` when the stored code changed.
  - `DirectoryPgRepository.sync_header(self, source: str) -> dict[str, Any] | None` — the `org_sources` row only (`_SYNC_SOURCE_COLUMNS`).
  - `sync_state()` headers carry `person_error`, `person_error_detail`, `person_error_at`.
  - `app/auth/directory_sync/permission.py`: `note_missing_permission(provider: str, permission: str | None) -> None`, `note_person_error(provider: str, code: str | None, detail: str | None = None) -> None`. Both never raise.

- [ ] **Step 1: Write the failing tests** in the new `tests/db_pg/test_directory_one_sync_pg.py`. Its fixture `one_sync` builds the seeded client (`build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)`), writes `instance.yaml` through a helper `_settings(tmp_path, *, sync=True, okta_mode="user", sources=None)` with `features.people: true`, `directory.sync.enabled`, and Okta, Entra and Google group sources enabled (the shape of `_write_settings` in `tests/db_pg/test_directory_sweep_pg.py:28-46`), and resets `group_resync` on teardown. Later tasks add fakes to this fixture.

```python
def test_a_missing_permission_is_stored_and_audited_once_per_provider_and_cleared_by_a_good_read(one_sync):
    for _ in range(3):
        permission.note_missing_permission("google", MISSING_SCOPE["google"])
    assert directory_repo().sync_header("sync:google")["missing_scope"] == MISSING_SCOPE["google"]
    permission.note_missing_permission("google", None)
    permission.note_missing_permission("google", None)
    assert directory_repo().sync_header("sync:google")["missing_scope"] is None
    assert _audit_actions(one_sync) == {"directory.permission_missing": 1, "directory.permission_granted": 1}

def test_a_profile_read_error_never_moves_the_company_wide_clock(one_sync):
    permission.note_person_error("okta", "network", "connect timeout")
    header = directory_repo().sync_header("sync:okta")
    assert (header["person_error"], header["person_error_detail"]) == ("network", "connect timeout")
    assert header["last_error_at"] is None and header["last_sweep_at"] is None
    assert sweep.due("okta", header, datetime.now(UTC)) is True
    permission.note_person_error("okta", None)
    assert directory_repo().sync_header("sync:okta")["person_error"] is None
```

`_audit_actions` counts `audit_log` rows by action for `directory.permission_*`.

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py`
Expected: FAIL — `app.auth.directory_sync.permission` does not exist.

- [ ] **Step 3: Add the permission map to `src/directory/sync.py`.** `PEOPLE_PERMISSIONS` carries the spec table verbatim, with "The same" written out:
  - `entra`: `Permission("User.Read.All", "App registrations → API permissions → Microsoft Graph → Application → User.Read.All → Grant admin consent", 'No titles, managers, units or status changes from Entra; no "Only in Entra" list')`
  - `okta`: `Permission("okta.users.read", "Applications → the Agnes app → Okta API Scopes → Grant", 'No titles, managers, units or status changes from Okta; no "Only in Okta" list; in group mode, only people in the mirrored groups')`
  - `google`: `Permission("https://www.googleapis.com/auth/admin.directory.user.readonly", "Admin console → Security → API controls → Domain-wide delegation → the client id → add the scope", 'No titles, managers, units or status changes from Google; no "Only in Google" list')`

  `GROUP_PERMISSIONS` (for the groups part, Task 6):
  - `entra`: `Permission("GroupMember.Read.All and User.Read.All", "App registrations → API permissions → Microsoft Graph → Application → GroupMember.Read.All and User.Read.All → Grant admin consent", "Group memberships from Entra are not refreshed; people keep the groups they had")`
  - `okta`: `Permission("okta.users.read and the Read-only Administrator role", "Applications → the Agnes app → Okta API Scopes → Grant okta.users.read; Admin roles → Read-only Administrator", "Group memberships from Okta are not refreshed; people keep the groups they had")`
  - `okta_groups`: `Permission("okta.groups.read", "Applications → the Agnes app → Okta API Scopes → Grant okta.groups.read", "Group memberships from Okta are not refreshed; people keep the groups they had")`

  `GROUP_PERMISSION_CODES = {"okta": frozenset({"scope_not_granted", "role_missing", "group_listing_forbidden"}), "entra": frozenset({"permission_missing"})}`.

  `people_permission("google", ...)` replaces `where_to_grant`:
  - with `client_id`: `f"Admin console → Security → API controls → Domain-wide delegation → the client id {client_id} (service account {service_account}) → add the scope"`
  - without (keyless): `f"Admin console → Security → API controls → Domain-wide delegation → the client id of the service account {service_account or 'Agnes runs as'} → add the scope. The client id is in Google Cloud console → IAM → Service accounts → the account → \"OAuth 2 Client ID\"."`
  - other providers: the map entry unchanged.

- [ ] **Step 4: Write the migration and model.** `upgrade()`: `ALTER TABLE org_sources ADD COLUMN person_error varchar, ADD COLUMN person_error_detail varchar, ADD COLUMN person_error_at timestamptz`; `downgrade()` drops the three. No stash: the next read records the error again. Add the three nullable columns to `OrgSource`. Run `PYTHONPATH=$PWD $V/bin/python scripts/dev/renumber_migration.py`. Add one line to `docs/migrations.md` after the "A rollback below `0596_directory_identity_sync`…" paragraph: rolling back below this revision drops the last per-person read error, which the next read records again.

- [ ] **Step 5: Change the repository.** In `src/repositories/directory_pg.py`:
  - `_SYNC_SOURCE_COLUMNS` adds `person_error, person_error_detail, person_error_at`.
  - `_write_sync_header(succeeded=True)` no longer sets `missing_scope = NULL`.
  - `record_sync_error` drops `missing_scope` and stops writing it.
  - `set_missing_permission`: `_ensure_sync_source`, read the current value `FOR UPDATE`, then `UPDATE … SET missing_scope = :p WHERE source = :s AND missing_scope IS DISTINCT FROM :p`; return `(changed, previous)`. It never touches `imported_at`, `last_error_at` or `last_sweep_at`.
  - `record_person_error`: same row; sets `person_error`, `person_error_detail` and `person_error_at = now()` (or all three NULL when `code is None`); returns whether `person_error` changed. Never touches the pass columns.
  - `sync_header`: one `SELECT {_SYNC_SOURCE_COLUMNS} FROM org_sources WHERE source = :s`.
  - Delete `record_sync_profile`, `mark_sync_stale`, `_update_sync_header` and the now-unused `OrgProfile` import.

- [ ] **Step 6: Write `app/auth/directory_sync/permission.py`.**
  - `note_missing_permission`: calls `set_missing_permission(source_for(provider), permission)`. On a change it audits through `log_safe(user_id=None, …, result="success", client_kind="system")` with resource `directory:sync:<provider>`: `directory.permission_missing` with `{"provider", "permission"}` when `permission` is set, `directory.permission_granted` with `{"provider", "permission": previous}` when cleared. It logs one `warning` on appear and one `info` on clear, nothing otherwise. Any exception is logged at `debug`.
  - `note_person_error`: calls `record_person_error`; logs one `warning` only when the code changed to a non-null value.
  - Add `CATALOG` entries in `src/audit_events.py`, category `"system"`: `directory.permission_missing` ("An identity provider refused the permission directory sync reads people with; recorded once until a good read.") and `directory.permission_granted` ("A read of people from an identity provider succeeded again after a missing permission.").

- [ ] **Step 7: Route the pass through the record.** In `sweep.py`, `_record_error(provider: str, error: ListingError)` calls `record_sync_error(source_for(provider), code=error.code, detail=error.detail)` and then, when `error.missing_scope` is set, `permission.note_missing_permission(provider, error.missing_scope)`. A finished `sweep_provider` calls `permission.note_missing_permission(provider, None)`. `read_one` uses the same `_record_error`.

- [ ] **Step 8: Rewrite the test that used the deleted methods.** In `tests/db_pg/test_people_api_pg.py::test_a_person_the_provider_stopped_reporting_is_marked_with_the_provider_and_the_date`, replace `record_sync_profile` with `repo.apply_listed("sync:okta", [ListedUser(external_id=..., email=..., unit_path=("Finance", "Treasury"), title="Clerk")])` (distinct external ids `u1`, `u2`), and replace `mark_sync_stale` with `repo.finish_sweep("sync:okta", cursor=None, seen=set())`. Keep the assertions.

- [ ] **Step 9: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_people_api_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_alembic_roundtrip.py tests/test_alembic_revision_ratchet.py tests/test_audit_catalog.py`
Expected: PASS. `test_a_missing_permission_is_named_in_the_providers_words` still asserts `missing_scope == "User.Read.All"` through `GET /sync` and passes until Task 6 changes the shape.

- [ ] **Step 10: Lint and commit**

```bash
$V/bin/ruff check src/directory/sync.py src/repositories/directory_pg.py src/models/directory.py app/auth/directory_sync/ src/audit_events.py tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_people_api_pg.py migrations/versions/
git add src/directory/sync.py src/models/directory.py src/repositories/directory_pg.py app/auth/directory_sync/permission.py app/auth/directory_sync/sweep.py src/audit_events.py docs/migrations.md migrations/versions/<next>_directory_person_read_error.py migrations/shipped/<next>_directory_person_read_error migrations/HEAD tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_people_api_pg.py
git commit -m "Directory sync: one permission map and a once-per-provider permission record"
```

---

### Task 2: The company-wide pass on the group-source clients, and the dead per-person code removed

A move with no change in what is read; the listing modules move next to their group sources and share their clients.

**Files:**
- Create: `app/auth/group_sources/okta_people.py`, `app/auth/group_sources/entra_people.py`, `app/auth/group_sources/google_people.py`
- Delete: `app/auth/directory_sync/okta.py`, `app/auth/directory_sync/entra.py`, `app/auth/directory_sync/google.py`
- Modify: `app/auth/group_sources/okta.py` (client cache, lines 25–117), `app/auth/group_sources/entra.py` (lines 25–74)
- Modify: `app/auth/group_sources/okta_client.py` (delete `OktaProfile` lines 51–61 and `get_profile` lines 320–343)
- Modify: `app/auth/group_sources/entra_client.py` (delete `_ORG_PROFILE_FIELDS`, `_MANAGER_EXPAND`, `EntraOrgProfile`, `get_org_profile`)
- Modify: `src/directory/sync.py` (delete `ProfileUnavailable`, `ReadResult`)
- Modify: `app/auth/directory_sync/sweep.py` (`_module`, lines 29–36)
- Modify: `tests/db_pg/test_directory_sweep_pg.py` (fixture lines 111–147 and the base-URL test lines 634–700: new module paths)
- Test: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: `permission.note_missing_permission` (Task 1).
- Produces:
  - `okta.directory_client(cfg: OktaConfig, signing_key: str) -> OktaClient` — the group client itself in user mode without a custom address; otherwise a separate cached client built by the same factory, scope `okta.users.read`, `set_base_url(base_url)` when set. Kept in `_directory_clients`; `reset_clients()` and `set_client_factory()` close both caches; a miss in one cache never discards the other or `_membership`.
  - `entra.directory_client(cfg: EntraConfig, secret: str) -> GraphClient` — `_client(cfg, secret)` without custom endpoints; otherwise a separate cached client with `set_endpoints(base_url, login_url)`. Same cache rules.
  - Each `*_people` module: `listed_from(...) -> ListedUser` (Okta `listed_from(raw: dict)`, Entra `listed_from(item: dict, *, full: bool = False)`, Google `listed_from(raw: dict, *, deleted: bool = False)`), `list_users(cursor: str | None, *, force_full: bool = False, deadline: float, sleep: Callable[[float], None] = time.sleep) -> Listing`, `read_person(email: str) -> ListedUser | ProfileGone`, `read_photo(external_id: str, email: str)`, bodies moved unchanged except for the client they take.
  - `google_people._client() -> GoogleDirectoryClient` is cached (keyed on subject, key fingerprint, base URL) and no longer closed after each call; `google_people.reset_clients() -> None`; `google_people._build_client(subject: str, key: dict, base_url: str | None) -> GoogleDirectoryClient` (the test seam; Task 3 adds `credentials`).
  - `sweep._module(provider)` returns the `*_people` module.

- [ ] **Step 1: Write the failing tests** (the second pins Review Focus 3). Add a `FakeOkta` (`tests/_fake_okta.py`) to the `one_sync` fixture through `okta.set_client_factory`, with users `00u1 alice@example.com`, `00u2 bob@example.com`, `00u3 carol@example.com` and groups `00g1 agnes-finance` (alice, bob) and `00g2 other` (carol); `alice` is a fixture user with the Google sign-in marker. `FakeOkta._api` must answer `/api/v1/users` with `search=lastUpdated gt "…"` by returning every user (today it answers 400); add that to the fake. `_settings(..., okta_mode="group")` writes `membership_mode: group` and `group_prefix: agnes-`.

```python
def test_the_pass_and_group_sync_share_one_okta_client_and_token(one_sync):
    _refresh(alice, "okta_sync")
    sweep.sweep_provider("okta")
    _refresh(alice, "okta_sync")
    assert one_sync.okta.calls.count("POST /oauth2/v1/token") <= 2
    assert okta.directory_client(okta_config.load(), _okta_key()) is okta._client(okta_config.load(), _okta_key())

def test_a_pass_between_two_group_mode_refreshes_keeps_the_group_client_and_its_membership_cache(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group")
    _refresh(alice, "okta_sync")
    sweep.sweep_provider("okta")
    _refresh(alice, "okta_sync")
    assert one_sync.okta.calls.count("GET /api/v1/groups/00g1/users") == 1
```

(`<= 2` allows the DPoP nonce retry of the one token request.)

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py -k "share_one_okta or membership_cache"`
Expected: FAIL — `okta.directory_client` does not exist.

- [ ] **Step 3: Implement the clients and move the modules.** Move `listed_from`, `list_users`, `read_person`, `read_photo` with their helpers (`_read_all`, `_read_pages`, `_listing_error`, `_manager_ref`, `_aliases`, `_primary_organization`, `_unit_path`, `_manager`) into the `*_people` modules. Their `_client()` calls `okta.directory_client` / `entra.directory_client`. Google `_client()` keeps today's rule (a stored key is required; Task 3 adds keyless). Delete the three `directory_sync` modules with their `read()`, `_okta_id`, `_object_id`, `profile_from`, `set_service_factory` and `_profile_client`/`_directory_client`. Delete the dead client methods and types listed under Files.

- [ ] **Step 4: Point the existing tests at the new modules.** In `tests/db_pg/test_directory_sweep_pg.py`, the `world` fixture patches `google_people._build_client` instead of `directory_google._build_client` and calls `okta.reset_clients()` instead of `directory_okta.reset_clients()`. Same in the base-URL test at line 634.

- [ ] **Step 5: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_entra_group_source_pg.py tests/test_okta_client.py tests/db_pg/test_admin_group_sources_entra_api.py`
Expected: PASS, including `test_directory_settings_never_steer_the_sign_in_clients_and_a_delta_link_for_another_host_is_dropped`.

- [ ] **Step 6: Lint and commit**

```bash
$V/bin/ruff check app/auth/group_sources/ app/auth/directory_sync/ src/directory/sync.py tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/_fake_okta.py
git add app/auth/group_sources/okta_people.py app/auth/group_sources/entra_people.py app/auth/group_sources/google_people.py app/auth/group_sources/okta.py app/auth/group_sources/entra.py app/auth/group_sources/okta_client.py app/auth/group_sources/entra_client.py app/auth/directory_sync/sweep.py src/directory/sync.py tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/_fake_okta.py
git rm app/auth/directory_sync/okta.py app/auth/directory_sync/entra.py app/auth/directory_sync/google.py
git commit -m "Directory sync: run the company-wide pass on the group-source clients"
```

---

### Task 3: Okta group-mode listing and Google keyless listing

**Files:**
- Modify: `src/directory/sync.py` (`Listing`, lines 201–206)
- Modify: `app/auth/group_sources/okta_client.py` (`OktaMember`, `list_group_members`)
- Modify: `app/auth/group_sources/okta.py` (`_GroupData`, `_read_group`, `_group_data`)
- Modify: `app/auth/group_sources/okta_people.py` (`list_users`)
- Modify: `app/auth/group_sync.py` (`build_directory_service`, `_directory_credentials`)
- Modify: `app/auth/group_sources/google_client.py` (`GoogleDirectoryClient.__init__`, `_token`)
- Modify: `app/auth/group_sources/google_people.py` (`_client`)
- Modify: `app/auth/directory_sync/sweep.py` (success path of `sweep_provider`)
- Modify: `tests/db_pg/test_directory_sweep_pg.py` (the `_build_client` lambdas take `credentials=None`)
- Test: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: `okta.directory_client`, `google_people._build_client` (Task 2); `note_missing_permission` (Task 1).
- Changes: `google_people._build_client(subject: str, key: dict | None, base_url: str | None, credentials: Any | None = None) -> GoogleDirectoryClient`.
- Produces:
  - `Listing.missing_permission: str | None = None` — a listing that worked around a missing people permission names it; `sweep_provider` passes it to `note_missing_permission(provider, listing.missing_permission)` after a finished pass (replacing Task 1's `None`).
  - `OktaMember.raw: dict = field(default_factory=dict, compare=False, repr=False)`, filled by `list_group_members`.
  - `_GroupData.people: dict[str, ListedUser] | None = None` — the members' profiles (active and gone) when read with `people=True`.
  - `okta._read_group(client: OktaClient, group_id: str, name: str, *, people: bool = False) -> _GroupData`; `okta._group_data(cfg, client, *, force: bool = False, people: bool = False)` — with `people=True`, a loaded entry whose `people is None` counts as due.
  - `okta.mirrored_people(cfg: OktaConfig, signing_key: str) -> list[ListedUser]` — the loaded mirrored groups' members, one per Okta id.
  - `group_sync.directory_credentials(subject: str, sa_email: str | None, key: dict | None, scope: str = SCOPE) -> Any` (google-auth credentials; `build_directory_service` builds on it) and `group_sync.directory_access(scope: str) -> tuple[str, dict | None, Any | None]` — `(subject, key, keyless_credentials)`, built through `_directory_credentials()`; raises `GroupFetchUnavailable` like it.
  - `GoogleDirectoryClient.__init__(self, subject: str, key: dict[str, Any] | None, *, http: httpx.Client | None = None, base_url: str | None = None, scope: str = SCOPE, credentials: Any | None = None)`. With `key is None`, `_token()` refreshes `credentials` through `google.auth.transport.requests.Request()` when not `valid` and returns `credentials.token`; `RefreshError` containing `unauthorized_client` → `GoogleUnavailable("scope_not_granted")`, other `RefreshError` → `"token_rejected"`, `TransportError` → `"network"`.

- [ ] **Step 1: Write the failing tests.** Group mode settings: `membership_mode: group`, `group_prefix: agnes-`, FakeOkta groups `00g1 agnes-finance` (alice, bob) and `00g2 other` (carol).

```python
def test_okta_group_mode_lists_everyone_with_users_read_on_its_own_token(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group")
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["full"], tally["failed"]) == (3, True, 0)
    assert {"okta.users.read"} in one_sync.okta.token_scopes.values()
    assert directory_repo().sync_header("sync:okta")["missing_scope"] is None

def test_okta_group_mode_without_users_read_lists_only_the_mirrored_groups(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group")
    one_sync.okta.granted_scopes = {"okta.groups.read"}
    tally = sweep.sweep_provider("okta")
    assert (tally["read"], tally["full"], tally["gone"], tally["failed"]) == (2, False, 0, 0)
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"
    assert _sync_emails("sync:okta") == {"alice@example.com", "bob@example.com"}

def test_google_keyless_listing_reads_everyone_with_the_group_sync_credentials(one_sync, monkeypatch):
    asked = []
    monkeypatch.setattr(group_sync, "directory_credentials", lambda subject, sa, key, scope: asked.append(scope) or FakeCredentials("keyless-token"))
    tally = sweep.sweep_provider("google")
    assert (tally["failed"], tally["read"]) == (0, 65)
    assert asked == [MISSING_SCOPE["google"]]
```

For the Google test the fixture stores no service-account key, sets `group_sources.google.sa_email`, and serves the users list from the default world of `scripts/dev/directory_mocks` (`Mock`, `mock_client`; 65 people, as in `test_run_now_sweeps_every_provider_or_rereads_one_person`) with `mock.tokens["google"].add("keyless-token")`, injected through `google_people._build_client`. `FakeCredentials(token)` has `valid = True`, `token` and a no-op `refresh(request)`.

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py -k "group_mode_lists or without_users_read or keyless"`
Expected: FAIL — the users-read-less listing raises `scope_not_granted`; the keyless listing raises `not_configured`.

- [ ] **Step 3: Implement.** `okta_people.list_users`: in group mode, on `OktaUnavailable("scope_not_granted")` (direct, or as the cause of `retry.OutOfTime`) from the users listing, return `Listing(users=okta.mirrored_people(cfg, key), full=False, cursor=None, complete=False, missing_permission=PEOPLE_PERMISSIONS["okta"].name)`. `_read_group(..., people=True)` stores `okta_people.listed_from(m.raw)` for every member (local import; no import cycle). `google_people._client()`: `cfg.enabled` and `cfg.subject`, else `ListingError("not_configured")`; `subject, key, credentials = group_sync.directory_access(SCOPE)` (`GroupFetchUnavailable` → `ListingError("not_configured", None, str(exc))`); build with `source_settings("google").base_url`.

- [ ] **Step 4: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_google_group_resync_pg.py`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
$V/bin/ruff check src/directory/sync.py app/auth/group_sources/ app/auth/group_sync.py app/auth/directory_sync/sweep.py tests/db_pg/test_directory_one_sync_pg.py
git add src/directory/sync.py app/auth/group_sources/okta_client.py app/auth/group_sources/okta.py app/auth/group_sources/okta_people.py app/auth/group_sync.py app/auth/group_sources/google_client.py app/auth/group_sources/google_people.py app/auth/directory_sync/sweep.py tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py
git commit -m "Directory sync: Okta group mode lists the mirrored groups without okta.users.read; Google lists keyless"
```

---

### Task 4: The per-person hand-over, and Okta's profile on the group fetch

**Files:**
- Modify: `app/auth/group_sources/types.py` (`Groups`)
- Modify: `src/directory/sync.py` (add `people_wanted`)
- Modify: `app/auth/directory_sync/sweep.py` (split `read_one`, lines 170–200)
- Create: `app/auth/directory_sync/person.py`
- Modify: `app/auth/group_sources/okta_client.py` (`OktaUser`, `_user`)
- Modify: `app/auth/group_sources/okta.py` (`fetch`, `_fetch_from_groups`, `_apply`)
- Test: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: `note_missing_permission`, `note_person_error` (Task 1); `okta_people.listed_from` (Task 2); `_GroupData.people`, `_group_data(..., people=...)` (Task 3).
- Produces:
  - `Groups(groups: tuple[ExternalGroup, ...], person: ListedUser | None = None, person_error: ListingError | None = None)`.
  - `people_wanted(provider: str) -> bool` — `directory_sync_enabled()` and `source_settings(provider)` has no `base_url`, no `login_url` and `base_url_invalid` is false.
  - `sweep.write_one(provider: str, listed: ListedUser) -> dict[str, Any]` — `apply_listed(source, [listed])`, `finish_sweep(source, cursor=None, seen=None, header=False)`, announce departures; returns the tally `read_one` returned. `read_one` calls it.
  - `person.MAX_PENDING = 500`; `person.hand_over(provider: str, read: Callable[[], ListedUser | None], *, proves_permission: bool = True) -> bool` — submits to a one-worker `ThreadPoolExecutor(thread_name_prefix="directory-person")`; returns `False` without submitting when `MAX_PENDING` writes are pending or the executor is shut down.
  - `person.known(result: Groups) -> ListedUser | None` — raises `result.person_error` when set, else returns `result.person`.
  - `person.flush(timeout: float = 10.0) -> bool` — waits for pending writes; `person._reset_for_tests() -> None`.
  - `OktaUser.raw: dict = field(default_factory=dict, compare=False, repr=False)`, set by `OktaClient._user`.

The write, `person._write(provider, read, proves_permission)`:
1. `people_wanted(provider)` is false → return.
2. `listed = read()`. `ListingError` with `missing_scope` → `note_missing_permission(provider, error.missing_scope)`; other `ListingError` → `note_person_error(provider, error.code, error.detail)`; any other exception → `note_person_error(provider, "error")` and a `debug` log; return.
3. `listed is None` → return.
4. `sweep.write_one(provider, dataclasses.replace(listed, present=listed.present - {"status"}))`.
5. `note_person_error(provider, None)`; when `proves_permission`, `note_missing_permission(provider, None)`.

The hand-over sits at the end of each source's `_apply`, which only `group_resync._fetch_and_apply` calls (freshness and self-heal), so a sign-in callback never reads a profile: when `apply_fetch` returned `"applied"` and the result is a `Groups` carrying `person` or `person_error`, call `person.hand_over(<provider>, partial(person.known, result), proves_permission=...)`. Nothing is handed over for any other outcome, including `user_gone`, `conflict` and `unavailable`.

Okta `fetch` with `people_wanted("okta")`: user mode attaches `okta_people.listed_from(okta_user.raw)` (a `KeyError`/`TypeError` becomes `person_error=ListingError("bad_response")`); group mode calls `_group_data(cfg, client, people=True)` and attaches `data.people[okta_id]` from a loaded group that lists `okta_id`. `proves_permission` is `not cfg.group_centric`. With `people_wanted` false, the requests are exactly today's.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_okta_refresh_writes_the_profile_with_no_extra_request(one_sync):
    one_sync.okta.users["00u1"]["profile"].update(title="Analyst", department="Finance")
    _settings(one_sync.tmp_path, sync=False)
    calls_off = _okta_calls_of_one_first_refresh(one_sync)
    _settings(one_sync.tmp_path, sync=True)
    calls_on = _okta_calls_of_one_first_refresh(one_sync)
    assert calls_on == calls_off
    assert all(scopes == {"okta.users.read"} for scopes in one_sync.okta.token_scopes.values())
    assert person.flush()
    assert (_visible("alice@example.com")["title"], _visible("alice@example.com")["unit"]) == ("Analyst", "Finance")
    assert directory_repo().sync_header("sync:okta")["last_sweep_at"] is None

def test_an_okta_user_gone_or_suspended_writes_nothing_to_the_directory(one_sync):
    one_sync.okta.users["00u1"]["status"] = "SUSPENDED"
    assert _refresh(alice, "okta_sync") == "user_gone"
    assert person.flush() and _sync_emails("sync:okta") == set()

def test_okta_group_mode_profile_comes_from_the_group_read_and_never_clears_a_missing_users_read(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group")
    permission.note_missing_permission("okta", "okta.users.read")
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert "alice@example.com" in _sync_emails("sync:okta")
    assert directory_repo().sync_header("sync:okta")["missing_scope"] == "okta.users.read"

def test_group_mode_cache_read_before_sync_was_on_is_read_again_for_profiles(one_sync):
    _settings(one_sync.tmp_path, okta_mode="group", sync=False)
    _refresh(alice, "okta_sync")
    _settings(one_sync.tmp_path, okta_mode="group", sync=True)
    assert _refresh(alice, "okta_sync") == "applied" and person.flush()
    assert "alice@example.com" in _sync_emails("sync:okta")

def test_a_profile_handed_over_after_sync_was_turned_off_writes_nothing(one_sync):
    def read():
        _settings(one_sync.tmp_path, sync=False)
        return ListedUser(external_id="00u9", email="late@example.com")
    assert person.hand_over("okta", read) and person.flush()
    assert "late@example.com" not in _sync_emails("sync:okta")

def test_a_full_queue_drops_the_profile_and_never_holds_up_groups(one_sync, monkeypatch):
    monkeypatch.setattr(person, "MAX_PENDING", 0)
    assert _refresh(alice, "okta_sync") == "applied"
    assert "okta:00g1" in _groups(alice["id"], "okta_sync")
    assert person.flush() and _sync_emails("sync:okta") == set()
```

`_okta_calls_of_one_first_refresh` calls `group_sync_state_repo().unlink(alice_id, "okta_sync")` and `okta.reset_clients()`, clears `fake.calls` and `fake.token_scopes`, refreshes once and returns `list(fake.calls)`. `_refresh(user, source)` wraps `group_resync.resync_user(user["id"], user["email"], min_age_seconds=0, trigger="freshness", source=source)`. In the cache test the second refresh would reuse the module's 15-minute membership cache, so without the people rule it hands over nothing.

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py -k "okta_refresh or okta_user_gone or profile_comes_from or cache_read_before or turned_off or full_queue"`
Expected: FAIL — `app.auth.directory_sync.person` does not exist.

- [ ] **Step 3: Implement** the interfaces above in `types.py`, `src/directory/sync.py`, `sweep.py`, `person.py`, `okta_client.py` and `okta.py`.

- [ ] **Step 4: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_group_engine_sources_pg.py tests/db_pg/test_group_engine_characterization.py tests/db_pg/test_directory_sweep_pg.py`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
$V/bin/ruff check app/auth/group_sources/ app/auth/directory_sync/ src/directory/sync.py tests/db_pg/test_directory_one_sync_pg.py
git add app/auth/group_sources/types.py src/directory/sync.py app/auth/directory_sync/sweep.py app/auth/directory_sync/person.py app/auth/group_sources/okta_client.py app/auth/group_sources/okta.py tests/db_pg/test_directory_one_sync_pg.py
git commit -m "Group sync writes the Okta profile it already has to the directory, off the group-sync thread"
```

---

### Task 5: Entra's profile on the same call, Google's on one `users.get`

**Files:**
- Modify: `app/auth/group_sources/entra_client.py` (`_user` becomes public)
- Modify: `app/auth/group_sources/entra.py` (`fetch`, `_apply`)
- Modify: `app/auth/group_sources/google_people.py` (add `read_for_group_sync`)
- Modify: `app/auth/group_resync.py` (`_google_apply`, lines 408–420)
- Modify: `tests/_fake_graph.py` (record queries; refuse `$expand` on demand)
- Test: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: `person.hand_over`, `person.known`, `people_wanted` (Task 4); `entra_people.listed_from`, `google_people._client` (Tasks 2–3).
- Produces:
  - `GraphClient.user_from(raw: dict) -> EntraUser` (staticmethod; the former `_user`).
  - `google_people.read_for_group_sync(email: str) -> ListedUser | None` — `None` while `GOOGLE_ADMIN_SDK_MOCK_GROUPS` is set; `_client().get_user(email)` → `listed_from(raw)`; `GoogleNotFound` → `None` (not a departure); `GoogleUnavailable` → raises `_listing_error(exc)`.
  - `FakeGraph.queries: list[tuple[str, dict[str, str]]]` (path and query of every API call) and `FakeGraph.refuse_expand: bool = False` (403 `Authorization_RequestDenied` for a request carrying `$expand`).

Entra `fetch` with `people_wanted("entra")`: where today it calls `client.get_user(id)` (bound id, or the sign-in object id), it calls `client.get_listing_record(id)` and builds the user with `GraphClient.user_from(record)`; the person is `entra_people.listed_from(record, full=True)`. On a `GraphUnavailable` from that wider read it sets `person_error=ListingError(exc.code, None, exc.detail)` and falls back to today's `client.get_user(id)` for the groups; `GraphNotFound` behaves as today. On the first link through `find_by_login`, after the link it reads `get_listing_record(hits[0].id)` once for the person (a failure only sets `person_error`). `_apply` hands over with `proves_permission=True`.

`_google_apply`: after `apply_user_groups(...)` returns `applied` and `people_wanted("google")`, call `person.hand_over("google", partial(google_people.read_for_group_sync, email))`; its outcome is unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_entra_reads_the_profile_on_the_same_call_only_while_sync_is_on(one_sync):
    _settings(one_sync.tmp_path, sync=False)
    _refresh(alice, "microsoft_sync")
    one_sync.graph.queries.clear()
    _refresh(alice, "microsoft_sync")
    user_reads = [q for p, q in one_sync.graph.queries if p == "/v1.0/users/oid-alice"]
    assert user_reads and all(q.get("$select") == "id,userPrincipalName,mail,accountEnabled" and "$expand" not in q for q in user_reads)
    one_sync.graph.queries.clear()
    _settings(one_sync.tmp_path, sync=True)
    _refresh(alice, "microsoft_sync")
    wide = [q for p, q in one_sync.graph.queries if p == "/v1.0/users/oid-alice"]
    assert len(wide) == len(user_reads) and all("$expand" in q for q in wide)
    assert person.flush() and "alice@example.com" in _sync_emails("sync:entra")

def test_entra_groups_apply_when_the_wider_read_is_refused(one_sync):
    one_sync.graph.refuse_expand = True
    assert _refresh(alice, "microsoft_sync") == "applied"
    assert _groups(alice["id"], "microsoft_sync")
    assert person.flush()
    header = directory_repo().sync_header("sync:entra")
    assert (header["person_error"], header["missing_scope"]) == ("permission_missing", None)

def test_google_reads_the_profile_with_one_users_get_and_never_with_sync_off(one_sync):
    _settings(one_sync.tmp_path, sync=False)
    _refresh(alice, "google_sync")
    assert person.flush() and one_sync.google.get_user_calls == []
    _settings(one_sync.tmp_path, sync=True)
    _refresh(alice, "google_sync")
    assert person.flush() and one_sync.google.get_user_calls == ["alice@example.com"]

def test_a_refused_google_profile_read_leaves_groups_applied_and_is_recorded_once(one_sync, caplog):
    one_sync.google.fail_with = GoogleUnavailable("scope_not_granted")
    for user in (alice, bob, carol):
        assert _refresh(user, "google_sync") == "applied"
    assert person.flush()
    assert directory_repo().sync_header("sync:google")["missing_scope"] == MISSING_SCOPE["google"]
    assert _audit_actions(one_sync)["directory.permission_missing"] == 1
    assert len([r for r in caplog.records if r.name == "app.auth.directory_sync.permission" and r.levelname == "WARNING"]) == 1

def test_a_suspended_google_user_read_with_group_sync_is_not_a_departure(one_sync):
    one_sync.google.users["alice@example.com"]["suspended"] = True
    _refresh(alice, "google_sync")
    assert person.flush()
    assert _person_status("alice@example.com") == "active"
```

Alice is bound to Entra by the first refresh, so the measured refreshes take the bound `/users/{id}` path. The Google fake is patched in as `google_people._client` and records `get_user_calls` (it answers from `users`, or raises `fail_with`); `GOOGLE_ADMIN_SDK_MOCK_GROUPS` is unset for these tests and `group_sync._fetch_real_outcome` is patched to return `FetchOutcome(["agnes-team@example.com"])`, so groups need no network. Users carry the Google sign-in marker (`google_group_sync_state_repo().mark_google_sign_in`).

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py -k "entra_reads or wider_read or google_reads or refused_google or suspended_google"`
Expected: FAIL.

- [ ] **Step 3: Implement** the interfaces above.

- [ ] **Step 4: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_entra_group_source_pg.py tests/db_pg/test_google_group_resync_pg.py tests/test_google_group_resync.py tests/db_pg/test_admin_group_sources_entra_api.py`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
$V/bin/ruff check app/auth/group_sources/ app/auth/group_resync.py tests/_fake_graph.py tests/db_pg/test_directory_one_sync_pg.py
git add app/auth/group_sources/entra_client.py app/auth/group_sources/entra.py app/auth/group_sources/google_people.py app/auth/group_resync.py tests/_fake_graph.py tests/db_pg/test_directory_one_sync_pg.py
git commit -m "Group sync writes the Entra and Google profiles to the directory; groups apply when the profile read fails"
```

---

### Task 6: One report of groups and people for REST

**Files:**
- Create: `app/api/directory_sync_report.py`
- Modify: `app/api/admin_directory_sync.py` (`_SCOPE_HINTS`, `DirectorySyncProvider`, `_provider_status`, both docstrings)
- Modify: `app/api/admin_group_sources.py` (`OktaSourceStatus`, `_status`), `app/api/admin_group_sources_entra.py` (`EntraSourceStatus`, `_status`), `app/api/admin_group_sources_google.py` (`GoogleSourceStatus`, `_status`)
- Modify: `app/auth/directory_sync/resync.py` (`_message`, lines 92–102)
- Modify: `tests/snapshots/openapi.json` (regenerated)
- Modify: `tests/db_pg/test_directory_sweep_pg.py::test_a_missing_permission_is_named_in_the_providers_words` (lines 301–308)
- Test: `tests/db_pg/test_directory_one_sync_pg.py`

**Interfaces:**
- Consumes: the maps and `people_permission` (Task 1); `sync_header` (Task 1); `group_sync_state_repo().stats`, `google_group_sync_state_repo().stats`; the existing `_HINTS` dicts of the three group-source modules.
- Produces:
  - `SyncState = Literal["ok", "partial", "missing_permission", "error", "off", "not_configured"]`
  - `class SyncPart(BaseModel)`: `state: SyncState`, `summary: str` (what works and what does not, in words), `missing_permission: str | None = None`, `where_to_grant: str | None = None`, `without_it: str | None = None`, `provider_message: str | None = None` (the provider's own words). Each field has a `Field(description=...)`.
  - `class SyncReport(BaseModel)`: `groups: SyncPart`, `people: SyncPart`.
  - `groups_part(provider: str) -> SyncPart`; `people_part(provider: str, header: dict[str, Any] | None) -> SyncPart`; `sync_report(provider: str, header: dict[str, Any] | None) -> SyncReport`; `load_sync_report(provider: str) -> SyncReport` (reads `sync_header` only while directory sync is on).
  - `DirectorySyncProvider` loses `scope`, `missing_scope`, `hint` and gains `groups: SyncPart`, `people: SyncPart`.
  - `OktaSourceStatus`, `EntraSourceStatus`, `GoogleSourceStatus` gain `sync_report: SyncReport` (from `load_sync_report`).

People part, first match wins (`label` = `LABELS[provider]`):

| Condition | state | summary |
|---|---|---|
| directory sync off | `off` | `"Directory sync is off, so nothing about people is read from {label}."` |
| group source not configured, Entra, and switch `microsoft_group_sync` or `sso_group_sync` on | `not_configured` | `"Not configured: add the Entra Group Source app credentials with User.Read.All."` |
| group source not configured | `not_configured` | `not_configured_message(provider)` |
| `missing_scope` set, Okta in group mode | `partial` | `"Okta refused the read of every user, so only people in the mirrored groups are read."` |
| `missing_scope` set | `missing_permission` | `f"{label} refused the read. Groups and imports keep working. {perm.without_it}."` |
| `last_error` set and `last_error_at` later than `last_sweep_at` | `error` | `f"The last company-wide read failed: {hint or last_error}."` |
| `person_error` set | `error` | `f"The last profile read with a group refresh failed: {hint or person_error}."` |
| otherwise | `ok` | `"Syncing."` |

`partial` and `missing_permission` carry `perm = people_permission(provider, service_account=..., client_id=...)`: for Google, `service_account` is the stored key's `client_email`, else `google_config.load().sa_email`; `client_id` is the stored key's `client_id`. `provider_message` is `last_error_detail` for the pass rows and `person_error_detail` for the person row.

Groups part (`stats` from the source's state repo; `code` = `last_failure_outcome` without `unavailable:`):

| Condition | state | summary |
|---|---|---|
| group source settings incomplete (Okta: domain, client id, key; Entra: tenant, client id, secret; Google: switch on and subject) | `not_configured` | `"Not set up."` |
| complete but switched off | `off` | `"Switched off."` |
| `last_failure_at` later than `last_success_at` (or no success) and `code in GROUP_PERMISSION_CODES[provider]` | `missing_permission` | `f"{label} refused the group read. {perm.without_it}."`, `perm = GROUP_PERMISSIONS["okta_groups" if Okta group mode else provider]` |
| the same, any other code | `error` | `f"The last group refresh failed: {hint or code}."` |
| otherwise | `ok` | `"Syncing."` |

The groups part's `provider_message` stays `None`: group sync stores only an outcome code.

`resync._message` names the permission and where: `f"{blocked} could not be read until {perm.name} is granted: {perm.where_to_grant}."`.

- [ ] **Step 1: Write the failing tests.** Update the existing sweep test and add four:

```python
def test_a_missing_permission_is_named_in_the_providers_words(world):
    world.mock.scenario("bad_permission", vendor="entra")
    world.sweep("entra")
    people = world.status("entra")["people"]
    assert people["state"] == "missing_permission"
    assert people["missing_permission"] == "User.Read.All"
    assert people["where_to_grant"] == PEOPLE_PERMISSIONS["entra"].where_to_grant
    assert people["without_it"] == 'No titles, managers, units or status changes from Entra; no "Only in Entra" list'
    assert "Authorization_RequestDenied" in people["provider_message"]
    assert world.status("entra")["groups"]["state"] == "ok"

def test_okta_group_mode_without_users_read_reports_people_partial(one_sync):
    ...  # setup of the Task 3 test, then GET /api/admin/directory/sync
    assert okta_row["people"]["state"] == "partial"
    assert okta_row["people"]["missing_permission"] == "okta.users.read"

def test_entra_with_delegated_sign_in_only_reports_people_not_configured(one_sync):
    ...  # entra group source disabled, auth.sso.group_sync_enabled: true
    assert entra_row["people"]["state"] == "not_configured"
    assert entra_row["people"]["summary"] == "Not configured: add the Entra Group Source app credentials with User.Read.All."

def test_the_group_source_page_reports_groups_and_people(one_sync):
    report = one_sync.client.get("/api/admin/group-sources/okta", headers=one_sync.auth).json()["sync_report"]
    assert (report["groups"]["state"], report["people"]["state"]) == ("ok", "ok")
    _settings(one_sync.tmp_path, sync=False)
    report = one_sync.client.get("/api/admin/group-sources/okta", headers=one_sync.auth).json()["sync_report"]
    assert report["people"]["state"] == "off"

def test_google_missing_permission_names_the_service_account_and_where_its_client_id_is(one_sync):
    permission.note_missing_permission("google", MISSING_SCOPE["google"])
    keyed = _sync_row(one_sync, "google")["people"]["where_to_grant"]
    assert one_sync.google_key["client_id"] in keyed and one_sync.google_key["client_email"] in keyed
    _drop_google_key(one_sync)
    assert '"OAuth 2 Client ID"' in _sync_row(one_sync, "google")["people"]["where_to_grant"]
```

- [ ] **Step 2: Run them to see them fail**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py -k "missing_permission or partial or delegated or group_source_page or client_id"`
Expected: FAIL — `KeyError: 'people'`.

- [ ] **Step 3: Implement** `app/api/directory_sync_report.py` and wire it into the four status responses and `_message`. Delete `_SCOPE_HINTS`. Rewrite the `GET /sync` docstring to describe `groups` and `people` with their states, and add `sync_report` to the three group-source `GET` docstrings.

- [ ] **Step 4: Regenerate the OpenAPI snapshot and the web types**

Run: `PYTHONPATH=$PWD $V/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json && (cd web && node scripts/generate-api.mjs api)`
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` gain `SyncPart` and `SyncReport`.

- [ ] **Step 5: Run the tests**

Run: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/test_openapi_snapshot.py tests/db_pg/test_admin_group_sources_entra_api.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py`
Expected: PASS.

- [ ] **Step 6: Lint and commit**

```bash
$V/bin/ruff check app/api/directory_sync_report.py app/api/admin_directory_sync.py app/api/admin_group_sources.py app/api/admin_group_sources_entra.py app/api/admin_group_sources_google.py app/auth/directory_sync/resync.py tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py
git add app/api/directory_sync_report.py app/api/admin_directory_sync.py app/api/admin_group_sources.py app/api/admin_group_sources_entra.py app/api/admin_group_sources_google.py app/auth/directory_sync/resync.py tests/snapshots/openapi.json web/src/api/schema.d.ts tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py
git commit -m "Directory sync status and the group-source pages report groups and people in plain words"
```

---

### Task 7: CLI and MCP

**Files:**
- Modify: `cli/commands/admin_directory_sync.py` (`status`, lines 29–57)
- Modify: `cli/commands/admin_directory.py` (`sources`, lines 295–300)
- Modify: `app/api/mcp/foundation_tools.py` (`admin_directory_sync_status` docstring, line 9530)
- Modify: `tests/test_cli_admin_directory.py` (fixture at lines 104–139)

**Interfaces:**
- Consumes: the `GET /api/admin/directory/sync` shape from Task 6.
- Produces: `agnes admin directory sync status` prints per provider, after the header line:

```
  Groups: <groups.summary>
  People: <people.summary>
  Grant <part.missing_permission>: <part.where_to_grant>      (for each part with a missing_permission)
  In <label>'s words: <part.provider_message>                  (when set)
```

then the existing `Last read`, `Last sweep` and counts lines. The `hint`/`missing_scope` lines go. `agnes admin directory sources` prints `   Missing permission: {people.missing_permission}` from `provider["people"]`.

- [ ] **Step 1: Write the failing test** in `tests/test_cli_admin_directory.py`, and update the `sources` test fixture to carry `"people": {"state": "ok", "summary": "Syncing.", "missing_permission": None, ...}` in place of `"missing_scope": None`.

```python
def test_sync_status_prints_groups_and_people_and_how_to_grant(monkeypatch):
    row = _sync_row("okta", groups=_part("ok", "Syncing."), people=_part("missing_permission", "Okta refused the read. Groups and imports keep working. No titles…", missing_permission="okta.users.read", where_to_grant="Applications → the Agnes app → Okta API Scopes → Grant", provider_message="invalid_scope"))
    monkeypatch.setattr("cli.commands.admin_directory_sync.api_get", lambda path, **kw: Reply(200, {"providers": [row]}))
    out = CliRunner().invoke(admin_directory_sync_app, ["status"]).output
    assert "  Groups: Syncing." in out
    assert "  People: Okta refused the read." in out
    assert "  Grant okta.users.read: Applications → the Agnes app → Okta API Scopes → Grant" in out
    assert "  In Okta's words: invalid_scope" in out
```

- [ ] **Step 2: Run it to see it fail**

Run: `$PYTEST tests/test_cli_admin_directory.py`
Expected: FAIL on the new test.

- [ ] **Step 3: Implement** the output above, and rewrite the MCP docstring's second paragraph: each provider lists `groups` and `people`, each with `state` (`ok`, `partial`, `missing_permission`, `error`, `off`, `not_configured`), `summary`, `missing_permission`, `where_to_grant`, `without_it` and `provider_message`, then the timestamps and `counts` as today.

- [ ] **Step 4: Run the tests**

Run: `$PYTEST tests/test_cli_admin_directory.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
$V/bin/ruff check cli/commands/admin_directory_sync.py cli/commands/admin_directory.py app/api/mcp/foundation_tools.py tests/test_cli_admin_directory.py
git add cli/commands/admin_directory_sync.py cli/commands/admin_directory.py app/api/mcp/foundation_tools.py tests/test_cli_admin_directory.py
git commit -m "CLI and MCP: directory sync status shows groups and people and how to grant a missing permission"
```

---

### Task 8: Web — Sync tab, banner, Sources rows and the group-source cards

**Files:**
- Create: `web/src/features/admin-directory/syncParts.tsx`
- Modify: `web/src/features/admin-directory/syncModel.ts` (export `SyncPart`, `SyncReport`)
- Modify: `web/src/features/admin-directory/SyncTab.tsx` (`providerFacts`, lines 35–90)
- Modify: `web/src/features/admin-directory/SyncStatus.tsx` (`grantText`, `directorySyncNoticeItems`, lines 16–32)
- Modify: `web/src/features/admin-directory/sources.tsx` (lines 83–93)
- Modify: `web/src/features/admin-server-config/connections/signOn.tsx` (Okta facts ~line 712, Entra ~1059, Google ~1394)
- Modify: `web/src/routes/admin/directory.test.tsx` (fixture lines 129–160), `web/src/features/admin-server-config/connections/signOn.test.tsx`

**Interfaces:**
- Consumes: `components['schemas']['SyncPart']`, `['SyncReport']` (Task 6).
- Produces (`syncParts.tsx`):
  - `partTone(part: SyncPart): StatusTone` — `ok` → `'ready'`, `partial` and `missing_permission` → `'needs-you'`, `error` → `'failed'`, `off` → `'stopped'`, `not_configured` → `'unavailable'`.
  - `partFacts(report: { groups: SyncPart; people: SyncPart }, label: string): Fact[]` — `Groups` and `People` facts (`<StatusMark quiet tone={partTone(part)} /> {part.summary}`), then for each part with a `missing_permission` a `Grant` fact (`{missing_permission}: {where_to_grant}`), then an `In {label}'s words` fact for each `provider_message`.
  - `permissionNotice(row: DirectorySyncProvider): NoteItem | null` — the first of `people`, `groups` whose state is `missing_permission` or `partial`: `{ id: 'adm-dir-sync-' + row.provider, tone: 'warn', title: `${row.label}: ${part.missing_permission} is missing`, detail: `${part.without_it}. Grant it: ${part.where_to_grant}.`, action: { label: 'Open settings', href: settingsHref(row.provider) } }`.

Wiring: `SyncTab` replaces its `Permission` fact with `partFacts(row, row.label)`; its `Last error` fact stays for the pass. `directorySyncNoticeItems` maps `permissionNotice` over every provider (no `configured` filter: a part that is not configured never notices). `sources.tsx` reads `row.people.state === 'missing_permission'` with reason `Grant ${row.people.missing_permission}`, and an `error` people part with reason `row.people.summary`. Each signOn card appends `partFacts(s.sync_report, <provider label>)` to its facts. `runSummary` keeps the run result's `missing_scope`.

- [ ] **Step 1: Write the failing tests.** In `web/src/routes/admin/directory.test.tsx`, replace `scope`/`missing_scope`/`hint` in the `/sync` fixture with `groups`/`people` parts, and add:

```ts
it('names a missing permission on the Sync tab and in the banner until a good read', async () => {
  handlers.set('GET /api/admin/directory/sync', () => json({ providers: [oktaRow({ people: missingUsersRead })] }))
  mount(`${PATH}?tab=sync`)
  expect(await screen.findByText('Okta: okta.users.read is missing')).toBeInTheDocument()
  expect(screen.getByText(/Grant it: Applications → the Agnes app → Okta API Scopes → Grant/)).toBeInTheDocument()
  expect(screen.getByText(/okta\.users\.read: Applications → the Agnes app/)).toBeInTheDocument()
})
```

In `signOn.test.tsx`:

```ts
it('reports groups and people on the Okta card', async () => {
  // okta status fixture with sync_report { groups: ok "Syncing.", people: missing_permission }
  expect(await screen.findByText('Syncing.')).toBeInTheDocument()
  expect(screen.getByText(/Okta refused the read\. Groups and imports keep working\./)).toBeInTheDocument()
})
```

- [ ] **Step 2: Run them to see them fail**

Run (in `web/`): `./node_modules/.bin/vitest run src/routes/admin/directory.test.tsx src/features/admin-server-config/connections/signOn.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement** the interfaces and wiring above.

- [ ] **Step 4: Check and run**

Run (in `web/`): `./node_modules/.bin/tsc --noEmit -p . && ./node_modules/.bin/vitest run src/routes/admin/directory.test.tsx src/features/admin-server-config/connections/signOn.test.tsx src/patterns/archetype-guard.test.ts src/patterns/catalogue-coverage.test.ts && ./node_modules/.bin/oxfmt --check src/features/admin-directory/syncParts.tsx src/features/admin-directory/syncModel.ts src/features/admin-directory/SyncTab.tsx src/features/admin-directory/SyncStatus.tsx src/features/admin-directory/sources.tsx src/features/admin-server-config/connections/signOn.tsx src/routes/admin/directory.test.tsx src/features/admin-server-config/connections/signOn.test.tsx`
Expected: no type errors, tests PASS, formatting clean.

- [ ] **Step 5: Commit**

```bash
git add web/src/features/admin-directory/syncParts.tsx web/src/features/admin-directory/syncModel.ts web/src/features/admin-directory/SyncTab.tsx web/src/features/admin-directory/SyncStatus.tsx web/src/features/admin-directory/sources.tsx web/src/features/admin-server-config/connections/signOn.tsx web/src/routes/admin/directory.test.tsx web/src/features/admin-server-config/connections/signOn.test.tsx
git commit -m "Web: groups and people on the Sync tab, the Directory banner and the group-source cards"
```

---

### Task 9: Docs, glossary, C4 and the changelog

**Files:**
- Modify: `app/user_docs/admin-directory.md` ("Directory sync" lines 451–495, "Permissions" lines 496–513, "Settings" lines 515–548)
- Modify: `docs/auth-group-sources.md` (new section after "Admin from a directory group")
- Modify: `docs/CONFIGURATION.md` (rows at lines 321 and 323)
- Modify: `docs/api-reference.md` (directory sync block at lines 5392–5422; the three group-source `GET` descriptions)
- Modify: `GLOSSARY.md` ("Directory sync", line 1564)
- Modify: `docs/c4/l3/api/components.dsl` (`apiDirectorySync`, line 13), `docs/c4/l3/api/relationships.dsl` (lines 51–55); regenerate `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md`
- Create: `changelog.d/teag-1705-w11b-one-directory-sync.md`

**Interfaces:**
- Consumes: the copy and field names of Tasks 1, 6 and 7.
- Produces: no code.

Content each file must carry:
- **User docs, "Directory sync":** people are read in two ways — each group refresh writes that person's profile (Okta from what it already reads, Entra from the same call, Google with one `users.get`), and a company-wide pass on its interval lists everyone, renames and status changes. With directory sync off nothing extra is read. With a custom address the group refresh reads no profiles; the pass and photos use the address. Google works with or without a stored key. Drop "It needs the service account key stored on the Google group source" and "Nothing is read when someone opens a page" (a request never waits for a read).
- **User docs, "Permissions":** the spec table, then per provider the clicks to grant it (from `where_to_grant`) and what the Sync tab shows before ("People: ‹label› refused the read…", the Grant line, the banner) and after the next good read ("People: Syncing.", banner gone). Okta group mode without `okta.users.read`: "only people in the mirrored groups", state partial. Entra with sign-in only: "Not configured: add the Entra Group Source app credentials with User.Read.All."
- **`docs/auth-group-sources.md`:** a section "Permissions for groups and for people" with one table per provider: the group permission and the people permission side by side, where each is granted, and what stops without each.
- **`docs/CONFIGURATION.md`:** row 321 describes the two reads and the plain missing-permission report; row 323 says `base_url` and `login_url` apply to the company-wide pass and photos, and that with either set the group refresh reads no profiles.
- **`docs/api-reference.md`:** `GET /sync` answers `groups` and `people` per provider with `state`, `summary`, `missing_permission`, `where_to_grant`, `without_it`, `provider_message`; `scope`, `missing_scope` and `hint` are gone. The three group-source `GET`s carry `sync_report`. New audit actions `directory.permission_missing` and `directory.permission_granted`.
- **`GLOSSARY.md` "Directory sync":** reads people from the identity provider whose Group Source the instance already uses, in two ways: each group refresh also writes that person's profile, and a company-wide pass on a schedule lists everyone, including people who never signed in, follows renames and Departures, and pairs people by the provider's own id, then email, then alias. A missing read permission is reported per provider in plain words: what still works, the permission, where to grant it. Keep the existing sentences on precedence, deleting nothing and granting nothing.
- **C4:** `apiDirectorySync` description as in the glossary, naming `directory-sweep`, the one-worker profile write and the per-provider permission record; relationships: `apiGroupSync -> apiDirectorySync "Hands each refreshed person's profile to the one-person write" "in-process"`, `apiDirectorySync -> entra "Users delta and the user with its manager" "Microsoft Graph"`, `apiDirectorySync -> oidcIdp "Okta users and mirrored group members" "HTTPS"`, `apiDirectorySync -> googleWorkspace "Directory users.list and users.get" "HTTPS"`.
- **Changelog fragment:** one `### Changed` bullet: **Directory sync reads each identity provider once and says plainly when a permission is missing.** Group sync writes the profile it already reads; the company-wide pass runs on the Group Source's own clients, so Google works keyless; the Sync tab, the Directory banner, the group-source pages, `agnes admin directory sync status` and `admin_directory_sync_status` name the permission, where to grant it and what is missing without it. Link `/documentation/admin-directory`.

- [ ] **Step 1: Write the docs** as listed.

- [ ] **Step 2: Regenerate C4**

Run: `PYTHONPATH=$PWD $V/bin/python scripts/c4.py generate`
Expected: `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md` updated, no error.

- [ ] **Step 3: Run the checks**

Run: `PYTHONPATH=$PWD $V/bin/python scripts/verify_syncmap.py && $PYTEST tests/test_changelog_integrity.py tests/test_documentation_api_triple_surface.py tests/test_c4_model.py`
Expected: verify_syncmap prints no error (warnings read and resolved or explained in the PR); tests PASS.

- [ ] **Step 4: Commit**

```bash
git add app/user_docs/admin-directory.md docs/auth-group-sources.md docs/CONFIGURATION.md docs/api-reference.md GLOSSARY.md docs/c4/l3/api/components.dsl docs/c4/l3/api/relationships.dsl docs/c4/MODEL.md docs/c4/DIAGRAMS.md changelog.d/teag-1705-w11b-one-directory-sync.md
git commit -m "Docs: one directory sync and how to grant each missing permission"
```

---

## Before the PR

- [ ] Run everything this diff touches once more: `$PYTEST tests/db_pg/test_directory_one_sync_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_entra_group_source_pg.py tests/db_pg/test_google_group_resync_pg.py tests/db_pg/test_people_api_pg.py tests/test_cli_admin_directory.py tests/test_okta_client.py`, the web checks of Task 8, and `scripts/verify_syncmap.py`. CI runs the full suite on the draft PR.
- [ ] The PR description states: the per-person write sits at the end of each source's `_apply` (only `_fetch_and_apply` calls it, so sign-in never reads a profile); why a schema change was needed (the existing error columns are the pass clock); the Okta group-mode fallback listing; that the groups part carries no provider words.
