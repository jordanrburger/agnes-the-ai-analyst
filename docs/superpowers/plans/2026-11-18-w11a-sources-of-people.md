# W11a: Sources of People Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin chooses a main source of people (an import, API/job import or SCIM source); with one set, only explicit sources put people in the directory and decide their departure, Okta, Google and Microsoft only pair and fill empty fields, and every surface (REST, CLI, MCP, web, docs) shows it.

**Architecture:** The main flag, the field list "held even when empty" and the rank of every source (providers included) live on `org_sources` rows; a removed import or SCIM row is kept with `removed_at` until the grace period ends. Field values (`src/directory/derive.py`), listing (`resolve()`), departure (new `src/directory/departure.py`) and primary email (`pairing.source_order`) read those rows; a new `src/directory/main_source.py` computes the preview and its `plan_id`, and `src/directory/review.py` the two new Review lists. Pairing does not change.

**Tech Stack:** Python 3, FastAPI, SQLAlchemy Core on Postgres, Alembic, Typer CLI, MCP foundation tools, React + TanStack Query in `web/`.

**Spec:** `docs/superpowers/specs/2026-11-18-directory-sync-in-group-sync-design.md` — this plan covers "The agreed model", goal 1, the anti-goal "Choosing a main source loses data", and "W11a: sources of people" with its "Call made after the builder check" notes. W11b (one sync, missing-permission reports) is planned separately; do not touch `app/auth/group_sources/**` or the directory sweep clients.

## Global Constraints

- Work in this checkout (`.worktrees/w11-one-sync`, branch `zdeneksrotyr-teag-1705-w11-one-sync`, stacked on W10). Stage explicit paths, never `git add -A`. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No comments, `TODO`s or commented-out code on added or changed lines (CLAUDE.md rule 2); the why goes in the PR description.
- One changelog fragment `changelog.d/teag-1705-w11a-sources-of-people.md`; never edit `CHANGELOG.md` (rule 3).
- Schema changes only as one Alembic revision chained to `migrations/HEAD` with an exact `downgrade()`, an empty `migrations/shipped/<revision id>` marker, `migrations/HEAD` updated, and the SQLAlchemy models in `src/models/directory.py` updated (rule 4). If `migrations/HEAD` is no longer `0601_directory_changes` when you start, create the revision on the current head and run `scripts/dev/renumber_migration.py`.
- Every new route: `require_admin` plus `require_directory` and `require_people`, a `CATALOG` action and a posture entry in `src/audit_posture.py` (rule 7).
- REST × CLI × MCP × docs change together (rule 8). Setting the main source is not an MCP tool; the exemption is written in the MCP preview tool's docstring and in `docs/api-reference.md`.
- Tests are basic coverage of each new rule (rule 13). API tests use `build_seeded_client` (as the directory tests do) and the smoke test uses `seeded_app_both`.
- Domain words from `GLOSSARY.md` (rule 17): "Main source", "Only in Okta" (shown with the provider's name: "Only in Okta", "Only in Google Workspace", "Only in Microsoft Entra ID"), "Fields held even when empty", "Admin edit", "Source order", "Departure".
- No new rollout switch and no new `instance.yaml` key or env var: everything sits behind `features.people` and the directory switch (spec, non-goals). The main flag is state of the source row, changed only through the audited preview-and-confirm action.
- `directory.sources.<provider>.rank` is dropped from `src/directory/sync.py`, `app/api/admin.py`, `app/api/server_config_layout.py` and the docs; no value is carried over (spec: "the stack is unreleased").
- Defaults (spec settings table): main source none; source order = order of adding; fields held even when empty: none; grace period 30 days (`departure_grace_days()`); mass-removal guard 20% per import (unchanged).
- `held_empty` is a subset of `unit`, `manager_email`, `title`, `name`. A main source is a source of kind `import` or `scim`.
- Audit action names verbatim from the spec: `directory.main_source_set`, `directory.source_held_empty`, `directory.review_include`, `directory.review_ignore`.
- Postgres-only: no DuckDB sibling; repositories reached through `directory_repo()`, `directory_hr_repo()`, `directory_imports_repo()` outside tests.
- Verification on this machine: `V=/private/tmp/claude-501/-Users-zdeneksrotyr-Sources-VsCode-component-factory-tmp-oss--claude-worktrees-agnes-audio-playback-e17159/ee933106-ab12-4e39-9a94-f3d330a666c4/scratchpad/venv`. Python tests: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest <paths> -n 4 -q -p no:cacheprovider`. Lint: `$V/bin/ruff check <files>` and `$V/bin/ruff format --check <files>`. Sync map: `PYTHONPATH=$PWD $V/bin/python scripts/verify_syncmap.py`. Never run the full suite (the disk is nearly full); run only the paths each task names.

## Review Focus

1. **Removing the main source** (an import removal plan applied, or a SCIM source deleted) must clear the flag in the same transaction and re-derive everyone, so people held only by providers are listed again at once. Test: `test_removing_the_main_source_lists_provider_only_people_again` (Task 5).
2. **A person who comes back in the next import inside the grace period** must be active again with `removed_at` and `departed_at` cleared, not stay departed. Test: part of `test_an_import_removal_keeps_the_row_departs_the_person_and_a_return_restores_them` (Task 4).
3. **An unchanged main import** is a `no_change` plan that writes no rows, so the rename the preview promised would never happen. A no-change apply of the main source must still apply its pending alias renames. Test: `test_an_unchanged_main_import_still_renames_the_people_it_pairs_by_alias` (Task 5).
4. **An ignored person** must return to "Only in Okta" only when a provider reports different content, not on every listing that only bumps `reported_at`. Test: `test_an_ignored_person_returns_only_when_a_provider_reports_a_change` (Task 6).
5. **Switching the main source on or off** must not flood the Changes feed with "joined"/"moved" entries for hundreds of people, and must write exactly one `directory.main_source_set` audit row. Tests: the `directory_changes` count assertion in `test_choosing_a_main_source_hides_provider_only_people_and_switching_it_off_restores_them_unchanged` (Task 5) and the audit count in `test_the_main_source_is_previewed_then_set_and_review_actions_work_over_rest` (Task 7).

## Calls this plan makes where the spec is silent

- Without a main source, a present import row counts as a holder that has not left (the spec's "every source that knows the person agrees"); today's SQL ignores import rows.
- A removed row keeps giving field values, after the present rows, until the grace period ends, so a departed person keeps their card during the grace period; it is purged on that source's next write, the next sweep or a main-source change.
- Removing a whole source (not one person) still deletes its rows at once; only per-person import and SCIM removals keep a `removed_at` row.
- The two Review lists are new `GET` routes next to `/unmatched` and `/departed`; their actions are fields of the existing `PATCH /people/{person}` and `DELETE /people/{person}/edits/{field}`.
- The review dismissal is an admin-edit field `ignored` holding a fingerprint of the provider rows; "mark as left" sets `left_at` inside the `included` edit and is audited as `directory.review_left`.
- Confirming a main source moves it to rank 1 among imports and SCIM; the Admin edits row stays above it in the list, as it wins every field.
- Fields held even when empty apply to provider rows too; with no panel for imports and providers, the setting is a row-menu dialog for every kind.
- The preview's `plan_id` is a hash of what it would change, with no stored plan; any change before confirming makes it stale.

---

### Task 1: Schema for main source, held fields, provider ranks, removed rows and review edits

**Files:**
- Create: `migrations/versions/0617_directory_main_source.py`
- Create: `migrations/shipped/0617_directory_main_source` (empty)
- Modify: `migrations/HEAD`
- Modify: `src/models/directory.py` (`OrgSource`, `DirectorySourceRow`, `DirectoryAdminEdit`)
- Test: `tests/db_pg/test_alembic_0588_directory_main_source_roundtrip.py`

**Interfaces:**
- Produces: `org_sources.main boolean NOT NULL DEFAULT false` (unique partial index `uq_org_sources_main ON org_sources (main) WHERE main`, check `ck_org_sources_main_kind CHECK (NOT main OR kind IN ('import','scim'))`); `org_sources.held_empty text[] NOT NULL DEFAULT '{}'` (check `ck_org_sources_held_empty CHECK (held_empty <@ ARRAY['unit','manager_email','title','name']::text[])`); `rank` filled for `kind = 'sync'` rows; `directory_source_rows.removed_at timestamptz` (partial index `ix_directory_source_rows_removed ON directory_source_rows (source, removed_at) WHERE removed_at IS NOT NULL`); `ck_directory_admin_edits_field` widened to `('unit','manager_email','title','name','hidden','included','ignored')`.

- [ ] **Step 1: Write the failing roundtrip test**

Mirror `tests/db_pg/test_alembic_0583_directory_source_kinds_roundtrip.py` (`_cfg`, `command.upgrade/downgrade`), `_PREV = "0601_directory_changes"`, `_THIS = "0617_directory_main_source"`.

```python
def test_main_source_held_fields_removed_rows_and_admin_holds_leave_on_a_downgrade_and_come_back_on_the_upgrade(pg_engine):
    # at _PREV: org_sources hr (import, rank 1), lms (import, rank 2), sync:okta and sync:entra (kind sync, rank NULL);
    # person p1 with an email identity and a source row in hr
    # upgrade _THIS:
    assert ranks_of_sync_rows == {"sync:entra": 1, "sync:okta": 2}
    # UPDATE hr SET main = true, held_empty = '{title}'; mark p1's hr row removed_at = now();
    # INSERT directory_admin_edits (p1, 'included', '{"left_at": null}'); UPDATE sync:okta rank = 1, sync:entra rank = 2
    with pytest.raises(sa.exc.IntegrityError): set lms main = true          # one main source
    with pytest.raises(sa.exc.IntegrityError): set lms held_empty = '{salary}'
    with pytest.raises(sa.exc.IntegrityError): set sync:okta main = true      # kind not eligible
    # downgrade _PREV:
    assert "main" not in columns("org_sources") and "removed_at" not in columns("directory_source_rows")
    assert scalar("SELECT count(*) FROM directory_admin_edits WHERE person_id = 'p1'") == 0
    assert scalar("SELECT count(*) FROM directory_source_rows WHERE person_id = 'p1'") == 0
    # upgrade _THIS again:
    assert row("hr") main is True and held_empty == ["title"]
    assert p1's hr row removed_at is not None and p1's 'included' edit value == {"left_at": None}
    assert rank("sync:okta") == 1
```

- [ ] **Step 2: Run it to verify it fails**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_alembic_0588_directory_main_source_roundtrip.py -q -p no:cacheprovider`
Expected: FAIL, `Can't locate revision identified by '0617_directory_main_source'`.

- [ ] **Step 3: Write `migrations/versions/0617_directory_main_source.py`**

`revision = "0617_directory_main_source"`, `down_revision = "0616_directory_changes"`. Upgrade: the columns, index and checks above; backfill `UPDATE org_sources SET rank = n` for `kind = 'sync'` with `row_number() OVER (ORDER BY array_position(ARRAY['sync:entra','sync:okta','sync:google'], source), source)`; then restore from `directory_downgrade_stash` (create it with the same `CREATE TABLE IF NOT EXISTS` as `ENSURE_STASH` in `0597_directory_source_kinds.py`) the stash fields `w11a_main` (key source), `w11a_held_empty` (key source, value array), `w11a_sync_rank` (key source), `w11a_removed_row` (key `source|person_id`, value `to_jsonb(row)`, re-inserted with `ON CONFLICT (source, person_id) DO UPDATE SET removed_at = EXCLUDED.removed_at`) and `w11a_edit` (key `person_id|field`), then delete those stash rows. Downgrade, in order: stash all five kinds, delete `directory_admin_edits` with field `included`/`ignored`, restore the old field check, delete source rows with `removed_at IS NOT NULL`, drop the index and the column, set `rank = NULL` for `kind = 'sync'`, drop the two checks, the index and the two `org_sources` columns. Write `migrations/HEAD` = `0617_directory_main_source` and the empty marker. Mirror every object in `src/models/directory.py` (`OrgSource.main`, `OrgSource.held_empty: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))`, the index and checks in `__table_args__`; `DirectorySourceRow.removed_at`; the widened check on `DirectoryAdminEdit`).

- [ ] **Step 4: Run the migration tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_alembic_0588_directory_main_source_roundtrip.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_roundtrip.py tests/test_db_schema_version_frozen.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add migrations/versions/0617_directory_main_source.py migrations/shipped/0617_directory_main_source migrations/HEAD src/models/directory.py tests/db_pg/test_alembic_0588_directory_main_source_roundtrip.py
git commit -m "W11a: schema for the main source, held fields, provider ranks and removed rows"
```

---

### Task 2: One source order for every kind; providers ranked on their row

**Files:**
- Modify: `src/directory/sync.py` (`SourceSettings`, `source_settings`)
- Modify: `src/directory/derive.py` (`sync_rank` removed, `load_contributions`)
- Modify: `src/directory/pairing.py` (`source_order`)
- Modify: `src/repositories/directory_pg.py` (`_SOURCE_COLUMNS`, `_ensure_sync_source`, `_ranked_providers`, `_renumber_providers`, `set_source_rank`, `list_sources`, `sources_with_counts`)
- Modify: `app/api/admin.py:1009-1026` (`_validate_directory_sources`)
- Modify: `app/api/server_config_layout.py:4308-4315` (`directory.sources` help)
- Modify: `tests/db_pg/test_directory_sweep_pg.py:408` (refused list)
- Create: `tests/db_pg/test_directory_sources_of_people_pg.py`

**Interfaces:**
- Consumes: Task 1 columns.
- Produces: `SourceSettings` without `rank`; `source_order(conn: sa.Connection, source: str) -> tuple[int, int, int, int, int, str]` = `(0 if main else 1, 1 if kind == "sync" else 0, 0 if rank is not None else 1, rank or 0, SYNC_SOURCES index or len, source)` read from `org_sources`; `_SOURCE_ORDER_SQL = "main DESC, (kind = 'sync'), rank NULLS LAST, source"` used by `list_sources` and `sources_with_counts`; `_SOURCE_COLUMNS` gains `main, held_empty`; `_ranked_providers(conn) -> list[str]`, `_renumber_providers(conn, ordered: list[str]) -> None`; `DirectoryPgRepository.set_source_rank(source: str, rank: int) -> bool` also moves `sync:entra|okta|google` among providers, creating its `org_sources` row with `_ensure_sync_source` first. `_ensure_sync_source` inserts `rank = COALESCE((SELECT max(rank) FROM org_sources WHERE kind = 'sync'), 0) + 1`. Sync contributions carry `source_rank` from `org_sources.rank`.

- [ ] **Step 1: Write the failing tests**

In the new `tests/db_pg/test_directory_sources_of_people_pg.py` (`pytestmark = pytest.mark.pg_only`, fixture `repo(pg_engine_at_head) -> DirectoryPgRepository`, helpers `_import(repo, source, rows)` and `_person(repo, email)` copied from `tests/db_pg/test_directory_source_rows_pg.py`, plus `_listed(repo, source, *users)` calling `repo.apply_listed(source, list(users))`):

```python
def test_providers_are_ranked_on_their_source_row_and_always_fill_after_imports(repo):
    _listed(repo, "sync:entra", ListedUser(external_id="e1", email="ada@x.com", title="Entra Title"))
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", title="Okta Title"))
    assert repo.get("ada@x.com")["title"] == "Entra Title"
    assert repo.set_source_rank("sync:okta", 1) is True
    assert repo.get("ada@x.com")["title"] == "Okta Title"
    assert [(s["source"], s["rank"]) for s in repo.list_sources() if s["kind"] == "sync"] == [("sync:okta", 1), ("sync:entra", 2)]
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Hr Title"}])
    assert repo.get("ada@x.com")["title"] == "Hr Title"
    assert [s["source"] for s in repo.list_sources()][-2:] == ["sync:okta", "sync:entra"]
    assert repo.set_source_rank("sync:google", 1) is True
    assert repo.set_source_rank("sync:ldap", 1) is False
```

In `tests/db_pg/test_directory_sweep_pg.py::test_a_base_url_with_a_path_prefix_works_and_a_bad_one_is_refused_at_save_time` add `{"okta": {"rank": 1}}` to `refused`.

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_sweep_pg.py::test_a_base_url_with_a_path_prefix_works_and_a_bad_one_is_refused_at_save_time -n 4 -q -p no:cacheprovider`
Expected: FAIL (`set_source_rank("sync:okta", 1)` returns `False`; `rank` still accepted).

- [ ] **Step 3: Implement**

Drop `rank` from `SourceSettings` and `source_settings()`; delete `derive.sync_rank`; in `load_contributions` read the sync rows with `LEFT JOIN org_sources o ON o.source = r.source` selecting `o.rank AS source_rank` (keep `sync_precedence`). Rewrite `source_order` as above. In `_validate_directory_sources` drop `"rank"` from the allowed keys, its message (`use kind, base_url, login_url or interval_minutes`) and its check. Help text of `directory.sources`: "Per provider (entra, okta or google): the web address of its API when it is not the public one and minutes between sweeps (60, or 360 for Google). Leave empty to use the defaults. Their order is set in Directory → Sources."

- [ ] **Step 4: Run the tests and the touched directory tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_directory_source_rows_pg.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/directory/sync.py src/directory/derive.py src/directory/pairing.py src/repositories/directory_pg.py app/api/admin.py app/api/server_config_layout.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_directory_sources_of_people_pg.py
git commit -m "W11a: rank every source on its row; providers fill after imports"
```

---

### Task 3: Field values — an empty field moves on, unless the source holds it even when empty

**Files:**
- Modify: `src/directory/derive.py` (`_pick`, `load_contributions`)
- Modify: `src/repositories/directory_pg.py` (new `set_source_held_empty`)
- Modify: `tests/db_pg/test_directory_source_rows_pg.py:51-64`
- Test: `tests/db_pg/test_directory_sources_of_people_pg.py`

**Interfaces:**
- Consumes: Task 2 ordering and `source_rank`.
- Produces: import contributions `{"source", "fields", "present_fields", "held_empty": frozenset[str]}` ordered `o.main DESC, o.rank NULLS LAST, r.source`; sync contributions carry `"held_empty"`; `DirectoryPgRepository.set_source_held_empty(source: str, fields: Sequence[str]) -> bool` (False when no `org_sources` row; ensures a `sync:*` row first; raises `ValueError` for a field outside `SYNC_FIELDS`; re-derives every person the source holds in source rows or sync rows, under `_lock_all`).

`_pick(contribution, name, edits)` decides, in this order: the admin edit; then each import row in order that lists `name` in `present_fields` — a non-empty value wins, an empty value stops there (origin that source) only when `name` is in its `held_empty`, otherwise the search moves on; then each sync row in `sync_precedence` order the same way (a stale row never holds an empty field); otherwise empty columns with origin `None`.

- [ ] **Step 1: Write the failing test and rewrite the old one**

```python
def test_an_empty_value_moves_on_to_the_next_source_unless_that_source_holds_it_even_when_empty(repo):
    _import(repo, "lms", [{"email": "alice@x.com", "title": None}])
    _import(repo, "hr", [{"email": "alice@x.com", "title": "Hr Title", "unit": "Sales"}])
    held = repo.get("alice@x.com")
    assert (held["source"], held["title"], held["filled_from"]) == ("lms", "Hr Title", {"title": "hr", "unit": "hr"})
    assert repo.set_source_held_empty("lms", ["title"]) is True
    assert (repo.get("alice@x.com")["title"], repo.get("alice@x.com")["unit"]) == (None, "Sales")
    repo.set_admin_edits(_person(repo, "alice@x.com"), {"title": "Lead"}, set_by="adm1")
    assert repo.get("alice@x.com")["title"] == "Lead"
    assert [s["held_empty"] for s in repo.list_sources() if s["source"] == "lms"] == [["title"]]
    assert repo.set_source_held_empty("nope", ["title"]) is False
```

Rename `test_an_empty_value_in_a_present_column_clears_the_field_for_later_sources` to `test_an_empty_value_in_a_present_column_moves_on_to_later_sources` and change its assertions to: alice `(title, unit) == ("Hr Title", "Sales")`; dana `(source, title, filled_from) == ("hr", None, None)`; the difference item `("dana@x.com", "title", None, None)`.

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_source_rows_pg.py -n 4 -q -p no:cacheprovider`
Expected: FAIL (`title` is `None` for alice; `set_source_held_empty` missing).

- [ ] **Step 3: Implement `_pick`, the contribution columns and `set_source_held_empty`**

- [ ] **Step 4: Run the tests again plus the derive callers**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_source_rows_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_directory_import_plans_pg.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/directory/derive.py src/repositories/directory_pg.py tests/db_pg/test_directory_source_rows_pg.py tests/db_pg/test_directory_sources_of_people_pg.py
git commit -m "W11a: an empty field moves on unless the source holds it even when empty"
```

---

### Task 4: Departure — removed rows stay until the grace period ends; the deciding holder decides

**Files:**
- Create: `src/directory/departure.py`
- Modify: `src/directory/pairing.py` (`recompute_departure`, `may_set_primary_email`)
- Modify: `src/directory/derive.py` (`load_contributions`: removed rows after present ones)
- Modify: `src/directory/hr_pairing.py` (`write_source_row` upsert sets `removed_at = NULL`)
- Modify: `src/repositories/directory_pg.py` (`write_source_rows`, `drop_source`, `_write_import_counts`, `sources_with_counts`, `source_emails`, `finish_sweep`, `departed`)
- Modify: `src/repositories/directory_hr_pg.py` (`_apply_chunk`, `scim_remove`)
- Modify: `src/repositories/directory_imports_pg.py` (`_source_rows`, `held_elsewhere`, `unmatched_emails`, `_restore_meta`)
- Test: `tests/db_pg/test_directory_sources_of_people_pg.py`, `tests/db_pg/test_directory_scim_pg.py`

**Interfaces:**
- Produces in `src/directory/departure.py`:
  - `@dataclass(frozen=True) class Holding: source: str; kind: str; main: bool; rank: int | None; gone: bool; removed: bool = False` — `kind` is `"import"`, `"scim"`, `"admin"` (an `included` admin edit, Task 6) or `"sync"`.
  - `ADMIN_HOLD = "admin"`
  - `holding_order(h: Holding) -> tuple[int, int, int, int, str]` = `(0 if h.main else 1, 1 if h.kind == "admin" else 0, 0 if h.rank is not None else 1, h.rank or 0, h.source)`.
  - `deciding_holder(holdings: Sequence[Holding]) -> Holding | None` — the first non-sync, non-removed holding by `holding_order`.
  - `decide(holdings: Sequence[Holding], *, main_set: bool) -> Literal["active", "departed"] | None` (algorithm below).
  - `current_main(conn: sa.Connection) -> str | None`
  - `load_holdings(conn: sa.Connection, person_ids: Iterable[str] | None = None) -> dict[str, list[Holding]]` — source rows (`gone = removed_at IS NOT NULL OR employment_status = 'terminated'`, `removed = removed_at IS NOT NULL`, kind/main/rank from `org_sources`), `included` admin edits (`gone = value ->> 'left_at' IS NOT NULL`), sync rows (`gone = is_departure(source, account_status)`).
  - `purge_expired_removals(conn: sa.Connection, source: str | None = None) -> set[str]` — deletes source rows with `removed_at + make_interval(days => departure_grace_days()) <= now()` (optionally of one source) and returns their person ids.
- Changed: `recompute_departure(conn, person_ids: set[str]) -> dict[str, str]` keeps its signature, decides with `decide(load_holdings(...), main_set=current_main(conn) is not None)`, writes only people whose decision is not `None` and differs, clears `departed_at` on `active`, and records `left` with `source` = the first non-sync holding by `holding_order` (removed or not), or `"directory_sync"` when there is none.
- Changed: `departed()` items gain `sources: list[{"source": str, "state": "removed" | "terminated" | "left"}]`.

`decide` without a main source: `None` when there are no holdings, else `"departed"` only when every holding is gone (a present import row is a holding that is not gone). With a main source: the deciding holder's `gone` decides; with no deciding holder but some removed non-sync holding, `"departed"`; with only sync holdings, `None` (provider status never departs a person).

Removal path: in `write_source_rows` a replace or delete removal becomes `UPDATE directory_source_rows SET removed_at = COALESCE(removed_at, now())`, the upsert's `ON CONFLICT` sets `removed_at = NULL`, `held` reads only `removed_at IS NULL` rows, and the affected people get `purge_expired_removals(conn, source)`, `recompute_departure` and `derive`. `scim_remove` marks the row removed instead of deleting it (it still deletes the SCIM identity and the `directory_scim_resources` row). Whole-source removal (`drop_source`, `DirectoryHrPgRepository.remove_source`) still deletes the rows and now calls `recompute_departure` for the affected people. Every reader that means "who the source holds now" adds `removed_at IS NULL`: `_write_import_counts`, `sources_with_counts`, `source_emails`, `may_set_primary_email`, `_source_rows`, `held_elsewhere`, `unmatched_emails`. `load_contributions` keeps removed rows, ordered after the present ones, so a departed person keeps their card until the grace period ends. `finish_sweep` also calls `purge_expired_removals(conn)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_an_import_removal_keeps_the_row_departs_the_person_and_a_return_restores_them(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Eng"}, {"email": "bob@x.com"}])
    _import(repo, "hr", [{"email": "bob@x.com"}])
    assert scalar("SELECT removed_at IS NOT NULL FROM directory_source_rows WHERE email = 'ada@x.com'") is True
    assert (status("ada@x.com"), departed_at("ada@x.com") is not None) == ("departed", True)
    assert repo.get("ada@x.com")["title"] == "Eng"
    assert repo.source_emails("hr") == ["bob@x.com"]
    items, _ = repo.departed(10)
    assert [(i["email"], i["sources"]) for i in items] == [("ada@x.com", [{"source": "hr", "state": "removed"}])]
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Eng"}, {"email": "bob@x.com"}])
    assert (status("ada@x.com"), departed_at("ada@x.com")) == ("active", None)
    _import(repo, "hr", [{"email": "bob@x.com"}])
    execute("UPDATE directory_source_rows SET removed_at = now() - interval '31 days' WHERE email = 'ada@x.com'")
    execute("UPDATE directory_people SET departed_at = now() - interval '31 days' WHERE primary_email = 'ada@x.com'")
    _import(repo, "hr", [{"email": "bob@x.com"}, {"email": "cy@x.com"}])
    assert scalar("SELECT count(*) FROM directory_source_rows WHERE email = 'ada@x.com'") == 0
    assert repo.get("ada@x.com") is None


def test_with_two_holders_the_person_leaves_only_once_both_drop_them(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}, {"email": "zed@x.com"}])
    _import(repo, "contractors", [{"email": "ada@x.com"}, {"email": "zed@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", account_status="disabled"))
    assert status("ada@x.com") == "active"
    _import(repo, "hr", [{"email": "zed@x.com"}])
    assert status("ada@x.com") == "active"
    _import(repo, "contractors", [{"email": "zed@x.com"}])
    assert status("ada@x.com") == "departed"
```

(`status`, `departed_at`, `scalar`, `execute` and `_identities(person_id) -> list[tuple[str, str]]` (the person's `(kind, value)` identities, sorted) are small helpers over `pg_engine_at_head` in the test module.)

In `tests/db_pg/test_directory_scim_pg.py`:

```python
def test_a_scim_delete_keeps_the_row_until_the_grace_period_and_departs_the_person(scim):
    # add source, create 2 users with the driver, delete one
    assert scim.scalar("SELECT count(*) FROM directory_source_rows WHERE source = 'entra-scim' AND removed_at IS NOT NULL") == 1
    assert status of the deleted person == "departed"
    assert scim.call("GET", f"/Users/{deleted_id}").status_code == 404
```

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_scim_pg.py -n 4 -q -p no:cacheprovider`
Expected: FAIL (the removed row is deleted; `ada` stays `active` or vanishes).

- [ ] **Step 3: Implement `departure.py`, the new `recompute_departure` and the removal path**

- [ ] **Step 4: Run the directory tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_scim_pg.py tests/db_pg/test_directory_source_rows_pg.py tests/db_pg/test_directory_import_plans_pg.py tests/db_pg/test_directory_sweep_pg.py tests/db_pg/test_directory_api_pg.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/directory/departure.py src/directory/pairing.py src/directory/derive.py src/directory/hr_pairing.py src/repositories/directory_pg.py src/repositories/directory_hr_pg.py src/repositories/directory_imports_pg.py tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_scim_pg.py
git commit -m "W11a: a removed import or SCIM row stays until the grace period; the deciding holder decides"
```

---

### Task 5: The main source — who is listed, primary email, preview and confirm

**Files:**
- Create: `src/directory/main_source.py`
- Modify: `src/directory/derive.py` (`Contribution.main_set`, `resolve`, `load_contributions`, `derive(..., log_changes=True)`)
- Modify: `src/repositories/directory_pg.py` (`main_source`, `main_source_plan`, `set_main_source`, `_rederive_everyone`, `set_source_rank`, `drop_source`, `write_source_rows`)
- Modify: `src/repositories/directory_hr_pg.py` (`remove_source`)
- Modify: `src/repositories/directory_imports_pg.py` (`held_elsewhere`, `apply` no-change branch)
- Test: `tests/db_pg/test_directory_sources_of_people_pg.py`, `tests/db_pg/test_directory_import_plans_pg.py`

**Interfaces:**
- Consumes: `departure.decide`, `current_main`, `load_holdings`, `Holding` (Task 4); `rename_email`, `primary_email`, `email_holders`, `people_referring_to` (pairing.py).
- Produces in `src/directory/main_source.py`:
  - `MAIN_KINDS = ("import", "scim")`, `SAMPLE = 20`
  - `class MainSourceError(Exception): def __init__(self, code: str, message: str, status: int)` with codes `directory_source_not_found` (404), `main_source_not_eligible` (422), `main_source_plan_stale` (409), `directory_source_main_pinned` (409).
  - `plan_main_source(conn: sa.Connection, target: str | None) -> dict[str, Any]` → `{"source", "current", "plan_id", "leaving", "edited_leaving", "returning", "departures", "primary_emails"}`, each group `{"count": int, "sample": list[dict]}` (at most `SAMPLE`, sorted by email). People: `{"person_id", "email", "name"}`; departures add `"before"`, `"after"`; primary emails add `"new_email"`.
  - `provider_only_people(conn: sa.Connection) -> list[dict[str, Any]]` — people with sync rows, no source row (present or removed), no `included` or `hidden` edit; each with `"edited": bool` (has a value edit).
  - `apply_main_renames(conn: sa.Connection, source: str) -> set[str]` — for each present row of the main import whose email is an alias of its person (`lower(r.email) <> lower(p.primary_email)`), and whose person's current primary is not itself a row of the same source, `rename_email` and return the person plus `people_referring_to(old)`.
- Produces on `DirectoryPgRepository`: `main_source() -> dict[str, Any] | None` (`{"source", "kind"}`), `main_source_plan(target: str | None) -> dict[str, Any]`, `set_main_source(target: str | None, *, plan_id: str) -> dict[str, Any]` (`{"source", "previous", "leaving", "returning", "departures", "primary_emails"}` as counts).
- Changed: `derive(conn, person_ids, *, locked=False, log_changes=True)`; `Contribution` gains `main_set: bool = False`; `set_source_rank` raises `MainSourceError("directory_source_main_pinned", ...)` for the main source and never moves another source above it.

Rules:
- `resolve()` returns `None` when `main_set` and the person has sync rows but no source row and no `included` edit (Task 6 adds that field; until then only source rows count). A plain value edit does not keep them listed.
- `plan_main_source`: `leaving`/`edited_leaving` = `provider_only_people` split by `edited` when the target is set and the current is not; `returning` = the same people when the target is `None` and a current exists; `departures` = people whose effective status (`decide(...) or status now`) differs between the holdings as they are and the holdings rebased so only `target` is `main` (`dataclasses.replace(h, main=h.source == target)`); `primary_emails` = for an import target the present rows whose email differs from the person's primary and no other person holds it, for a SCIM target the `directory_scim_resources` rows whose `src.directory.scim.primary_email(raw)` differs. `plan_id` = sha256 of the sorted JSON of `source`, `current` and each group's person ids (departures with `after`, primary emails with `new_email`). Same target as current: every group empty.
- `set_main_source` in one transaction under `_lock_all`: recompute the plan and raise `main_source_plan_stale` when `plan_id` differs; `UPDATE org_sources SET main = (source = :t)`; when a target is set, renumber imports and SCIM with the target first (`_renumber_imports(conn, [target, *others])`); `_rederive_everyone(conn, log_changes=False)` = `purge_expired_removals(conn)`, then `recompute_departure` and `derive(..., locked=True, log_changes=False)` over every `directory_people.id` in chunks of 1000. Confirming renames nobody.
- `may_set_primary_email` already puts the main source first through `source_order` (Task 2); `write_source_rows` calls `apply_main_renames` when the source is the main one, and `DirectoryImportsPgRepository.apply` calls it in the `no_change` branch when the source is the main one.
- `held_elsewhere` ignores sync rows while a main source exists, so an import plan counts provider-held people as leaving.
- `drop_source` and `DirectoryHrPgRepository.remove_source` read the flag before deleting; when the removed source was the main one, they run `_rederive_everyone(conn, log_changes=False)` in the same transaction and return `"was_main": True`.

- [ ] **Step 1: Write the failing tests**

```python
def _set_main(repo, source):
    return repo.set_main_source(source, plan_id=repo.main_source_plan(source)["plan_id"])


def test_choosing_a_main_source_hides_provider_only_people_and_switching_it_off_restores_them_unchanged(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Hr Title"}])
    _listed(repo, "sync:okta",
            ListedUser(external_id="o1", email="ada@x.com", title="Okta"),
            ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob", aliases=("robert@x.com",)))
    bob = _person(repo, "bob@x.com")
    identities = _identities(bob)
    changes = scalar("SELECT count(*) FROM directory_changes")
    plan = repo.main_source_plan("hr")
    assert (plan["leaving"]["count"], plan["returning"]["count"], plan["departures"]["count"]) == (1, 0, 0)
    assert [p["email"] for p in plan["leaving"]["sample"]] == ["bob@x.com"]
    assert repo.set_main_source("hr", plan_id=plan["plan_id"])["source"] == "hr"
    assert repo.main_source() == {"source": "hr", "kind": "import"}
    assert repo.get("bob@x.com") is None and repo.get("ada@x.com")["title"] == "Hr Title"
    assert _identities(bob) == identities and repo.resolve_person("robert@x.com")["id"] == bob
    off = repo.main_source_plan(None)
    assert off["returning"]["count"] == 1
    repo.set_main_source(None, plan_id=off["plan_id"])
    assert repo.get("bob@x.com")["title"] == "Okta Bob"
    assert scalar("SELECT count(*) FROM directory_changes") == changes


def test_a_stale_plan_an_ineligible_source_and_a_move_above_the_main_source_are_refused(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}]); _import(repo, "lms", [{"email": "ada@x.com"}])
    plan = repo.main_source_plan("lms")
    _listed(repo, "sync:okta", ListedUser(external_id="o3", email="cy@x.com"))
    with pytest.raises(MainSourceError) as stale: repo.set_main_source("lms", plan_id=plan["plan_id"])
    assert stale.value.code == "main_source_plan_stale" and repo.main_source() is None
    with pytest.raises(MainSourceError) as kind: repo.main_source_plan("sync:okta")
    assert kind.value.code == "main_source_not_eligible"
    with pytest.raises(MainSourceError) as missing: repo.main_source_plan("nope")
    assert missing.value.code == "directory_source_not_found"
    _set_main(repo, "lms")
    assert [s["source"] for s in repo.list_sources() if s["kind"] == "import"] == ["lms", "hr"]
    with pytest.raises(MainSourceError) as pinned: repo.set_source_rank("lms", 2)
    assert pinned.value.code == "directory_source_main_pinned"
    assert repo.set_source_rank("hr", 1) is True
    assert [s["source"] for s in repo.list_sources() if s["kind"] == "import"] == ["lms", "hr"]


def test_with_a_main_source_provider_status_never_departs_a_person_it_holds(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}]); _set_main(repo, "hr")
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", account_status="deleted"))
    assert status("ada@x.com") == "active"
    _import(repo, "hr", [{"email": "zed@x.com"}])
    assert status("ada@x.com") == "departed"


def test_the_main_source_renames_a_person_it_pairs_by_alias_on_its_next_write_and_never_at_once(repo):
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", aliases=("ada.l@x.com",)))
    _import(repo, "hr", [{"email": "ada.l@x.com", "title": "Eng"}])
    ada = _person(repo, "ada@x.com")
    plan = repo.main_source_plan("hr")
    assert plan["primary_emails"]["sample"] == [{"person_id": ada, "email": "ada@x.com", "name": None, "new_email": "ada.l@x.com"}]
    repo.set_main_source("hr", plan_id=plan["plan_id"])
    assert repo.resolve_person(ada)["primary_email"] == "ada@x.com"
    _import(repo, "hr", [{"email": "ada.l@x.com", "title": "Eng"}])
    assert repo.resolve_person(ada)["primary_email"] == "ada.l@x.com" and "ada@x.com" in repo.aliases(ada)
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada.okta@x.com"))
    assert repo.resolve_person(ada)["primary_email"] == "ada.l@x.com" and "ada.okta@x.com" in repo.aliases(ada)


def test_removing_the_main_source_lists_provider_only_people_again(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    _set_main(repo, "hr")
    assert repo.get("bob@x.com") is None
    assert repo.remove_source("hr")["source"] == "hr"
    assert repo.main_source() is None and repo.get("bob@x.com")["title"] == "Okta Bob"


def test_with_a_main_source_an_import_plan_counts_provider_held_people_as_leaving(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com"))
    imports = DirectoryImportsPgRepository(pg_engine_at_head)
    assert imports.held_elsewhere("hr", {"ada@x.com"}) == {"ada@x.com"}
    _set_main(repo, "hr")
    assert imports.held_elsewhere("hr", {"ada@x.com"}) == set()
```

In `tests/db_pg/test_directory_import_plans_pg.py` (helpers `_client`, `_plan`, `_apply`):

```python
def test_an_unchanged_main_import_still_renames_the_people_it_pairs_by_alias(tmp_path, monkeypatch, pg_engine):
    # okta lists ada@x.com with alias ada.l@x.com (directory_repo().apply_listed); plan+apply hr with row ada.l@x.com
    # set hr as the main source through directory_repo().main_source_plan/set_main_source
    # plan+apply the same hr rows again: the plan's summary has no_change True
    assert directory_repo().resolve_person("ada.l@x.com")["primary_email"] == "ada.l@x.com"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_import_plans_pg.py -n 4 -q -p no:cacheprovider`
Expected: FAIL with `ImportError: cannot import name 'MainSourceError'`.

- [ ] **Step 3: Implement `main_source.py`, the listing rule, the repo methods and the rename hooks**

- [ ] **Step 4: Run the directory tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_import_plans_pg.py tests/db_pg/test_directory_source_rows_pg.py tests/db_pg/test_directory_scim_pg.py tests/db_pg/test_directory_sweep_pg.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/directory/main_source.py src/directory/derive.py src/repositories/directory_pg.py src/repositories/directory_hr_pg.py src/repositories/directory_imports_pg.py tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_import_plans_pg.py
git commit -m "W11a: the main source decides who is listed, departures and primary email, after a preview"
```

---

### Task 6: Review — Only in Okta (add to the directory, ignore), provider notices, mark as left

**Files:**
- Create: `src/directory/review.py`
- Modify: `src/directory/derive.py` (constants, `resolve`)
- Modify: `src/repositories/directory_pg.py` (`_has_visible_edit`, `sources_with_counts`, `differences`, `release_admin_edit`, new `include_person`, `ignore_person`, `mark_left`, `only_in_provider`, `provider_notices`)
- Modify: `src/directory/main_source.py` (`provider_only_people` excludes `included`; Task 5 already filters `hidden`)
- Modify: `src/repositories/directory_imports_pg.py` (`held_elsewhere` admin-edit filter)
- Test: `tests/db_pg/test_directory_sources_of_people_pg.py`

**Interfaces:**
- Consumes: `current_main`, `load_holdings`, `deciding_holder`, `is_departure` (sync.py), `provider_only_people` (Task 5).
- Produces in `src/directory/derive.py`: `HELD_FIELD = "included"`, `IGNORED_FIELD = "ignored"`, `REVIEW_FIELDS = (HELD_FIELD, IGNORED_FIELD)`, `RELEASABLE_FIELDS = (*EDIT_FIELDS, *REVIEW_FIELDS)`, `HOLDING_EDIT_SQL = "field NOT IN ('hidden', 'ignored')"`. `EDIT_FIELDS` stays `(*SYNC_FIELDS, HIDDEN_FIELD)` so `set_admin_edits` still refuses review fields.
- Produces in `src/directory/review.py`:
  - `provider_fingerprint(rows: Iterable[Mapping[str, Any]]) -> str` — sha256 of the sorted `(source, external_id, account_status, email, unit_path, manager_email, title, name)` of a person's sync rows; `reported_at` is not part of it.
  - `only_in_provider(conn: sa.Connection, limit: int, after: tuple[str, str] | None) -> tuple[list[dict[str, Any]], bool]` — empty while no main source; provider-only people with at least one sync row that `is_departure` is false for, leaving out those whose `ignored` fingerprint equals the current one; ordered by `(lower(primary_email), id)` after `after`. Item: `{"person_id", "email", "name", "user_id", "title", "unit_path", "providers": [{"source", "account_status"}], "edited": bool}`.
  - `provider_notices(conn, limit, after) -> tuple[list[dict[str, Any]], bool]` — people with `status = 'active'`, a deciding holder, and a sync row that `is_departure`; item `{"person_id", "email", "name", "user_id", "held_by": str, "admin_held": bool, "providers": [...]}`, any main-source setting.
- Produces on `DirectoryPgRepository`: `include_person(person_id: str, *, set_by: str | None) -> bool` (writes `included` = `{"left_at": null}`; False when it already exists), `ignore_person(person_id: str, *, set_by: str | None) -> bool` (False when the person is not in `only_in_provider`; writes `ignored` = `{"fingerprint": ...}`), `mark_left(person_id: str, *, left: bool, set_by: str | None) -> str` (`"marked"` or `"not_admin_held"`; sets `left_at` to now or null), `only_in_provider(limit: int, after: tuple[str, str] | None = None)`, `provider_notices(limit: int, after: tuple[str, str] | None = None)`. `release_admin_edit(person_id, field)` accepts `RELEASABLE_FIELDS`. Every write takes `_lock_all`, then `recompute_departure` and `derive` for the person, and `_write_admin_header`.
- Changed: `_has_visible_edit`, the `admin` count in `sources_with_counts` and `held_elsewhere` use `HOLDING_EDIT_SQL`; `differences` reads only `field IN ('unit','manager_email','title','name')`; `resolve()` counts an `included` edit as an admin hold (listed with source `admin` when no source row exists) and uses only `SYNC_FIELDS` edits as "edited".

- [ ] **Step 1: Write the failing tests**

```python
def test_a_provider_only_person_is_listed_added_by_an_admin_and_marked_as_left(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    assert repo.only_in_provider(10) == ([], False)
    _set_main(repo, "hr")
    items, more = repo.only_in_provider(10)
    assert [(i["email"], i["providers"]) for i in items] == [("bob@x.com", [{"source": "sync:okta", "account_status": "active"}])]
    bob = _person(repo, "bob@x.com")
    assert repo.include_person(bob, set_by="adm1") is True
    assert repo.get("bob@x.com")["source"] == "admin" and repo.only_in_provider(10)[0] == []
    assert repo.mark_left(_person(repo, "ada@x.com"), left=True, set_by="adm1") == "not_admin_held"
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", account_status="disabled"))
    notices, _ = repo.provider_notices(10)
    assert [(n["email"], n["held_by"], n["admin_held"]) for n in notices] == [("bob@x.com", "admin", True)]
    assert repo.mark_left(bob, left=True, set_by="adm1") == "marked"
    assert status("bob@x.com") == "departed" and repo.provider_notices(10)[0] == []
    _import(repo, "hr", [{"email": "ada@x.com"}, {"email": "bob@x.com"}])
    assert status("bob@x.com") == "active"


def test_an_ignored_person_returns_only_when_a_provider_reports_a_change(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    _set_main(repo, "hr")
    bob = _person(repo, "bob@x.com")
    assert repo.ignore_person(bob, set_by="adm1") is True
    assert repo.only_in_provider(10)[0] == []
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    assert repo.only_in_provider(10)[0] == []
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Staff"))
    assert [i["email"] for i in repo.only_in_provider(10)[0]] == ["bob@x.com"]
    assert repo.ignore_person(_person(repo, "ada@x.com"), set_by="adm1") is False


def test_a_plain_field_edit_does_not_keep_a_provider_only_person_listed_and_the_preview_counts_them_apart(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com"), ListedUser(external_id="o3", email="cy@x.com"))
    repo.set_admin_edits(_person(repo, "bob@x.com"), {"title": "Fixed"}, set_by="adm1")
    plan = repo.main_source_plan("hr")
    assert (plan["leaving"]["count"], plan["edited_leaving"]["count"]) == (1, 1)
    assert plan["edited_leaving"]["sample"][0]["email"] == "bob@x.com"
    repo.set_main_source("hr", plan_id=plan["plan_id"])
    assert repo.get("bob@x.com") is None
    assert sorted(i["email"] for i in repo.only_in_provider(10)[0]) == ["bob@x.com", "cy@x.com"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py -n 4 -q -p no:cacheprovider`
Expected: FAIL with `AttributeError: 'DirectoryPgRepository' object has no attribute 'only_in_provider'`.

- [ ] **Step 3: Implement `review.py`, the field constants and the repo methods**

- [ ] **Step 4: Run the directory tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_of_people_pg.py tests/db_pg/test_directory_source_rows_pg.py tests/db_pg/test_directory_import_plans_pg.py tests/db_pg/test_directory_api_pg.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/directory/review.py src/directory/derive.py src/directory/main_source.py src/repositories/directory_pg.py src/repositories/directory_imports_pg.py tests/db_pg/test_directory_sources_of_people_pg.py
git commit -m "W11a: Only in Okta, provider notices, add to the directory, ignore and mark as left"
```

---

### Task 7: REST — main source, source settings, review lists and actions

**Files:**
- Modify: `app/api/admin_directory_sources.py` (main-source routes; `DirectorySourceConfig.main`, `.held_empty`)
- Create: `app/api/admin_directory_review.py`
- Modify: `app/main.py:806,4223` (import and `include_router` next to `admin_directory_sources_router`)
- Modify: `app/api/admin_directory.py` (`DirectorySource`, `DirectorySourcePatch`, `rank_directory_source`, `DirectoryEdit`, `DirectoryPersonOut`, `_person_out`, `DirectoryPersonPatch`, `set_directory_person`, `release_directory_edit`, `DepartedPerson`, `list_departed_people` docstring)
- Modify: `src/audit_events.py` (`CATALOG`), `src/audit_posture.py` (`POSTURE`, `READ_POSTURE`)
- Modify: `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`, only for the routes the sweep flags)
- Modify: `tests/db_pg/test_endpoints_smoke.py` (`TestPeopleAndCapabilitiesSmoke.test_round_trip`)
- Modify: `docs/api-reference.md` (section `/api/admin/directory/sources` and the path list)
- Generated: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`
- Test: `tests/db_pg/test_directory_sources_admin_pg.py`

**Interfaces:**
- Consumes: Task 5 and 6 repository methods, `MainSourceError`.
- Produces (routes, all `require_admin` + `require_directory` + `require_people`):
  - `GET /api/admin/directory/main-source` → `MainSourceOut {source: str | None, kind: Literal["import", "scim"] | None, eligible: list[MainSourceCandidate{source: str, kind: str, people: int}]}`; audit `directory.main_source_read`.
  - `POST /api/admin/directory/main-source/preview` body `MainSourcePreviewIn {source: str | None}` → `MainSourcePlanOut {source, current, plan_id, leaving, edited_leaving, returning, departures, primary_emails}` with `MainSourceGroup {count: int, sample: list[MainSourcePerson]}` and `MainSourcePerson {person_id, email, name: str | None = None, before: str | None = None, after: str | None = None, new_email: str | None = None}`; writes nothing; audit `directory.main_source_preview`.
  - `PUT /api/admin/directory/main-source` body `MainSourceSetIn {source: str | None, plan_id: str (64 hex)}` → `MainSourceSetOut {source, previous, leaving: int, returning: int, departures: int, primary_emails: int}`; audit `directory.main_source_set` with those counts and `from`/`to`. `MainSourceError` → its status with `{"error": code, "message": ...}`.
  - `GET /api/admin/directory/only-in-provider?limit=1..200&cursor=` → `DirectoryOnlyInProvider {main_source: str | None, data: list[OnlyInProviderPerson], has_more, next_cursor}`; audit `directory.only_in_provider_read`.
  - `GET /api/admin/directory/provider-notices?limit&cursor` → `DirectoryProviderNotices {data: list[ProviderNotice], has_more, next_cursor}`; audit `directory.provider_notices_read`. Cursors via `encode_key_cursor([email, person_id])` as `/unmatched` does.
  - `PATCH /api/admin/directory/sources/{source}`: `DirectorySourcePatch.held_empty: list[Literal["unit", "manager_email", "title", "name"]] | None` (max 4); `rank` and `held_empty` accepted for SCIM, for `sync:entra|okta|google` (both need `require_people`) and for imports; `admin` and other `sync:` names stay `422 directory_source_reserved`; `MainSourceError` `directory_source_main_pinned` → 409; a held-field change is audited `directory.source_held_empty` with `{"source", "fields"}`. `DirectorySource` gains `main: bool = False`, `held_empty: list[str] = []`.
  - `PATCH /api/admin/directory/people/{person}`: `DirectoryPersonPatch` gains `included: bool | None` (true → `include_person`, false → release `included`), `ignored: bool | None` (true → `ignore_person`, `409 directory_person_not_only_in_provider` when it returns False; false → release), `left: bool | None` (`mark_left`; `409 directory_person_not_admin_held`). Audits `directory.review_include`, `directory.review_ignore`, `directory.review_left` (new), and `directory.person_set` only when value fields were sent. `DirectoryPersonOut` gains `included: bool`, `ignored: bool`; `DirectoryEdit.field` and the `DELETE /people/{person}/edits/{field}` Literal gain `included`, `ignored`.
  - `DepartedPerson` gains `sources: list[DepartedSource{source: str, state: Literal["removed", "terminated", "left"]}]`; the `/departed` docstring says people leave when their sources drop them or a provider reports it.
- New `CATALOG` entries: `directory.main_source_read` (read), `directory.main_source_preview` (read), `directory.main_source_set` (mutation), `directory.source_held_empty` (mutation), `directory.review_include` (mutation), `directory.review_ignore` (mutation), `directory.review_left` (mutation), `directory.only_in_provider_read` (read), `directory.provider_notices_read` (read).

- [ ] **Step 1: Write the failing API test**

In `tests/db_pg/test_directory_sources_admin_pg.py` (fixture `world`, helper `_admin`; `MAIN = "/api/admin/directory/main-source"`, `PREVIEW = MAIN + "/preview"`, `ADA`/`BOB` = `ada@`/`bob@lumen-labs.example`, `auth` = the bearer header):

```python
def test_the_main_source_is_previewed_then_set_and_review_actions_work_over_rest(world):
    # PUT /api/admin/directory/sources/hr with a row for ada@lumen-labs.example; insert a users row for bob@...;
    # directory_repo().apply_listed("sync:okta", [ListedUser(external_id="o2", email="bob@lumen-labs.example")])
    got = _admin(world, "GET", "/api/admin/directory/main-source").json()
    assert (got["source"], [c["source"] for c in got["eligible"]]) == (None, ["hr"])
    assert _admin(world, "POST", PREVIEW, json={"source": "sync:okta"}).json()["detail"]["error"] == "main_source_not_eligible"
    plan = _admin(world, "POST", PREVIEW, json={"source": "hr"}).json()
    assert plan["leaving"]["count"] == 1
    stale = _admin(world, "PUT", MAIN, json={"source": "hr", "plan_id": "0" * 64})
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "main_source_plan_stale")
    assert _admin(world, "PUT", MAIN, json={"source": "hr", "plan_id": plan["plan_id"]}).json()["leaving"] == 1
    person = world.client.get("/api/directory/person", params={"email": BOB}, headers=auth).json()
    assert person["in_directory"] is False and person["user_id"] is not None
    only = _admin(world, "GET", "/api/admin/directory/only-in-provider").json()
    assert (only["main_source"], [i["email"] for i in only["data"]]) == ("hr", [BOB])
    assert _admin(world, "PATCH", f"/api/admin/directory/people/{BOB}", json={"included": True}).json()["included"] is True
    refused = _admin(world, "PATCH", f"/api/admin/directory/people/{ADA}", json={"left": True})
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "directory_person_not_admin_held")
    assert _admin(world, "PATCH", f"/api/admin/directory/people/{BOB}", json={"left": True}).json()["status"] == "departed"
    sources = _admin(world, "PATCH", f"{SOURCES}/hr", json={"held_empty": ["title"]}).json()["sources"]
    assert [(s["source"], s["main"], s["held_empty"]) for s in sources if s["source"] == "hr"] == [("hr", True, ["title"])]
    assert _admin(world, "PATCH", f"{SOURCES}/sync:okta", json={"rank": 1}).status_code == 200
    assert _admin(world, "PATCH", f"{SOURCES}/hr", json={"rank": 2}).json()["detail"]["error"] == "directory_source_main_pinned"
    assert len(world.rows("SELECT 1 FROM audit_log WHERE action = 'directory.main_source_set'")) == 1
```

Add to the smoke test's `reads`: `"main_source"`: GET main-source, `"main_preview"`: POST preview `{"source": None}`, `"only"`: GET only-in-provider, `"notices"`: GET provider-notices; each 501 on DuckDB, 200 on Postgres.

- [ ] **Step 2: Run it to verify it fails**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_admin_pg.py -q -p no:cacheprovider`
Expected: FAIL, `404` on `/api/admin/directory/main-source`.

- [ ] **Step 3: Implement the routes, models, audit catalog and posture**

Docstrings follow the module's style: what it does, every error code, the gates (`409 directory_disabled`, `409 people_disabled`). The `PUT` docstring says it is not offered over MCP. Then regenerate the API types: `PYTHONPATH=$PWD $V/bin/python scripts/generate_openapi.py > tests/snapshots/openapi.json` and in `web/` run `node scripts/generate-api.mjs api`. In `docs/api-reference.md` describe the three main-source routes, the two Review lists, the new `PATCH` fields and errors, the audit actions, and add the path bullets `/api/admin/directory/main-source`, `/api/admin/directory/main-source/preview`, `/api/admin/directory/only-in-provider`, `/api/admin/directory/provider-notices`.

- [ ] **Step 4: Run the REST tests and the route guards**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/db_pg/test_directory_sources_admin_pg.py "tests/db_pg/test_endpoints_smoke.py::TestPeopleAndCapabilitiesSmoke" tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py tests/test_api_docs_coverage.py -n 4 -q -p no:cacheprovider`
Expected: PASS (add a reasoned `_PG_ONLY_ROUTE_EXEMPTIONS` entry, worded like the `/departed` one, for any new route a parity sweep names). `tests/test_documentation_api_triple_surface.py` stays red until Task 8; do not push between Task 7 and Task 8.

- [ ] **Step 5: Commit**

```bash
git add app/api/admin_directory_sources.py app/api/admin_directory_review.py app/main.py app/api/admin_directory.py src/audit_events.py src/audit_posture.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py tests/db_pg/test_endpoints_smoke.py tests/db_pg/test_directory_sources_admin_pg.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "W11a: REST for the main source, held fields, provider order and the Review lists"
```

---

### Task 8: CLI and MCP

**Files:**
- Create: `cli/commands/admin_directory_main.py`
- Modify: `cli/commands/admin_directory.py` (register `main-source`; `only-in-provider`, `provider-notices`; `person include|ignore|left`; `person release` field choices; `sources` output marks the main source and held fields and lists providers last)
- Modify: `cli/commands/admin_directory_source.py` (`update`)
- Modify: `app/api/mcp/foundation_tools.py` (new tools, `admin_directory_source_update`, `admin_directory_person_set`, `FOUNDATION_TOOL_NAMES`, `PEOPLE_TOOL_NAMES`)
- Modify: `src/audit_posture.py` (`MCP_TOOL_POSTURE`)
- Modify: `tests/test_documentation_api_triple_surface.py` (path map)
- Test: `tests/test_cli_admin_directory.py`, `tests/test_cli_admin_directory_source.py`, `tests/test_mcp_directory_tools.py`

**Interfaces:**
- Consumes: Task 7 routes.
- Produces (CLI):
  - `agnes admin directory main-source show [--json]` → GET.
  - `agnes admin directory main-source preview [SOURCE] [--none] [--json]` → POST preview (`--none` sends `null`; exactly one of SOURCE or `--none`); prints one line per non-empty group, counts through a `person`/`people` helper — "{n} people leave the directory", "{n} of them have an admin edit", "{n} people come back to the directory", "{n} people's departure changes", "{n} people get a new primary email the next time the main source sends them" — each followed by up to 20 emails, then the plan id.
  - `agnes admin directory main-source set [SOURCE] [--none] [--yes] [--json]` → previews, prints it, asks `typer.confirm` unless `--yes`, then PUT with that `plan_id`; on `main_source_plan_stale` prints "Something changed since the preview; run the command again." and exits 1.
  - `agnes admin directory source update NAME [--rank N] [--held-empty unit,manager_email,title,name|none]` — any source (`hr`, `idp-scim`, `sync:okta`); at least one option; `none` sends `[]`.
  - `agnes admin directory only-in-provider [--limit] [--cursor] [--json]`, `agnes admin directory provider-notices [--limit] [--cursor] [--json]`.
  - `agnes admin directory person include PERSON`, `person ignore PERSON`, `person left PERSON [--undo]` → `PATCH /people/{person}` with `{"included": true}`, `{"ignored": true}`, `{"left": true|false}`; `person release PERSON FIELD` accepts `included` and `ignored`.
- Produces (MCP, people-gated, each with a `MCP_TOOL_POSTURE` entry equal to its route's action):
  - `admin_directory_main_source() -> dict` (read_only) → GET.
  - `admin_directory_main_source_preview(source: str = "") -> dict` (read_only; `""` previews no main source) → POST preview. Docstring ends: "Setting the main source is not a tool: it changes who is in the directory, so the admin confirms it in Directory → Sources or with `agnes admin directory main-source set`."
  - `admin_directory_only_in_provider(limit: int = 100, cursor: str = "") -> dict`, `admin_directory_provider_notices(limit: int = 100, cursor: str = "") -> dict` (read_only).
  - `admin_directory_source_update(..., held_empty: list[str] | None = None)` (an empty list clears); `admin_directory_person_set(..., included: bool | None = None, ignored: bool | None = None, left: bool | None = None)`.
- Triple-surface map rows: `"/api/admin/directory/main-source": ("admin directory main-source show", "admin_directory_main_source")`, `"/api/admin/directory/main-source/preview": ("admin directory main-source preview", "admin_directory_main_source_preview")`, `"/api/admin/directory/only-in-provider": ("admin directory only-in-provider", "admin_directory_only_in_provider")`, `"/api/admin/directory/provider-notices": ("admin directory provider-notices", "admin_directory_provider_notices")`. Add no comment there: the PUT's CLI-only status is written in the preview tool's docstring and `docs/api-reference.md`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cli_admin_directory.py
def test_main_source_set_previews_asks_and_sends_the_plan_id(monkeypatch):
    # api_post returns a plan with plan_id "p" * 64 and leaving.count 2; api_put records (path, json)
    result = CliRunner().invoke(admin_directory_app, ["main-source", "set", "hr"], input="y\n")
    assert result.exit_code == 0 and "2 people leave the directory" in result.output
    assert sent == [("/api/admin/directory/main-source", {"source": "hr", "plan_id": "p" * 64})]
    declined = CliRunner().invoke(admin_directory_app, ["main-source", "set", "--none"], input="n\n")
    assert declined.exit_code == 1 and len(sent) == 1

def test_person_include_ignore_and_left_patch_the_person(monkeypatch):
    # each command records api_patch json
    assert patched == [{"included": True}, {"ignored": True}, {"left": True}, {"left": False}]

# tests/test_cli_admin_directory_source.py
def test_update_sets_held_fields_and_none_clears_them(monkeypatch):
    assert seen == [("/api/admin/directory/sources/sync%3Aokta", {"held_empty": ["title", "unit"]}),
                    ("/api/admin/directory/sources/hr", {"held_empty": []})]

# tests/test_mcp_directory_tools.py
def test_the_main_source_is_read_and_previewed_over_mcp_but_never_set():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, PEOPLE_TOOL_NAMES
    tools = _tools()
    for name in ("admin_directory_main_source", "admin_directory_main_source_preview",
                 "admin_directory_only_in_provider", "admin_directory_provider_notices"):
        assert name in tools and name in FOUNDATION_TOOL_NAMES and name in PEOPLE_TOOL_NAMES
    assert not [n for n in tools if n.startswith("admin_directory_main_source_set")]
    assert "held_empty" in tools["admin_directory_source_update"].input_schema["properties"]
    assert {"included", "ignored", "left"} <= set(tools["admin_directory_person_set"].input_schema["properties"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/test_cli_admin_directory.py tests/test_cli_admin_directory_source.py tests/test_mcp_directory_tools.py -n 4 -q -p no:cacheprovider`
Expected: FAIL (no `main-source` command, no tools).

- [ ] **Step 3: Implement the commands and tools**

- [ ] **Step 4: Run the CLI, MCP and surface tests**

Run: `AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/test_cli_admin_directory.py tests/test_cli_admin_directory_source.py tests/test_mcp_directory_tools.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_audit_catalog.py -n 4 -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/admin_directory_main.py cli/commands/admin_directory.py cli/commands/admin_directory_source.py app/api/mcp/foundation_tools.py src/audit_posture.py tests/test_documentation_api_triple_surface.py tests/test_cli_admin_directory.py tests/test_cli_admin_directory_source.py tests/test_mcp_directory_tools.py
git commit -m "W11a: CLI and MCP for the main source, held fields and the Review lists"
```

---

### Task 9: Web — main source picker, one ordered list, held fields, Review lists

Read `web/src/patterns/README.md`, `.claude/rules/frontend-patterns.md` and `.claude/skills/agnes-conventions/references/ui.md` first. Compose from patterns and `@keboola/design`; no new pattern, no page CSS.

**Files:**
- Create: `web/src/features/admin-directory/mainSource.ts`
- Create: `web/src/features/admin-directory/MainSourcePicker.tsx`
- Create: `web/src/features/admin-directory/MainSourceDialog.tsx`
- Create: `web/src/features/admin-directory/HeldEmptyDialog.tsx`
- Create: `web/src/features/admin-directory/mainSource.test.ts`
- Modify: `web/src/features/admin-directory/sources.tsx` (`SourceRow`, `directorySourceRows`, `sourceGroups`, `Order`)
- Modify: `web/src/features/admin-directory/SourcesTab.tsx`
- Modify: `web/src/features/admin-directory/reviewApi.ts`
- Modify: `web/src/features/admin-directory/ReviewTab.tsx` (`OnlyInProviderSection`, `ProviderNoticesSection`, `departedColumns` shows `sources`)
- Modify: `web/src/features/admin-directory/RemoveSourceDialog.tsx` (main-source sentence)
- Modify: `web/src/routes/admin/directory.tsx`
- Test: `web/src/features/admin-directory/sources.test.tsx`, `web/src/features/admin-directory/mainSource.test.ts`

**Interfaces:**
- Consumes: the regenerated `components['schemas']` types `MainSourceOut`, `MainSourcePlanOut`, `MainSourceSetOut`, `DirectoryOnlyInProvider`, `OnlyInProviderPerson`, `DirectoryProviderNotices`, `ProviderNotice`, `DirectorySource.main|held_empty`.
- Produces:
  - `mainSource.ts`: `mainSourceKey = [...ADMIN_DIRECTORY_KEY, 'main-source']`, `readMainSource(): Promise<MainSourceOut>`, `previewMainSource(source: string | null): Promise<MainSourcePlanOut>`, `setMainSource(source: string | null, planId: string): Promise<MainSourceSetOut>`, `mainSourceSummary(plan: MainSourcePlanOut): string[]` (one sentence per non-empty group, counts through `pluralize`).
  - `SourceRow` gains `kind: 'admin' | 'import' | 'scim' | 'sync' | 'placeholder'`, `main?: boolean`, `heldEmpty?: string[]`, `group: 'sources' | 'providers'`. `directorySourceRows(sources, sync, corrections, scimConfigs)` keeps Admin edits first, then the main source (never `movable`, `Order` shows a `Badge` "Main source" in a soft colour instead of arrows), then imports and SCIM in rank order with arrows (the first one after the main source cannot move up), then configured providers ordered by their `sync:*` source's `rank` with arrows among themselves, then not-connected providers. `sourceGroups(rows: SourceRow[]): IndexGroup<SourceRow>[]` → `[{key: 'sources', label: 'Sources'}, {key: 'providers', label: 'Okta, Google and Microsoft only fill in', hint: 'They pair accounts with people and fill fields the sources above leave empty'}]`.
  - `MainSourcePicker({ eligible, current, onPick })`: a `SettingRow` labelled "Main source of people" ("Your HR system: it decides who is in the directory and when they leave. Okta, Google and Microsoft then only fill in."), its control a design-system `Select` of "None" plus `eligible`; choosing a value never saves, it opens `MainSourceDialog`, and the select shows the saved value again when the dialog closes without confirming.
  - `MainSourceDialog({ source, current, onClose })`: `DialogShell` size `large`; loads the preview with `useQuery`; shows `mainSourceSummary` lines and the samples (`CollapsibleList`); primary action "Make {source} the main source" or "Stop using a main source"; Cancel `invisible`; a `main_source_plan_stale` failure shows "Something changed since this preview. Preview again." with Preview again refetching; success toasts "{source} is the main source." / "No main source: Okta, Google and Microsoft add people again." and invalidates `ADMIN_DIRECTORY_KEY` and `PEOPLE_KEY`.
  - `HeldEmptyDialog({ source, held, onClose })`: `DialogShell` with four checkboxes Unit, Manager, Title, Name and a Save (`PATCH {held_empty}`), toast "{source} now holds {fields} even when empty." Opened from the row menu item "Fields held even when empty…" on import, SCIM and configured provider rows; "Make main source…" on import and SCIM rows that are not the main one; "Stop using as main source…" on the main row.
  - `reviewApi.ts`: `onlyInProviderKey`, `providerNoticesKey`, `onlyInProvider(): Promise<{ mainSource: string | null; rows: OnlyInProviderPerson[] }>`, `providerNotices(): Promise<ProviderNotice[]>` (both through `everyPage`), `includePerson(person)`, `ignorePerson(person)`, `markLeft(person)`.
  - `OnlyInProviderSection`: `IndexSection` titled "Only in {provider labels joined with or}" (from the rows' providers), shown only while a main source is set; search over name and email; row actions "Add to the directory" and "Ignore", each a mutation with a success toast.
  - `ProviderNoticesSection`: `IndexSection` "Disabled in the provider, active in the source"; each row reads "disabled in {provider}, active in {held_by}"; rows held by an admin get "Mark as left".
  - `RemoveSourceDialog` adds, for the main row: "{source} is the main source. Removing it means there is no main source: Okta, Google and Microsoft add people again."

- [ ] **Step 1: Write the failing tests**

```ts
// sources.test.tsx
it('pins the main source after admin edits, never moves it, and groups providers last by their rank', () => {
  const rows = directorySourceRows(
    [source({ source: 'admin', kind: 'admin' }), source({ source: 'hr', rank: 2, main: true }),
     source({ source: 'lms', rank: 1 }), source({ source: 'sync:okta', kind: 'sync', rank: 1 }),
     source({ source: 'sync:entra', kind: 'sync', rank: 2 })],
    syncStatus({ entra: true, okta: true, google: false }),
  )
  expect(rows.map((r) => r.key)).toEqual(['admin', 'hr', 'lms', 'sync:okta', 'sync:entra', 'sync:google'])
  expect(rows.find((r) => r.key === 'hr')).toMatchObject({ main: true, movable: undefined })
  expect(rows.find((r) => r.key === 'lms')?.movable).toMatchObject({ up: false })
  expect(sourceGroups(rows).map((g) => [g.key, g.rows.map((r) => r.key)])).toEqual([
    ['sources', ['admin', 'hr', 'lms']], ['providers', ['sync:okta', 'sync:entra', 'sync:google']]])
})
// mainSource.test.ts
it('says how many people leave, come back, change departure and change email', () => {
  expect(mainSourceSummary(plan({ leaving: 2, edited_leaving: 1, departures: 1, primary_emails: 3 }))).toEqual([
    '2 people held only by Okta, Google or Microsoft leave the directory.',
    '1 person with an admin edit leaves too; add them to the directory from Review if they belong.',
    '1 person’s departure changes.',
    '3 people get a new primary email the next time the main source sends them.'])
})
```

(`syncStatus` builds a `DirectorySyncStatus` with the given providers configured; `plan` builds a `MainSourcePlanOut` with empty samples.)

- [ ] **Step 2: Run them to verify they fail**

Run (in `web/`): `./node_modules/.bin/vitest run src/features/admin-directory/sources.test.tsx src/features/admin-directory/mainSource.test.ts`
Expected: FAIL (`sourceGroups` and `mainSourceSummary` not exported).

- [ ] **Step 3: Implement the files above and wire them in `SourcesTab.tsx` and `routes/admin/directory.tsx`**

- [ ] **Step 4: Run the web checks**

Run (in `web/`): `./node_modules/.bin/tsc --noEmit -p . && ./node_modules/.bin/vitest run src/features/admin-directory src/patterns/archetype-guard.test.ts src/patterns/ux-mutation-feedback.test.ts src/design-system-baseline.test.ts && ./node_modules/.bin/oxfmt --check src/features/admin-directory src/routes/admin/directory.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/features/admin-directory/mainSource.ts web/src/features/admin-directory/MainSourcePicker.tsx web/src/features/admin-directory/MainSourceDialog.tsx web/src/features/admin-directory/HeldEmptyDialog.tsx web/src/features/admin-directory/mainSource.test.ts web/src/features/admin-directory/sources.tsx web/src/features/admin-directory/sources.test.tsx web/src/features/admin-directory/SourcesTab.tsx web/src/features/admin-directory/reviewApi.ts web/src/features/admin-directory/ReviewTab.tsx web/src/features/admin-directory/RemoveSourceDialog.tsx web/src/routes/admin/directory.tsx
git commit -m "W11a: Directory → Sources main source picker and one ordered list; Review lists"
```

---

### Task 10: Docs, glossary, C4 and changelog

**Files:**
- Modify: `app/user_docs/admin-directory.md`
- Modify: `GLOSSARY.md` (Directory section around lines 1560-1585)
- Modify: `docs/CONFIGURATION.md:323`
- Modify: `docs/c4/l3/api/components.dsl` (`apiDirectory` description), then regenerate `docs/c4/MODEL.md` and `docs/c4/DIAGRAMS.md`
- Create: `changelog.d/teag-1705-w11a-sources-of-people.md`

**Interfaces:**
- Consumes: the words and routes of Tasks 5-9.

- [ ] **Step 1: User docs**

In `app/user_docs/admin-directory.md` add `## Sources of people` before `## Directory sync` with the spec's model table (who is in the directory, departure, people only in Okta, Google or Microsoft, field values, an empty field, primary email, choosing the main source; columns "With a main source" / "Without a main source") and the settings (main source, source order, fields held even when empty); subsections `### Main source` (picker, preview, confirm; `agnes admin directory main-source preview|set`; not offered over MCP), `### Fields held even when empty` (row menu, `source update --held-empty`), `### Only in Okta` (Add to the directory, Ignore, People search still finds account holders as "Not in the directory", access never changes), `### Disabled in the provider, active in the source` (Mark as left). Rewrite `### Source order` (one list, main pinned, providers last and ordered among themselves on the row; remove `rank` from the provider settings at lines 494, 531, 548), `### Departures` (a person removed from an import or SCIM stays until the grace period ends and shows under Left; with a main source the highest source that holds them decides; a provider never departs them), the MCP tool list (line 679) and the REST table (lines 770-774).

- [ ] **Step 2: Glossary, configuration, C4, changelog**

`GLOSSARY.md`: add **Main source** ("The one import, job or SCIM source an admin chose as the HR system: with one set, only it and the other explicit sources put people in the directory and decide when they leave; Okta, Google and Microsoft only pair accounts and fill empty fields." `_Avoid_: primary source, HR source`), **Only in Okta** (the Review list of people only an identity provider knows while a main source is set, shown with the provider's name), **Fields held even when empty** (per source; an empty value there stops the search; an admin edit still wins); update **Directory**, **Source order** (main source pinned first, providers last, ordered on the source row), **Departure** (an import or SCIM removal, kept for the grace period; the highest explicit holder decides) and **SCIM source** (no longer "the lowest explicit source"). `docs/CONFIGURATION.md:323`: drop "and `rank` among the providers"; add that the main source and the source order live on the source rows, set in Directory → Sources. C4: say in `apiDirectory` that a main source decides who is listed and departures, then run `PYTHONPATH=$PWD $V/bin/python scripts/c4.py generate`. Changelog fragment under `### Added` (main source, Only in Okta, fields held even when empty), `### Changed` (an empty field moves on; an import or SCIM removal departs the person with the grace period instead of dropping them at once; providers ordered in Directory → Sources) and `### Removed` (`directory.sources.<provider>.rank`).

- [ ] **Step 3: Verify**

Run: `PYTHONPATH=$PWD $V/bin/python scripts/verify_syncmap.py && AGNES_SKIP_DISK_CHECK=1 PYTHONPATH=$PWD PATH=$V/bin:$PATH $V/bin/python -m pytest tests/test_changelog_integrity.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py -n 4 -q -p no:cacheprovider && $V/bin/ruff check src app cli tests migrations && $V/bin/ruff format --check src app cli tests migrations`
Expected: no sync-map errors; PASS; ruff clean.

- [ ] **Step 4: Commit**

```bash
git add app/user_docs/admin-directory.md GLOSSARY.md docs/CONFIGURATION.md docs/c4/l3/api/components.dsl docs/c4/MODEL.md docs/c4/DIAGRAMS.md changelog.d/teag-1705-w11a-sources-of-people.md
git commit -m "W11a: docs, glossary and changelog for sources of people"
```
