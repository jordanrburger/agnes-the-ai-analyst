# Okta Group Source (step 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read a user's groups from the Okta API with a service app, keep them fresh every 15 minutes through one shared refresh engine, and let an admin set it up at runtime with three fields and a test.

**Architecture:** Today's Google refresh engine in `app/auth/group_resync.py` gains a `source` dimension: scheduling, the cross-replica claim, audit-on-change and the account-origin check become shared, and Google keeps its exact behavior as the first registered source. A new `okta_sync` source talks to Okta with `private_key_jwt` and DPoP, binds each Agnes account to a stable Okta user ID stored in a new Postgres-only table, and writes namespaced groups (`okta:<id>`) through a generic write path that later sources reuse. Admin REST endpoints, a CLI group and a panel on `/admin/server-config` configure it; the signing key is generated inside Agnes and lives in the vault.

**Tech Stack:** Python, FastAPI, SQLAlchemy + Alembic (Postgres only for new state), PyJWT + cryptography, httpx through `src/net/ssrf_safe_client`, Typer CLI, Jinja template with inline JS, pytest (`tests/db_pg` runs on the bundled pgserver, no Docker needed).

**Spec:** `docs/superpowers/specs/2026-10-03-group-sources-and-oidc-design.md`. This plan implements "Delivery order" step 1 only. Read these sections before any task: *Layer 2: group sources*, *The shared engine*, *Okta: groups via the API*, *Admin setup*, *User identity*, *Configuration and secrets*.

**Not in this plan (each gets its own plan later):** step 2 (one OIDC path with presets, `microsoft` as an alias, `oidc_claim`), step 3 (`entra_directory`), step 4 (Google behind the adapter interface, storing Google `sub`).

## Decisions this plan assumes

The spec lists six open decisions. This plan takes the proposal for each, with one deviation, and adds two decisions the spec is silent on. If any is decided differently, the named tasks change.

| Decision | What this plan does | Tasks affected |
| --- | --- | --- |
| Two sources, one group | Okta never maps to a system group in step 1 (no Admin mapping), so two sources cannot share a group yet. The decision is deferred to the step that adds an Admin mapping. | 7 |
| Who gets groups from the Okta API | Only accounts with a verified sign-in: Google sign-in recorded, or an external SSO identity bound. Password and magic-link accounts never. | 7 |
| Several identities per account | **Deviation from the proposal.** The Okta user ID is stored in the new sync-state row, which is the spec's stated alternative. Widening `user_external_identities` changes security-critical sign-in code in `app/auth/providers/sso.py` that step 2 rewrites anyway; doing it twice is the risk. | 2, 7 |
| Google outside GCP | Untouched. | none |
| SCIM | Not built. | none |
| Number of OIDC providers | Untouched. | none |
| Disabling the source (not in spec) | Disabling removes every `okta_sync` membership. A frozen membership would outlive a removal in Okta forever. Groups and their grants stay. | 2, 8 |
| Suspended and deprovisioned Okta users (not in spec) | Treated as gone: memberships removed. | 7 |

## Global Constraints

- **No comments in added or changed code.** The why goes in the PR description. Allowed: FastAPI route and model docstrings, Typer command docstrings, `# noqa: <code>` and `# type: ignore[<code>]`.
- **Postgres only.** New repository is `src/repositories/<name>_pg.py` with only a `PG` registry entry; schema changes are an Alembic revision only, no `src/db.py` step. On a DuckDB-backed instance every new route answers the typed `501` with `error == "requires_postgres_backend"`.
- **No new environment variable.** Settings are read with `get_value("group_sources", "okta", ...)` inside the function that uses them, on every call. The signing key is the vault row `group_sources/okta_signing_key`.
- **Config key names** must not contain `secret`, `token`, `password`, `passwd`, `api_key`, `private`, `credential` or `dsn`; the admin API masks such keys.
- **Outbound calls** go only to the admin-supplied Okta host, through `src.net.ssrf_safe_client.build_client(timeout=10, https_only=True, follow_redirects=False)`. No cloud-provider SDK.
- **Audit:** every write is `src.audit_helpers.log_safe(action="...")` with `action` passed by keyword and cataloged in `src/audit_events.py`. `result` is `"success"`, `"denied"` or starts with `"error"`.
- **Every new `/api/*` route** has a typed `response_model` or `status_code=204`, an entry in `POSTURE` or `READ_POSTURE`, an `_EXEMPT` entry, a line in `docs/api-reference.md` and smoke coverage.
- **Tests:** no `create_app()` in a function-scoped fixture; `from tests._cli import CliRunner`; Postgres tests live under `tests/db_pg/`.
- **Google behavior does not change.** Existing Google test files may change only import paths or patch targets, never an assertion.
- **Customer-neutral shipped files:** examples use `acme.okta.com` and `example.com`; no customer or deployment names.
- **UI:** American English copy, no emoji, `--ds-*` tokens only, no raw hex.
- **Local test runs:** `source .venv/bin/activate` first; run the named test files and `--lane impacted`; never the whole suite. CI runs the full suite on the pull request.
- **Git:** work in the worktree created for this plan, stage explicit paths (never `git add -A`), commit after each task.
- **Migration number:** `0184` is the next free revision at the time of writing. At integration time take the then-next number, rename the file and its test, and append the id to `migrations/shipped_revision_ids.txt`.

## Review Focus

Five conditions the spec implies and that are most likely to bite. Each has a test in the task that owns the code.

1. **Okta answers 429, a 5xx, or a group list longer than one page.** Nothing is deleted, a partial list is never written, every page is read. Tests in Task 6 (`test_rate_limit_is_unavailable`, `test_groups_are_read_across_pages`, `test_next_link_to_another_host_is_refused`) and Task 7 (`test_unavailable_keeps_memberships`).
2. **The Agnes email differs from the Okta login in case, or no Okta user has that login.** Match is case-insensitive; no hit means no binding and no groups, with one quiet outcome and no error spam. Tests in Task 7 (`test_login_match_ignores_case`, `test_no_okta_user_means_no_groups`).
3. **The Okta user is SUSPENDED or DEPROVISIONED but still exists.** Memberships are removed. Test in Task 7 (`test_suspended_user_loses_groups`).
4. **The admin rotates the key or changes the Okta domain while the source is enabled.** Refreshes become unavailable, nothing is deleted, and a binding made against the old domain is never used against the new one. Tests in Task 7 (`test_binding_from_another_domain_is_ignored`) and Task 8 (`test_changing_domain_disables_the_source`).
5. **An Okta group is named "Admin" or is Okta's built-in Everyone group, or an admin already created an Agnes group called `okta:<id>`.** None of these grants anything: built-in groups are skipped, an Okta group never maps to a system group, and a group not created by this source is never adopted. Tests in Task 7 (`test_okta_admin_group_grants_no_admin`, `test_builtin_groups_are_skipped`, `test_foreign_group_with_same_key_is_not_adopted`).

## File Structure

New files:

| Path | Responsibility |
| --- | --- |
| `src/models/group_sync_state.py` | SQLAlchemy model of the per-(user, source) clock and binding |
| `src/repositories/group_sync_state_pg.py` | Claim, clock, ordered snapshot write, binding, purge, stats |
| `migrations/versions/0184_group_sync_state.py` | Creates the table |
| `app/auth/group_sources/__init__.py` | Package marker |
| `app/auth/group_sources/types.py` | `ExternalGroup`, `Groups`, `Unavailable`, `UserGone` |
| `app/auth/group_sources/apply.py` | Generic write path for a fetched result |
| `app/auth/group_sources/okta_config.py` | Reads settings, validates the domain, reads the vault key |
| `app/auth/group_sources/okta_keys.py` | Key generation, public JWK, thumbprint |
| `app/auth/group_sources/okta_client.py` | Token with `private_key_jwt` and DPoP, user lookup, group listing |
| `app/auth/group_sources/okta.py` | The `okta_sync` source: binding, fetch, probe, engine registration |
| `app/api/admin_group_sources.py` | Admin REST endpoints |
| `cli/commands/admin_group_source.py` | `agnes admin group-source okta ...` |
| `tests/_fake_okta.py` | In-process Okta double that verifies signatures and DPoP proofs |
| `docs/auth-group-sources.md` | Operator documentation |

Modified files:

| Path | Change |
| --- | --- |
| `app/auth/group_resync.py` | Engine gains `SourceSpec` and a `source` parameter; Google is the first spec |
| `app/auth/router.py` | `POST /auth/refresh-groups` checks account origin |
| `app/api/admin.py` | `group_sources` section, fields, validator |
| `app/api/access.py` | `system:okta-sync` in `_SYNC_MANAGED_SENTINELS` |
| `app/main.py` | Router registration |
| `cli/commands/admin.py` | Sub-app registration |
| `app/web/templates/admin_server_config.html` | Group sources panel and its inline script |
| `src/models/__init__.py`, `src/repositories/__init__.py` | Model import, registry entry, factory |
| `scripts/migrate_duckdb_to_pg/__init__.py` | `_PK_COLUMNS` entry |
| `migrations/shipped_revision_ids.txt` | New revision id |
| `src/audit_events.py`, `src/audit_posture.py` | Catalog and posture entries |
| `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, parity sweep files | Classifications for the new routes |
| `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` | Regenerated |
| `docs/api-reference.md`, `docs/auth-groups.md`, `docs/on-prem-deployment.md`, `app/user_docs/admin-access.md`, `GLOSSARY.md`, `changelog.d/okta-group-source.md` | Documentation |

## Task order and parallel dispatch

```
T1 ─┬─ T2 ── T3 ─┬─ T4
    │            └──────┐
    └─ T5 ── T6 ────────┴─ T7 ── T8 ─┬─ T9
                                     ├─ T10
                                     └─ T11 ── T12 ── T13
```

- Run in parallel: `T2` with `T5 → T6`; then `T9`, `T10` and `T11` after `T8`.
- `T2` carries the migration. When integrating parallel worktrees, apply it last in its group and re-check the revision number.
- `T12` needs a person: it requires an Okta developer org.
- One agent per task. Each task ends with its own commit and an independently passing test file.

---

### Task 1: Baseline and regression net

Pins the Google behavior that Task 3 must not change, before anything is refactored.

**Files:**
- Create: `tests/db_pg/test_group_engine_characterization.py`

**Interfaces:**
- Consumes: today's `app.auth.group_resync.resync_user(user_id, email, *, min_age_seconds, trigger) -> str`.
- Produces: a passing characterization file that Task 3 runs unchanged.

- [ ] **Step 1: Record the green baseline**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_google_group_resync.py tests/test_group_sync.py tests/test_auth_refresh_groups.py \
  tests/test_google_group_self_heal.py tests/test_google_group_prefix_sync.py \
  tests/db_pg/test_google_group_resync_pg.py tests/db_pg/test_user_group_members_contract.py \
  tests/db_pg/test_sso_provider.py -q
```

Expected: all pass. Write the pass count into the PR description under "Baseline". If anything fails here, stop and report; do not continue on a red baseline.

- [ ] **Step 2: Record which engine internals the tests touch**

```bash
grep -rhoE "group_resync\.[A-Za-z_]+" tests | sort | uniq -c | sort -rn
```

Expected today: `schedule_if_stale`, `_next_due`, `_reset_for_tests`, `_inflight`, `resync_user`, `record_attempt`, `_background_resync`, `_ERROR_RETRY_SECONDS`. Every one of these names must still exist with the same meaning after Task 3.

- [ ] **Step 3: Write the characterization tests**

```python
from __future__ import annotations

import pytest
import sqlalchemy as sa


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")
    monkeypatch.delenv("AGNES_GOOGLE_GROUP_PREFIX", raising=False)
    monkeypatch.delenv("AGNES_GROUP_ADMIN_EMAIL", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    import app.auth.access as access_mod
    from app.auth import group_resync

    group_resync._reset_for_tests()
    access_mod._google_resync_last.clear()
    yield pg_engine_with_schema
    db_pg.dispose()


@pytest.fixture
def alice(pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    return {"id": "u-alice", "email": "alice@example.com"}


@pytest.fixture
def google(monkeypatch):
    import app.auth.group_sync as gs

    class _Google:
        def __init__(self) -> None:
            self.groups: list[str] = []
            self.calls = 0

    g = _Google()

    def fetch(email):
        g.calls += 1
        return list(g.groups)

    monkeypatch.setattr(gs, "fetch_user_groups", fetch)
    return g


def _google_groups(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == "google_sync"
    }


def _mark_google(user_id: str) -> None:
    from src.repositories import google_group_sync_state_repo

    google_group_sync_state_repo().mark_google_sign_in(user_id)


def _audit_rows(engine, action: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = :a ORDER BY timestamp"), {"a": action}
        ).fetchall()
    return [r[0] for r in rows]


def test_password_account_is_never_synced_from_google(pg_instance, alice, google):
    from app.auth import group_resync

    google.groups = ["team@example.com"]
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "not_google"
    assert google.calls == 0
    assert _google_groups(alice["id"]) == set()


def test_google_account_is_synced_and_audited(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "applied"
    assert _google_groups(alice["id"]) == {"team@example.com"}
    rows = _audit_rows(pg_instance, "auth.refresh_groups")
    assert rows == [{"trigger": "freshness", "added": ["team@example.com"], "removed": [], "denied": False}]


def test_empty_answer_keeps_memberships(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    google.groups = []
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "soft_failed"
    assert _google_groups(alice["id"]) == {"team@example.com"}


def test_second_call_inside_the_window_calls_nobody(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    first = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=900, trigger="freshness")
    second = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=900, trigger="freshness")
    assert (first, second) == ("applied", "fresh")
    assert google.calls == 1
```

- [ ] **Step 4: Run them on the current code**

Run: `.venv/bin/pytest tests/db_pg/test_group_engine_characterization.py -q`
Expected: 4 passed. These tests describe today's behavior; if one fails, the test is wrong, not the code. Fix the test until it passes without touching `app/`.

- [ ] **Step 5: Commit**

```bash
git add tests/db_pg/test_group_engine_characterization.py
git commit -m "test: pin Google group refresh behavior before generalizing the engine"
```

---

### Task 2: Sync-state table, model and repository

**Files:**
- Create: `src/models/group_sync_state.py`, `src/repositories/group_sync_state_pg.py`, `migrations/versions/0184_group_sync_state.py`
- Create: `tests/db_pg/test_group_sync_state_pg.py`, `tests/db_pg/test_alembic_0184_group_sync_state.py`
- Modify: `src/models/__init__.py`, `src/repositories/__init__.py`, `scripts/migrate_duckdb_to_pg/__init__.py`, `migrations/shipped_revision_ids.txt`

**Interfaces:**
- Consumes: nothing from other tasks.
- Produces, in `src.repositories.group_sync_state_pg`:
  - `class BindingConflictError(RuntimeError)`
  - `class GroupSyncStatePgRepository(engine)` with
    - `db_now() -> datetime`
    - `get(user_id: str, source: str) -> dict | None` — keys `user_id, source, attempted_at, synced_at, last_outcome, external_id, external_tenant, login_at_link, linked_at`
    - `claim(user_id: str, source: str, min_age_seconds: float) -> bool`
    - `record(user_id: str, source: str, outcome: str, *, applied: bool) -> None`
    - `apply_snapshot(user_id: str, source: str, group_ids: list[str], fetch_started_at: datetime, added_by: str) -> bool`
    - `link(user_id: str, source: str, *, external_id: str, external_tenant: str, login_at_link: str) -> None` — raises `BindingConflictError`
    - `unlink(user_id: str, source: str) -> bool`
    - `purge_source(source: str) -> int`
    - `stats(source: str) -> dict` — keys `bound_users, conflicts, last_success_at, last_failure_at, last_failure_outcome`
    - `list_bindings(source: str, *, only_conflicts: bool, limit: int, offset: int) -> list[dict]` — keys `user_id, email, external_id, login_at_link, last_outcome, attempted_at, synced_at`
  - `class BoundGroupSyncState(repo, source)` with `get(user_id)` and `claim(user_id, min_age_seconds)`
- Produces, in `src.repositories`: `group_sync_state_repo() -> GroupSyncStatePgRepository`.

- [ ] **Step 1: Write the failing repository tests**

`tests/db_pg/test_group_sync_state_pg.py`:

```python
from __future__ import annotations

import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa

SOURCE = "okta_sync"
ADDED_BY = "system:okta-sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    yield pg_engine_with_schema
    db_pg.dispose()


@pytest.fixture
def repo(pg_instance):
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo()


def _user(user_id: str, email: str) -> str:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=email, name=user_id)
    return user_id


def _group(name: str, created_by: str = ADDED_BY) -> str:
    from src.repositories import user_groups_repo

    return user_groups_repo().ensure(name, description=name, created_by=created_by)["id"]


def _memberships(user_id: str) -> set[tuple[str, str]]:
    from src.repositories import user_group_members_repo

    return {(r["name"], r["source"]) for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)}


def _age(engine, user_id: str, seconds: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE group_sync_state SET attempted_at = current_timestamp - make_interval(secs => :s) "
                "WHERE user_id = :u"
            ),
            {"u": user_id, "s": seconds},
        )


def test_claim_is_granted_once_per_window(pg_instance, repo):
    _user("u1", "u1@example.com")
    assert repo.claim("u1", SOURCE, 900) is True
    assert repo.claim("u1", SOURCE, 900) is False
    _age(pg_instance, "u1", 901)
    assert repo.claim("u1", SOURCE, 900) is True


def test_claims_of_two_sources_do_not_block_each_other(repo):
    _user("u1", "u1@example.com")
    assert repo.claim("u1", SOURCE, 900) is True
    assert repo.claim("u1", "other_sync", 900) is True


def test_only_one_of_two_concurrent_claims_wins(repo):
    _user("u1", "u1@example.com")
    barrier = threading.Barrier(2)
    results: list[bool] = []

    def run():
        barrier.wait()
        results.append(repo.claim("u1", SOURCE, 900))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, True]


def test_snapshot_replaces_only_its_own_source(repo):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    okta_a, okta_b = _group("okta:a"), _group("okta:b")
    google = _group("team@example.com", created_by="system:google-sync")
    manual = _group("Finance", created_by="admin1")
    members = user_group_members_repo()
    members.add_member("u1", google, "google_sync", "system:google-sync")
    members.add_member("u1", manual, "admin", "admin1")

    assert repo.apply_snapshot("u1", SOURCE, [okta_a, okta_b], repo.db_now(), ADDED_BY) is True
    assert repo.apply_snapshot("u1", SOURCE, [okta_b], repo.db_now(), ADDED_BY) is True

    assert _memberships("u1") == {
        ("okta:b", "okta_sync"),
        ("team@example.com", "google_sync"),
        ("Finance", "admin"),
    }


def test_older_snapshot_never_overwrites_a_newer_one(repo):
    _user("u1", "u1@example.com")
    okta_a, okta_b = _group("okta:a"), _group("okta:b")
    older = repo.db_now()
    newer = older + timedelta(seconds=5)
    assert repo.apply_snapshot("u1", SOURCE, [okta_b], newer, ADDED_BY) is True
    assert repo.apply_snapshot("u1", SOURCE, [okta_a], older, ADDED_BY) is False
    assert _memberships("u1") == {("okta:b", "okta_sync")}


def test_group_held_through_another_source_is_left_alone(repo):
    from src.repositories import user_group_members_repo

    _user("u1", "u1@example.com")
    shared = _group("okta:a")
    user_group_members_repo().add_member("u1", shared, "admin", "admin1")
    repo.apply_snapshot("u1", SOURCE, [shared], repo.db_now(), ADDED_BY)
    repo.apply_snapshot("u1", SOURCE, [], repo.db_now(), ADDED_BY)
    assert _memberships("u1") == {("okta:a", "admin")}


def test_record_moves_the_clock_and_keeps_the_last_success(repo):
    _user("u1", "u1@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    first = repo.get("u1", SOURCE)
    repo.record("u1", SOURCE, "unavailable:rate_limited", applied=False)
    second = repo.get("u1", SOURCE)
    assert second["last_outcome"] == "unavailable:rate_limited"
    assert second["synced_at"] == first["synced_at"]
    assert second["attempted_at"] >= first["attempted_at"]


def test_one_okta_user_binds_to_one_account(repo):
    from src.repositories.group_sync_state_pg import BindingConflictError

    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    with pytest.raises(BindingConflictError):
        repo.link("u2", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u2@example.com")
    repo.link("u2", SOURCE, external_id="00u1", external_tenant="other.okta.com", login_at_link="u2@example.com")
    assert repo.get("u1", SOURCE)["external_id"] == "00u1"


def test_unlink_clears_binding_and_memberships(repo):
    _user("u1", "u1@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.apply_snapshot("u1", SOURCE, [_group("okta:a")], repo.db_now(), ADDED_BY)
    assert repo.unlink("u1", SOURCE) is True
    row = repo.get("u1", SOURCE)
    assert row["external_id"] is None and row["attempted_at"] is None
    assert _memberships("u1") == set()
    assert repo.unlink("u-missing", SOURCE) is False


def test_purge_removes_memberships_and_blocks_in_flight_writes(repo):
    _user("u1", "u1@example.com")
    group = _group("okta:a")
    in_flight = repo.db_now()
    repo.apply_snapshot("u1", SOURCE, [group], in_flight, ADDED_BY)
    assert repo.purge_source(SOURCE) == 1
    assert _memberships("u1") == set()
    assert repo.apply_snapshot("u1", SOURCE, [group], in_flight, ADDED_BY) is False


def test_stats_and_binding_list(repo):
    _user("u1", "u1@example.com")
    _user("u2", "u2@example.com")
    repo.link("u1", SOURCE, external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.link("u2", SOURCE, external_id="00u2", external_tenant="acme.okta.com", login_at_link="u2@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    repo.record("u2", SOURCE, "conflict", applied=True)
    stats = repo.stats(SOURCE)
    assert stats["bound_users"] == 2 and stats["conflicts"] == 1 and stats["last_success_at"] is not None
    conflicts = repo.list_bindings(SOURCE, only_conflicts=True, limit=50, offset=0)
    assert [c["email"] for c in conflicts] == ["u2@example.com"]
    assert len(repo.list_bindings(SOURCE, only_conflicts=False, limit=50, offset=0)) == 2


def test_deleting_a_user_removes_its_state(pg_instance, repo):
    _user("u1", "u1@example.com")
    repo.record("u1", SOURCE, "applied", applied=True)
    with pg_instance.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
    assert repo.get("u1", SOURCE) is None
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_group_sync_state_pg.py -q`
Expected: FAIL with `ImportError: cannot import name 'group_sync_state_repo'`.

- [ ] **Step 3: Write the model**

`src/models/group_sync_state.py`:

```python
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, PrimaryKeyConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class GroupSyncState(Base):
    __tablename__ = "group_sync_state"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "source"),
        Index(
            "uq_group_sync_state_external",
            "source",
            "external_tenant",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    applied_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    external_tenant: Mapped[str | None] = mapped_column(String, nullable=True)
    login_at_link: Mapped[str | None] = mapped_column(String, nullable=True)
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
```

Register it in `src/models/__init__.py` exactly the way `GoogleGroupSyncState` is registered: one import line next to `from src.models.google_group_sync_state import GoogleGroupSyncState` and one `"GroupSyncState"` entry in `__all__`.

- [ ] **Step 4: Write the migration**

`migrations/versions/0184_group_sync_state.py`:

```python
"""Per-(user, source) group sync clock and directory binding.

PG-ONLY (A3 ratchet): Alembic is the only schema step, no src/db.py step.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0184_group_sync_state"
down_revision: str | None = "0183_artifact_search_reindex"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_sync_state",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(), nullable=True),
        sa.Column("applied_fetch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("external_tenant", sa.String(), nullable=True),
        sa.Column("login_at_link", sa.String(), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("user_id", "source"),
    )
    op.create_index(
        "uq_group_sync_state_external",
        "group_sync_state",
        ["source", "external_tenant", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_group_sync_state_external", table_name="group_sync_state")
    op.drop_table("group_sync_state")
```

The module docstring is allowed: Alembic prints it in `alembic history`. Append `0184_group_sync_state` as the last line of `migrations/shipped_revision_ids.txt`.

- [ ] **Step 5: Write the repository**

`src/repositories/group_sync_state_pg.py`:

```python
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

_COLUMNS = (
    "user_id, source, attempted_at, synced_at, last_outcome, "
    "external_id, external_tenant, login_at_link, linked_at"
)


class BindingConflictError(RuntimeError):
    pass


class GroupSyncStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def db_now(self) -> datetime:
        with self._engine.connect() as conn:
            return conn.execute(text("SELECT clock_timestamp()")).scalar_one()

    def get(self, user_id: str, source: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(f"SELECT {_COLUMNS} FROM group_sync_state WHERE user_id = :u AND source = :s"),
                    {"u": user_id, "s": source},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def claim(self, user_id: str, source: str, min_age_seconds: float) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source, attempted_at) "
                    "VALUES (:u, :s, current_timestamp) "
                    "ON CONFLICT (user_id, source) DO UPDATE SET attempted_at = current_timestamp "
                    "WHERE group_sync_state.attempted_at IS NULL "
                    "OR group_sync_state.attempted_at < current_timestamp - make_interval(secs => :age) "
                    "RETURNING user_id"
                ),
                {"u": user_id, "s": source, "age": float(min_age_seconds)},
            ).first()
        return row is not None

    def record(self, user_id: str, source: str, outcome: str, *, applied: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source, attempted_at, synced_at, last_outcome) "
                    "VALUES (:u, :s, current_timestamp, "
                    "CASE WHEN CAST(:applied AS boolean) THEN current_timestamp END, :o) "
                    "ON CONFLICT (user_id, source) DO UPDATE SET attempted_at = current_timestamp, "
                    "synced_at = CASE WHEN CAST(:applied AS boolean) THEN current_timestamp "
                    "ELSE group_sync_state.synced_at END, last_outcome = :o"
                ),
                {"u": user_id, "s": source, "o": outcome, "applied": applied},
            )

    def apply_snapshot(
        self, user_id: str, source: str, group_ids: list[str], fetch_started_at: datetime, added_by: str
    ) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO group_sync_state (user_id, source) VALUES (:u, :s) "
                    "ON CONFLICT (user_id, source) DO NOTHING"
                ),
                {"u": user_id, "s": source},
            )
            current = conn.execute(
                text("SELECT applied_fetch_at FROM group_sync_state WHERE user_id = :u AND source = :s FOR UPDATE"),
                {"u": user_id, "s": source},
            ).scalar_one_or_none()
            if current is not None and current > fetch_started_at:
                return False
            conn.execute(
                text("DELETE FROM user_group_members WHERE user_id = :u AND source = :s"),
                {"u": user_id, "s": source},
            )
            for group_id in group_ids:
                conn.execute(
                    text(
                        "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                        "VALUES (:u, :g, :s, :b) ON CONFLICT (user_id, group_id) DO NOTHING"
                    ),
                    {"u": user_id, "g": group_id, "s": source, "b": added_by},
                )
            conn.execute(
                text("UPDATE group_sync_state SET applied_fetch_at = :f WHERE user_id = :u AND source = :s"),
                {"f": fetch_started_at, "u": user_id, "s": source},
            )
        return True

    def link(self, user_id: str, source: str, *, external_id: str, external_tenant: str, login_at_link: str) -> None:
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO group_sync_state "
                        "(user_id, source, external_id, external_tenant, login_at_link, linked_at) "
                        "VALUES (:u, :s, :e, :t, :l, current_timestamp) "
                        "ON CONFLICT (user_id, source) DO UPDATE SET external_id = :e, external_tenant = :t, "
                        "login_at_link = :l, linked_at = current_timestamp"
                    ),
                    {"u": user_id, "s": source, "e": external_id, "t": external_tenant, "l": login_at_link},
                )
        except IntegrityError as exc:
            raise BindingConflictError(f"{source} identity is already bound to another account") from exc

    def unlink(self, user_id: str, source: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "UPDATE group_sync_state SET external_id = NULL, external_tenant = NULL, "
                    "login_at_link = NULL, linked_at = NULL, attempted_at = NULL, "
                    "applied_fetch_at = clock_timestamp(), last_outcome = 'unlinked' "
                    "WHERE user_id = :u AND source = :s RETURNING user_id"
                ),
                {"u": user_id, "s": source},
            ).first()
            if row is None:
                return False
            conn.execute(
                text("DELETE FROM user_group_members WHERE user_id = :u AND source = :s"),
                {"u": user_id, "s": source},
            )
        return True

    def purge_source(self, source: str) -> int:
        with self._engine.begin() as conn:
            removed = conn.execute(
                text("DELETE FROM user_group_members WHERE source = :s"), {"s": source}
            ).rowcount
            conn.execute(
                text(
                    "UPDATE group_sync_state SET applied_fetch_at = clock_timestamp(), attempted_at = NULL "
                    "WHERE source = :s"
                ),
                {"s": source},
            )
        return int(removed or 0)

    def stats(self, source: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            totals = (
                conn.execute(
                    text(
                        "SELECT count(*) FILTER (WHERE external_id IS NOT NULL) AS bound_users, "
                        "count(*) FILTER (WHERE last_outcome = 'conflict') AS conflicts, "
                        "max(synced_at) AS last_success_at FROM group_sync_state WHERE source = :s"
                    ),
                    {"s": source},
                )
                .mappings()
                .one()
            )
            failure = (
                conn.execute(
                    text(
                        "SELECT attempted_at, last_outcome FROM group_sync_state "
                        "WHERE source = :s AND last_outcome LIKE 'unavailable:%' "
                        "ORDER BY attempted_at DESC LIMIT 1"
                    ),
                    {"s": source},
                )
                .mappings()
                .first()
            )
        return {
            "bound_users": int(totals["bound_users"]),
            "conflicts": int(totals["conflicts"]),
            "last_success_at": totals["last_success_at"],
            "last_failure_at": failure["attempted_at"] if failure else None,
            "last_failure_outcome": failure["last_outcome"] if failure else None,
        }

    def list_bindings(self, source: str, *, only_conflicts: bool, limit: int, offset: int) -> list[dict[str, Any]]:
        condition = "AND s.last_outcome = 'conflict'" if only_conflicts else "AND s.external_id IS NOT NULL"
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT s.user_id, u.email, s.external_id, s.login_at_link, s.last_outcome, "
                        "s.attempted_at, s.synced_at FROM group_sync_state s JOIN users u ON u.id = s.user_id "
                        f"WHERE s.source = :s {condition} ORDER BY u.email LIMIT :limit OFFSET :offset"
                    ),
                    {"s": source, "limit": limit, "offset": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]


class BoundGroupSyncState:
    def __init__(self, repo: GroupSyncStatePgRepository, source: str) -> None:
        self._repo = repo
        self._source = source

    def get(self, user_id: str) -> dict[str, Any] | None:
        return self._repo.get(user_id, self._source)

    def claim(self, user_id: str, min_age_seconds: float) -> bool:
        return self._repo.claim(user_id, self._source, min_age_seconds)
```

The `condition` fragment is one of two fixed literals chosen by a boolean, never user input.

- [ ] **Step 6: Register the repository and the PK map**

In `src/repositories/__init__.py`, run `grep -n google_group_sync_state src/repositories/__init__.py` and mirror every occurrence for the new key:

```python
    "group_sync_state": {
        PG: ("src.repositories.group_sync_state_pg", "GroupSyncStatePgRepository"),
    },
```

```python
def group_sync_state_repo():
    return _build("group_sync_state")
```

plus `"group_sync_state_repo"` in `__all__`. In `scripts/migrate_duckdb_to_pg/__init__.py` add to `_PK_COLUMNS`:

```python
    "group_sync_state": ["user_id", "source"],
```

- [ ] **Step 7: Write the migration test**

`tests/db_pg/test_alembic_0184_group_sync_state.py`:

```python
from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0183_artifact_search_reindex"
_THIS = "0184_group_sync_state"
_TABLE = "group_sync_state"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_revision_id_fits_alembic_version():
    assert len(_THIS) <= 32


def test_upgrade_creates_the_table_and_downgrade_removes_it(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert _TABLE not in sa.inspect(pg_engine).get_table_names()

    command.upgrade(cfg, _THIS)
    inspector = sa.inspect(pg_engine)
    assert inspector.get_pk_constraint(_TABLE)["constrained_columns"] == ["user_id", "source"]
    indexes = {i["name"]: i for i in inspector.get_indexes(_TABLE)}
    assert indexes["uq_group_sync_state_external"]["unique"] is True
    assert "google_group_sync_state" in inspector.get_table_names()

    command.downgrade(cfg, _PREV)
    assert _TABLE not in sa.inspect(pg_engine).get_table_names()
```

- [ ] **Step 8: Run the tests and the guards this task touches**

```bash
.venv/bin/pytest tests/db_pg/test_group_sync_state_pg.py tests/db_pg/test_alembic_0184_group_sync_state.py \
  tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py \
  tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_alembic_revision_ratchet.py \
  tests/db_pg/test_alembic_roundtrip.py tests/db_pg/test_schema_parity.py tests/db_pg/test_data_migration.py \
  tests/test_backend_split_guard.py -q
```

Expected: all pass. `test_no_model_migration_drift` proves the model and the migration agree.

- [ ] **Step 9: Commit**

```bash
git add src/models/group_sync_state.py src/models/__init__.py src/repositories/group_sync_state_pg.py \
  src/repositories/__init__.py migrations/versions/0184_group_sync_state.py migrations/shipped_revision_ids.txt \
  scripts/migrate_duckdb_to_pg/__init__.py tests/db_pg/test_group_sync_state_pg.py \
  tests/db_pg/test_alembic_0184_group_sync_state.py
git commit -m "feat: per-source group sync state table and repository"
```

---

### Task 3: Generalize the refresh engine by source

The engine stays in `app/auth/group_resync.py` so every name the existing tests touch keeps working. Google becomes the first `SourceSpec`; nothing about its behavior changes.

**Files:**
- Modify: `app/auth/group_resync.py`
- Create: `app/auth/group_sources/__init__.py` (empty), `tests/db_pg/test_group_engine_sources_pg.py`, `tests/test_group_engine_sources.py`

**Interfaces:**
- Consumes: `BoundGroupSyncState`, `group_sync_state_repo()` from Task 2.
- Produces, in `app.auth.group_resync`:
  - `@dataclass(frozen=True) class SourceSpec` with fields `name: str`, `label: str`, `configured: Callable[[], bool]`, `state: Callable[[], Any]`, `eligible: Callable[[str, dict | None], bool]`, `ineligible_outcome: str`, `apply: Callable[[str, str], str]`, `synced_names: Callable[[str], set[str]]`, `audited_outcomes: frozenset[str]`, `audit_params: Callable[[str, list[str], list[str], str], dict]`
  - `register_source(spec: SourceSpec) -> None`
  - `resync_user(user_id, email, *, min_age_seconds, trigger, source="google_sync") -> str`
  - `account_syncs_from_google(user_id: str) -> bool`
  - `has_verified_sign_in(user_id: str) -> bool`

- [ ] **Step 1: Write the failing engine tests**

`tests/db_pg/test_group_engine_sources_pg.py`:

```python
from __future__ import annotations

import pytest
import sqlalchemy as sa

SOURCE = "fake_sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from app.auth import group_resync

    group_resync._reset_for_tests()
    yield pg_engine_with_schema
    group_resync._reset_for_tests()
    db_pg.dispose()


class _Fake:
    def __init__(self) -> None:
        self.groups: list[str] = []
        self.outcome = "applied"
        self.calls = 0
        self.raises = False
        self.is_configured = True
        self.is_eligible = True

    def spec(self):
        from app.auth.group_resync import SourceSpec
        from src.repositories import group_sync_state_repo, user_group_members_repo, user_groups_repo
        from src.repositories.group_sync_state_pg import BoundGroupSyncState

        def apply(user_id: str, email: str) -> str:
            self.calls += 1
            if self.raises:
                raise RuntimeError("boom")
            repo = group_sync_state_repo()
            ids = [user_groups_repo().ensure(g, description=g, created_by="system:fake")["id"] for g in self.groups]
            repo.apply_snapshot(user_id, SOURCE, ids, repo.db_now(), "system:fake")
            repo.record(user_id, SOURCE, self.outcome, applied=True)
            return self.outcome

        def names(user_id: str) -> set[str]:
            return {
                r["name"]
                for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
                if r["source"] == SOURCE
            }

        return SourceSpec(
            name=SOURCE,
            label="fake-group",
            configured=lambda: self.is_configured,
            state=lambda: BoundGroupSyncState(group_sync_state_repo(), SOURCE),
            eligible=lambda user_id, state: self.is_eligible,
            ineligible_outcome="not_eligible",
            apply=apply,
            synced_names=names,
            audited_outcomes=frozenset({"applied"}),
            audit_params=lambda trigger, added, removed, outcome: {
                "source": SOURCE,
                "trigger": trigger,
                "added": added,
                "removed": removed,
                "outcome": outcome,
            },
        )


@pytest.fixture
def fake(pg_instance):
    from app.auth import group_resync

    f = _Fake()
    group_resync.register_source(f.spec())
    return f


@pytest.fixture
def alice(pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    return {"id": "u-alice", "email": "alice@example.com", "kind": "human"}


def _audit(engine) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'auth.refresh_groups' ORDER BY timestamp")
        ).fetchall()
    return [r[0] for r in rows]


def test_a_registered_source_is_refreshed_and_audited(pg_instance, fake, alice):
    from app.auth import group_resync

    fake.groups = ["fake:a"]
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    assert outcome == "applied"
    assert _audit(pg_instance) == [
        {"source": SOURCE, "trigger": "freshness", "added": ["fake:a"], "removed": [], "outcome": "applied"}
    ]


def test_no_audit_row_when_nothing_changed(pg_instance, fake, alice):
    from app.auth import group_resync

    fake.groups = ["fake:a"]
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)
    assert len(_audit(pg_instance)) == 1


def test_second_call_inside_the_window_is_fresh(fake, alice):
    from app.auth import group_resync

    first = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    second = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    assert (first, second, fake.calls) == ("applied", "fresh", 1)


def test_ineligible_account_is_not_refreshed(fake, alice):
    from app.auth import group_resync

    fake.is_eligible = False
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert (outcome, fake.calls) == ("not_eligible", 0)


def test_inactive_account_is_not_refreshed(pg_instance, fake, alice):
    from app.auth import group_resync

    with pg_instance.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u-alice'"))
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert (outcome, fake.calls) == ("inactive", 0)


class _RecordingExecutor:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, fn, *args):
        self.submitted.append(args)


def test_request_path_schedules_only_configured_sources(monkeypatch, fake, alice):
    from app.auth import group_resync

    executor = _RecordingExecutor()
    monkeypatch.setattr(group_resync, "_get_executor", lambda: executor)
    assert group_resync.schedule_if_stale(alice) is True
    assert executor.submitted == [("u-alice", "alice@example.com", SOURCE)]
    assert group_resync.schedule_if_stale(alice) is False

    fake.is_configured = False
    group_resync._reset_for_tests()
    group_resync.register_source(fake.spec())
    assert group_resync.schedule_if_stale(alice) is False


def test_a_failing_source_is_retried_soon_and_does_not_block_others(monkeypatch, fake, alice):
    from app.auth import group_resync

    fake.raises = True
    group_resync._background_resync(alice["id"], alice["email"], SOURCE)
    fake.raises = False
    fake.groups = ["fake:a"]
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert outcome == "applied"


def test_non_human_and_agent_callers_are_never_scheduled(monkeypatch, fake):
    from app.auth import group_resync

    executor = _RecordingExecutor()
    monkeypatch.setattr(group_resync, "_get_executor", lambda: executor)
    assert group_resync.schedule_if_stale({"id": "s1", "email": "svc@example.com", "kind": "service"}) is False
    assert group_resync.schedule_if_stale({"id": "u1", "email": "a@example.com", "token_type": "agent_pat"}) is False
    assert group_resync.schedule_if_stale("not-a-dict") is False
    assert executor.submitted == []
```

`tests/test_group_engine_sources.py` (DuckDB backend, proves the typed fallback):

```python
from __future__ import annotations


def test_a_postgres_only_source_is_unsupported_on_duckdb(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGNES_DB_URL", raising=False)

    from app.auth import group_resync
    from app.auth.group_resync import SourceSpec
    from src.repositories import group_sync_state_repo

    group_resync._reset_for_tests()
    group_resync.register_source(
        SourceSpec(
            name="fake_sync",
            label="fake-group",
            configured=lambda: True,
            state=lambda: group_sync_state_repo(),
            eligible=lambda user_id, state: True,
            ineligible_outcome="not_eligible",
            apply=lambda user_id, email: "applied",
            synced_names=lambda user_id: set(),
            audited_outcomes=frozenset({"applied"}),
            audit_params=lambda trigger, added, removed, outcome: {},
        )
    )
    try:
        outcome = group_resync.resync_user(
            "u1", "u1@example.com", min_age_seconds=0, trigger="freshness", source="fake_sync"
        )
    finally:
        group_resync._reset_for_tests()
    assert outcome == "unsupported"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_group_engine_sources_pg.py tests/test_group_engine_sources.py -q`
Expected: FAIL with `ImportError: cannot import name 'SourceSpec'`.

- [ ] **Step 3: Add `SourceSpec`, the registry and per-source process state**

In `app/auth/group_resync.py`, add after the existing module-level state (`_executor`):

```python
@dataclass(frozen=True)
class SourceSpec:
    name: str
    label: str
    configured: Callable[[], bool]
    state: Callable[[], Any]
    eligible: Callable[[str, dict | None], bool]
    ineligible_outcome: str
    apply: Callable[[str, str], str]
    synced_names: Callable[[str], set[str]]
    audited_outcomes: frozenset[str]
    audit_params: Callable[[str, list[str], list[str], str], dict]


GOOGLE_SOURCE = "google_sync"
_extra_sources: dict[str, SourceSpec] = {}
_extra_state: dict[str, tuple[dict[str, float], set[str]]] = {}


def register_source(spec: SourceSpec) -> None:
    with _lock:
        _extra_sources[spec.name] = spec
        _extra_state.setdefault(spec.name, ({}, set()))


def _sources() -> dict[str, SourceSpec]:
    with _lock:
        registered = dict(_extra_sources)
    return {GOOGLE_SOURCE: _google_spec(), **registered}


def _process_state(source: str) -> tuple[dict[str, float], set[str]]:
    if source == GOOGLE_SOURCE:
        return _next_due, _inflight
    with _lock:
        return _extra_state.setdefault(source, ({}, set()))
```

Add `from collections.abc import Callable` and `from dataclasses import dataclass` to the imports. `_next_due` and `_inflight` stay the Google dictionaries, because existing tests read and write them directly.

- [ ] **Step 4: Rewrite scheduling and `resync_user` around a spec**

Replace `schedule_if_stale`, `_prune_expired`, `_background_resync`, `resync_user`, `_fetch_and_apply` and `_defer_until_window_ends` with:

```python
def schedule_if_stale(user: Any) -> bool:
    """Request-path hook. Schedules a background resync per configured source; never blocks."""
    if not isinstance(user, dict):
        return False
    user_id = user.get("id")
    email = user.get("email")
    if not user_id or not email:
        return False
    if (user.get("kind") or "human") != "human":
        return False
    if user.get("token_type") == "agent_pat":
        return False
    submitted = False
    for spec in _sources().values():
        if spec.configured() and _schedule(spec, user_id, email):
            submitted = True
    return submitted


def _schedule(spec: SourceSpec, user_id: str, email: str) -> bool:
    next_due, inflight = _process_state(spec.name)
    now = time.monotonic()
    with _lock:
        if user_id in inflight or now < next_due.get(user_id, 0.0):
            return False
        if len(next_due) >= _MAX_TRACKED_USERS:
            _prune_expired(now, next_due, inflight)
        inflight.add(user_id)
        next_due[user_id] = now + RESYNC_INTERVAL_SECONDS
    args = (user_id, email) if spec.name == GOOGLE_SOURCE else (user_id, email, spec.name)
    try:
        _get_executor().submit(_background_resync, *args)
    except Exception:  # noqa: BLE001
        with _lock:
            inflight.discard(user_id)
            next_due.pop(user_id, None)
        return False
    return True


def _prune_expired(now: float, next_due: dict[str, float] | None = None, inflight: set[str] | None = None) -> None:
    due = _next_due if next_due is None else next_due
    busy = _inflight if inflight is None else inflight
    for uid in [u for u, at in due.items() if at <= now and u not in busy]:
        del due[uid]


def _background_resync(user_id: str, email: str, source: str = GOOGLE_SOURCE) -> None:
    next_due, inflight = _process_state(source)
    label = _sources()[source].label if source in _sources() else source
    try:
        resync_user(user_id, email, min_age_seconds=RESYNC_INTERVAL_SECONDS, trigger="freshness", source=source)
    except Exception:
        logger.warning("%s resync failed for user %s", label, user_id, exc_info=True)
        with _lock:
            next_due[user_id] = time.monotonic() + _ERROR_RETRY_SECONDS
    finally:
        with _lock:
            inflight.discard(user_id)


def resync_user(
    user_id: str, email: str, *, min_age_seconds: float, trigger: str, source: str = GOOGLE_SOURCE
) -> str:
    from src.repositories import RequiresPostgresBackend, users_repo

    spec = _sources()[source]
    try:
        state_repo = spec.state()
    except RequiresPostgresBackend:
        return "unsupported"

    row = users_repo().get_by_id(user_id)
    if not row or row.get("active") is False or (row.get("kind") or "human") != "human":
        return "inactive"
    email = row.get("email") or ""
    if not email:
        return "inactive"
    if not spec.eligible(user_id, state_repo.get(user_id)):
        return spec.ineligible_outcome

    if not state_repo.claim(user_id, min_age_seconds) and (
        trigger != "self_heal" or _last_attempt_succeeded(state_repo.get(user_id))
    ):
        _defer_until_window_ends(user_id, state_repo, spec.name)
        return "fresh"

    return _fetch_and_apply(spec, user_id, email, trigger)


def _fetch_and_apply(spec: SourceSpec, user_id: str, email: str, trigger: str) -> str:
    before = spec.synced_names(user_id)
    outcome = spec.apply(user_id, email)
    if outcome in spec.audited_outcomes:
        after = spec.synced_names(user_id)
        added, removed = sorted(after - before), sorted(before - after)
        if added or removed:
            from src.audit_helpers import log_safe

            log_safe(
                user_id=user_id,
                action="auth.refresh_groups",
                resource=f"user:{user_id}",
                params=spec.audit_params(trigger, added, removed, outcome),
                result="success",
                client_kind="system",
            )
        logger.info("%s resync (%s): user=%s added=%s removed=%s", spec.label, trigger, user_id, added, removed)
    else:
        logger.info("%s resync (%s): user=%s outcome=%s", spec.label, trigger, user_id, outcome)
    return outcome
```

`_defer_until_window_ends(user_id, state_repo, source=GOOGLE_SOURCE)` keeps its body but writes into `_process_state(source)[0]` instead of `_next_due`.

Keep the docstrings of the replaced functions where they were; they explain behavior that still holds. Keep the existing log wording for Google by using `label="google-group"`.

- [ ] **Step 5: Define the Google spec and the two origin helpers**

Add at the bottom of `app/auth/group_resync.py`, above `_reset_for_tests`:

```python
def _google_apply(user_id: str, email: str) -> str:
    from app.auth.group_sync import apply_user_groups

    result = apply_user_groups(user_id, email, None, clear_on_denied=True)
    if result.applied:
        return "applied"
    if result.superseded:
        return "superseded"
    if result.denied:
        return "denied"
    return "soft_failed"


def _google_state() -> Any:
    from src.repositories import google_group_sync_state_repo

    return google_group_sync_state_repo()


def _google_spec() -> SourceSpec:
    return SourceSpec(
        name=GOOGLE_SOURCE,
        label="google-group",
        configured=google_sync_configured,
        state=_google_state,
        eligible=_is_google_user,
        ineligible_outcome="not_google",
        apply=_google_apply,
        synced_names=_google_sync_names,
        audited_outcomes=frozenset({"applied", "denied"}),
        audit_params=lambda trigger, added, removed, outcome: {
            "trigger": trigger,
            "added": added,
            "removed": removed,
            "denied": outcome == "denied",
        },
    )


def account_syncs_from_google(user_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo

    try:
        state = google_group_sync_state_repo().get(user_id)
    except RequiresPostgresBackend:
        return True
    return _is_google_user(user_id, state)


def has_verified_sign_in(user_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo, user_external_identities_repo

    try:
        if _is_google_user(user_id, google_group_sync_state_repo().get(user_id)):
            return True
        return user_external_identities_repo().get_by_user_id(user_id) is not None
    except RequiresPostgresBackend:
        return False
```

Extend `_reset_for_tests` to also clear `_extra_sources` and `_extra_state`.

Today's `_fetch_and_apply` audits when `(result.applied or result.denied) and not result.superseded`. `_google_apply` returns `"superseded"` before `"denied"` only when `applied` is false, which matches: a superseded result is never audited.

- [ ] **Step 6: Run the new tests, the characterization tests and every existing Google suite**

```bash
.venv/bin/pytest tests/db_pg/test_group_engine_sources_pg.py tests/test_group_engine_sources.py \
  tests/db_pg/test_group_engine_characterization.py tests/test_google_group_resync.py tests/test_group_sync.py \
  tests/test_auth_refresh_groups.py tests/test_google_group_self_heal.py tests/test_google_group_prefix_sync.py \
  tests/db_pg/test_google_group_resync_pg.py -q
```

Expected: all pass, with the same pass count for the pre-existing files as the Task 1 baseline. If a pre-existing Google test fails, fix the engine, not the test.

- [ ] **Step 7: Commit**

```bash
git add app/auth/group_resync.py app/auth/group_sources/__init__.py \
  tests/db_pg/test_group_engine_sources_pg.py tests/test_group_engine_sources.py
git commit -m "refactor: group refresh engine takes a source; Google is the first one"
```

---

### Task 4: Close the account-origin gap in `POST /auth/refresh-groups`

Today the endpoint syncs Workspace groups for any caller whose email exists in Workspace, including a password account, and a successful sync then marks the account as Google.

**Files:**
- Modify: `app/auth/router.py` (function `refresh_groups`)
- Create: `tests/db_pg/test_refresh_groups_origin.py`

**Interfaces:**
- Consumes: `app.auth.group_resync.account_syncs_from_google(user_id) -> bool` from Task 3.
- Produces: `409` with `detail.error == "not_google_account"` for an account with no Google origin on Postgres. DuckDB instances keep today's behavior.

- [ ] **Step 1: Write the failing test**

`tests/db_pg/test_refresh_groups_origin.py`:

```python
from __future__ import annotations

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "team@example.com")
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    return client, admin_token


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _google_groups(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == "google_sync"
    }


ADMIN_ID = "admin1"


def test_account_without_google_origin_is_refused(env):
    client, admin_token = env
    resp = client.post("/auth/refresh-groups", headers=_h(admin_token))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["error"] == "not_google_account"
    assert _google_groups(ADMIN_ID) == set()


def test_account_with_google_origin_is_refreshed(env):
    from src.repositories import google_group_sync_state_repo

    client, admin_token = env
    google_group_sync_state_repo().mark_google_sign_in(ADMIN_ID)
    resp = client.post("/auth/refresh-groups", headers=_h(admin_token))
    assert resp.status_code == 200, resp.text
    assert _google_groups(ADMIN_ID) == {"team@example.com"}
```

`admin1` is the admin account `tests/db_pg/_parity_sweep_util.py::build_seeded_client` seeds.

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_refresh_groups_origin.py -q`
Expected: `test_account_without_google_origin_is_refused` FAILS with status 200.

- [ ] **Step 3: Add the check**

In `app/auth/router.py`, inside `refresh_groups`, directly after `from app.auth.group_sync import apply_user_groups`:

```python
    from app.auth.group_resync import account_syncs_from_google

    if not account_syncs_from_google(user["id"]):
        log_safe(
            user_id=user["id"],
            action="auth.refresh_groups",
            resource=f"user:{user['id']}",
            params={"trigger": "manual", "refused": "not_google_account"},
            result="denied",
        )
        raise HTTPException(
            status_code=409,
            detail={
                "error": "not_google_account",
                "message": "This account does not sign in with Google, so it has no Workspace groups to refresh. "
                "Sign in with Google once to link it.",
            },
        )
```

Import `log_safe` from `src.audit_helpers` at the top of the module if it is not imported yet.

- [ ] **Step 4: Run the new test and the existing endpoint tests**

Run: `.venv/bin/pytest tests/db_pg/test_refresh_groups_origin.py tests/test_auth_refresh_groups.py tests/test_audit_result_vocabulary.py -q`
Expected: all pass. The existing file runs on DuckDB, where `account_syncs_from_google` returns `True`.

- [ ] **Step 5: Check the CLI message**

Run: `grep -n "refresh-groups" -A 30 cli/commands/auth.py | head -60`
If the command prints only a generic failure for a non-200 answer, make it print `detail.message` when `detail` is a dict, and add this case to the CLI's existing test file for `refresh-groups` with a mocked 409 response asserting the message text is shown.

- [ ] **Step 6: Commit**

```bash
git add app/auth/router.py tests/db_pg/test_refresh_groups_origin.py cli/commands/auth.py
git commit -m "fix: refresh-groups refuses accounts that do not sign in with Google"
```

---

### Task 5: Okta settings, signing key and the `group_sources` config section

**Files:**
- Create: `app/auth/group_sources/types.py`, `app/auth/group_sources/okta_config.py`, `app/auth/group_sources/okta_keys.py`
- Create: `tests/test_okta_keys.py`, `tests/test_okta_config.py`, `tests/test_admin_group_sources_section.py`
- Modify: `app/api/admin.py`

**Interfaces:**
- Produces, in `app.auth.group_sources.types`:
  - `@dataclass(frozen=True) class ExternalGroup: key: str; label: str`
  - `@dataclass(frozen=True) class Groups: groups: tuple[ExternalGroup, ...]`
  - `@dataclass(frozen=True) class Unavailable: reason: str`
  - `@dataclass(frozen=True) class UserGone: conflict: bool = False`
  - `FetchResult = Groups | Unavailable | UserGone`
- Produces, in `app.auth.group_sources.okta_keys`: `generate_signing_key() -> str`, `public_jwk(signing_key_pem: str) -> dict`, `thumbprint(jwk: dict) -> str`.
- Produces, in `app.auth.group_sources.okta_config`: `SECTION = "group_sources"`, `VAULT_KEY = "group_sources/okta_signing_key"`, `@dataclass(frozen=True) class OktaConfig(enabled: bool, domain: str, client_id: str, group_prefix: str)` with property `complete`, `load() -> OktaConfig`, `domain_error(domain: str) -> str | None`, `signing_key_pem() -> str | None`.

- [ ] **Step 1: Write the failing tests**

`tests/test_okta_keys.py`:

```python
from __future__ import annotations

import json

import jwt
from jwt.algorithms import RSAAlgorithm


def test_generated_key_signs_and_its_public_jwk_verifies():
    from app.auth.group_sources import okta_keys

    pem = okta_keys.generate_signing_key()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----")
    jwk = okta_keys.public_jwk(pem)
    assert set(jwk) == {"kty", "n", "e", "kid", "use", "alg"}
    assert (jwk["kty"], jwk["use"], jwk["alg"]) == ("RSA", "sig", "RS256")
    token = jwt.encode({"sub": "x"}, pem, algorithm="RS256", headers={"kid": jwk["kid"]})
    public = RSAAlgorithm.from_jwk(json.dumps(jwk))
    assert jwt.decode(token, public, algorithms=["RS256"])["sub"] == "x"


def test_public_jwk_carries_no_private_material():
    from app.auth.group_sources import okta_keys

    jwk = okta_keys.public_jwk(okta_keys.generate_signing_key())
    assert not {"d", "p", "q", "dp", "dq", "qi"} & set(jwk)


def test_kid_is_stable_for_one_key_and_differs_between_keys():
    from app.auth.group_sources import okta_keys

    first, second = okta_keys.generate_signing_key(), okta_keys.generate_signing_key()
    assert okta_keys.public_jwk(first)["kid"] == okta_keys.public_jwk(first)["kid"]
    assert okta_keys.public_jwk(first)["kid"] != okta_keys.public_jwk(second)["kid"]


def test_thumbprint_matches_rfc7638_example():
    from app.auth.group_sources import okta_keys

    jwk = {
        "kty": "RSA",
        "n": "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tSoc_BJECPebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2QvzqY368QQMicAtaSqzs8KJZgnYb9c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6WeZu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzKnqDKgw",
        "e": "AQAB",
    }
    assert okta_keys.thumbprint(jwk) == "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"
```

`tests/test_okta_config.py`:

```python
from __future__ import annotations

import pytest


@pytest.mark.parametrize("domain", ["acme.okta.com", "acme.oktapreview.com", "login.acme-corp.example"])
def test_valid_domains(domain):
    from app.auth.group_sources.okta_config import domain_error

    assert domain_error(domain) is None


@pytest.mark.parametrize(
    "domain",
    [
        "",
        "https://acme.okta.com",
        "acme.okta.com/path",
        "acme.okta.com:8443",
        "user@acme.okta.com",
        "Acme.Okta.com",
        " acme.okta.com",
        "localhost",
        "10.0.0.5",
        "169.254.169.254",
        "acme..okta.com",
        "-acme.okta.com",
    ],
)
def test_invalid_domains(domain):
    from app.auth.group_sources.okta_config import domain_error

    assert domain_error(domain) is not None


def test_load_reads_settings_on_every_call(monkeypatch):
    from app.auth.group_sources import okta_config

    values = {"enabled": True, "domain": "ACME.okta.com ", "client_id": " 0oa1 ", "group_prefix": "agnes-"}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    cfg = okta_config.load()
    assert (cfg.enabled, cfg.domain, cfg.client_id, cfg.group_prefix) == (True, "acme.okta.com", "0oa1", "agnes-")
    assert cfg.complete is True
    values["enabled"] = False
    assert okta_config.load().enabled is False


def test_defaults_are_off_and_incomplete(monkeypatch):
    from app.auth.group_sources import okta_config

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    cfg = okta_config.load()
    assert (cfg.enabled, cfg.domain, cfg.client_id, cfg.group_prefix, cfg.complete) == (False, "", "", "", False)


def test_a_truthy_string_does_not_enable(monkeypatch):
    from app.auth.group_sources import okta_config

    monkeypatch.setattr(
        "app.instance_config.get_value", lambda *keys, default=None: "true" if keys[-1] == "enabled" else default
    )
    assert okta_config.load().enabled is False
```

`tests/test_admin_group_sources_section.py`:

```python
from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, okta: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"group_sources": {"okta": okta}}},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_section_is_declared():
    from app.api import admin

    assert "group_sources" in admin._STATIC_EDITABLE_SECTIONS
    assert admin._SECTION_BASELINE_EFFECT["group_sources"] == "live"
    fields = admin._KNOWN_FIELDS["group_sources"]["okta"]["fields"]
    assert set(fields) == {"enabled", "domain", "client_id", "group_prefix"}


def test_enabling_through_the_generic_editor_is_refused(seeded_app):
    resp = _post(seeded_app, {"enabled": True})
    assert resp.status_code == 422, resp.text
    assert "group-source okta enable" in str(resp.json()["detail"])


def test_bad_domain_is_refused(seeded_app):
    resp = _post(seeded_app, {"domain": "https://acme.okta.com"})
    assert resp.status_code == 422, resp.text


def test_unknown_key_is_refused(seeded_app):
    resp = _post(seeded_app, {"signing_key": "x"})
    assert resp.status_code == 422, resp.text


def test_valid_settings_are_saved_and_read_back(seeded_app):
    from app.auth.group_sources import okta_config

    resp = _post(seeded_app, {"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "agnes-"})
    assert resp.status_code == 200, resp.text
    cfg = okta_config.load()
    assert (cfg.domain, cfg.client_id, cfg.group_prefix, cfg.enabled) == ("acme.okta.com", "0oa1", "agnes-", False)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_okta_keys.py tests/test_okta_config.py tests/test_admin_group_sources_section.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.auth.group_sources.okta_keys'`.

- [ ] **Step 3: Write `types.py`**

```python
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExternalGroup:
    key: str
    label: str


@dataclass(frozen=True)
class Groups:
    groups: tuple[ExternalGroup, ...]


@dataclass(frozen=True)
class Unavailable:
    reason: str


@dataclass(frozen=True)
class UserGone:
    conflict: bool = False


FetchResult = Groups | Unavailable | UserGone
```

- [ ] **Step 4: Write `okta_keys.py`**

```python
from __future__ import annotations

import base64
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from jwt.algorithms import RSAAlgorithm


def generate_signing_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


def thumbprint(jwk: dict) -> str:
    canonical = json.dumps({"e": jwk["e"], "kty": jwk["kty"], "n": jwk["n"]}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()


def public_jwk(signing_key_pem: str) -> dict:
    key = load_pem_private_key(signing_key_pem.encode(), password=None)
    full = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk = {"kty": full["kty"], "n": full["n"], "e": full["e"]}
    return {**jwk, "kid": thumbprint(jwk), "use": "sig", "alg": "RS256"}
```

- [ ] **Step 5: Write `okta_config.py`**

```python
from __future__ import annotations

import re
from dataclasses import dataclass

SECTION = "group_sources"
VAULT_KEY = "group_sources/okta_signing_key"

_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_RE = re.compile(rf"^(?=.{{4,253}}$){_LABEL}(\.{_LABEL})+$")


def domain_error(domain: str) -> str | None:
    if not domain:
        return "The Okta domain is required, for example acme.okta.com."
    if domain != domain.strip().lower():
        return "The Okta domain must be lower-case with no spaces."
    if any(ch in domain for ch in ("/", ":", "@")):
        return "Enter the host name only, for example acme.okta.com."
    if not _DOMAIN_RE.match(domain):
        return "That is not a valid host name."
    if all(part.isdigit() for part in domain.split(".")):
        return "An IP address is not allowed."
    return None


@dataclass(frozen=True)
class OktaConfig:
    enabled: bool
    domain: str
    client_id: str
    group_prefix: str

    @property
    def complete(self) -> bool:
        return bool(self.client_id) and domain_error(self.domain) is None


def load() -> OktaConfig:
    from app import instance_config

    def text(key: str) -> str:
        return str(instance_config.get_value(SECTION, "okta", key, default="") or "").strip()

    return OktaConfig(
        enabled=instance_config.get_value(SECTION, "okta", "enabled", default=False) is True,
        domain=text("domain").lower(),
        client_id=text("client_id"),
        group_prefix=text("group_prefix"),
    )


def signing_key_pem() -> str | None:
    from src.repositories import system_secrets_repo

    return system_secrets_repo().get(VAULT_KEY)
```

`load()` calls `instance_config.get_value` through the module so the test's `monkeypatch.setattr("app.instance_config.get_value", ...)` takes effect.

- [ ] **Step 6: Declare the section in `app/api/admin.py`**

1. Add `"group_sources",` to `_STATIC_EDITABLE_SECTIONS`.
2. Add `"group_sources": "live",` to `_SECTION_BASELINE_EFFECT`.
3. Add to `_KNOWN_FIELDS`:

```python
    "group_sources": {
        "okta": {
            "kind": "object",
            "hint": (
                "Reads each user's groups from the Okta API. Set it up in the Group sources panel or with "
                "`agnes admin group-source okta`; the signing key lives in the vault and is never a field here."
            ),
            "fields": {
                "enabled": {"kind": "bool", "default": False, "hint": "Turned on by the panel after a passing test."},
                "domain": {"kind": "string", "default": "", "hint": "Okta host name, e.g. acme.okta.com."},
                "client_id": {"kind": "string", "default": "", "hint": "Client ID of the Okta API Services app."},
                "group_prefix": {
                    "kind": "string",
                    "default": "",
                    "hint": "Only Okta groups whose name starts with this are mirrored. Empty mirrors all.",
                },
            },
        },
    },
```

4. Add the validator next to `_validate_jira_section` and call it in `update_server_config` right after `_validate_jira_section(scrubbed_sections)`:

```python
_GROUP_SOURCES_OKTA_KEYS = frozenset({"enabled", "domain", "client_id", "group_prefix"})


def _validate_group_sources_section(sections: dict[str, dict[str, Any]]) -> None:
    section = sections.get("group_sources")
    if section is None:
        return
    unknown_sources = sorted(set(section) - {"okta"})
    if unknown_sources:
        raise HTTPException(status_code=422, detail=f"group_sources: unknown source {unknown_sources[0]!r}")
    okta = section.get("okta")
    if okta is None:
        return
    if not isinstance(okta, dict):
        raise HTTPException(status_code=422, detail="group_sources.okta must be a mapping")
    unknown = sorted(set(okta) - _GROUP_SOURCES_OKTA_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"group_sources.okta: unknown key {unknown[0]!r}; the signing key is managed with "
            "`agnes admin group-source okta new-key`",
        )
    from app.auth.group_sources import okta_config

    if okta.get("enabled") is True and not okta_config.load().enabled:
        raise HTTPException(
            status_code=422,
            detail="group_sources.okta.enabled: turn the source on with `agnes admin group-source okta enable` "
            "or the Group sources panel, which test the connection first",
        )
    if "enabled" in okta and not isinstance(okta["enabled"], bool):
        raise HTTPException(status_code=422, detail="group_sources.okta.enabled must be true or false")
    domain = okta.get("domain")
    if domain:
        problem = okta_config.domain_error(str(domain))
        if problem:
            raise HTTPException(status_code=422, detail=f"group_sources.okta.domain: {problem}")
    for key in ("client_id", "group_prefix"):
        if key in okta and not isinstance(okta[key], str):
            raise HTTPException(status_code=422, detail=f"group_sources.okta.{key} must be text")
```

- [ ] **Step 7: Run the tests and the section guards**

Run: `.venv/bin/pytest tests/test_okta_keys.py tests/test_okta_config.py tests/test_admin_group_sources_section.py tests/test_admin_configure_api.py tests/test_process_restart.py -q`
Expected: all pass. `test_every_editable_section_declares_its_fields` proves the declaration is complete.

- [ ] **Step 8: Commit**

```bash
git add app/auth/group_sources/types.py app/auth/group_sources/okta_config.py app/auth/group_sources/okta_keys.py \
  app/api/admin.py tests/test_okta_keys.py tests/test_okta_config.py tests/test_admin_group_sources_section.py
git commit -m "feat: Okta group source settings, signing key helpers and config section"
```

---

### Task 6: Okta client with `private_key_jwt` and DPoP, and the fake Okta

The fake verifies real signatures. A client that sends a wrong assertion, a wrong proof or a reused token fails against it the way it would against Okta.

**Files:**
- Create: `app/auth/group_sources/okta_client.py`, `tests/_fake_okta.py`, `tests/test_okta_client.py`

**Interfaces:**
- Consumes: `okta_keys.public_jwk`, `okta_keys.generate_signing_key` from Task 5.
- Produces, in `app.auth.group_sources.okta_client`:
  - `class OktaUnavailable(Exception)` with attribute `code: str`
  - `class OktaNotFound(Exception)`
  - `@dataclass(frozen=True) class OktaUser: id: str; login: str; status: str`
  - `@dataclass(frozen=True) class OktaGroup: id: str; name: str; type: str`
  - `class OktaClient(domain: str, client_id: str, signing_key_pem: str, *, http: httpx.Client | None = None)` with `find_by_login(login: str) -> list[OktaUser]`, `get_user(user_id: str) -> OktaUser`, `list_groups(user_id: str) -> list[OktaGroup]`
  - Codes carried by `OktaUnavailable`: `network`, `rate_limited`, `server_error`, `client_rejected`, `scope_not_granted`, `dpop_rejected`, `unauthorized`, `role_missing`, `bad_response`, `too_many_groups`
- Produces, in `tests._fake_okta`: `class FakeOkta` with fields `domain`, `client_id`, `public_jwk`, `granted_scopes`, `has_admin_role`, `dpop_required`, `page_size`, `rate_limited`, `fail_with`, `calls`, `nonce`, and methods `add_user(okta_id, login, status="ACTIVE")`, `set_groups(okta_id, [(group_id, name, type), ...])`, `client() -> httpx.Client`.

- [ ] **Step 1: Write the fake Okta**

`tests/_fake_okta.py`:

```python
from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx
import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _ec_thumbprint(jwk: dict) -> str:
    members = {"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"], "y": jwk["y"]}
    return _b64(hashlib.sha256(json.dumps(members, separators=(",", ":"), sort_keys=True).encode()).digest())


@dataclass
class FakeOkta:
    domain: str = "acme.okta.com"
    client_id: str = "0oaCLIENT"
    public_jwk: dict | None = None
    granted_scopes: set[str] = field(default_factory=lambda: {"okta.users.read"})
    has_admin_role: bool = True
    dpop_required: bool = True
    page_size: int = 200
    rate_limited: bool = False
    fail_with: int | None = None
    nonce: str = "nonce-1"
    users: dict[str, dict] = field(default_factory=dict)
    groups: dict[str, list[dict]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    tokens: dict[str, str | None] = field(default_factory=dict)

    def add_user(self, okta_id: str, login: str, status: str = "ACTIVE") -> None:
        self.users[okta_id] = {"id": okta_id, "status": status, "profile": {"login": login, "email": login}}

    def set_groups(self, okta_id: str, groups: list[tuple[str, str, str]]) -> None:
        self.groups[okta_id] = [{"id": gid, "type": gtype, "profile": {"name": name}} for gid, name, gtype in groups]

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        if request.url.host != self.domain or request.url.scheme != "https":
            return httpx.Response(599, json={"error": "wrong_host"})
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"errorCode": "E0000009"})
        if self.rate_limited:
            return httpx.Response(429, json={"errorCode": "E0000047"})
        if request.url.path == "/oauth2/v1/token":
            return self._token(request)
        return self._api(request)

    def _proof(self, proof: str, method: str, url: str, access_token: str | None) -> str | httpx.Response:
        try:
            header = jwt.get_unverified_header(proof)
            key = ECAlgorithm.from_jwk(json.dumps(header["jwk"]))
            claims = jwt.decode(proof, key, algorithms=["ES256"])
        except Exception:
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        well_formed = (
            header.get("typ") == "dpop+jwt"
            and claims.get("htm") == method
            and claims.get("htu") == url
            and abs(time.time() - claims.get("iat", 0)) < 300
            and bool(claims.get("jti"))
        )
        if not well_formed:
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        if claims.get("nonce") != self.nonce:
            return httpx.Response(400, json={"error": "use_dpop_nonce"}, headers={"DPoP-Nonce": self.nonce})
        if access_token is not None and claims.get("ath") != _b64(hashlib.sha256(access_token.encode()).digest()):
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        return _ec_thumbprint(header["jwk"])

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        token_url = f"https://{self.domain}/oauth2/v1/token"
        if "client_assertion" in str(request.url) or form.get("grant_type") != "client_credentials":
            return httpx.Response(400, json={"error": "invalid_request"})
        if form.get("client_assertion_type") != "urn:ietf:params:oauth:client-assertion-type:jwt-bearer":
            return httpx.Response(400, json={"error": "invalid_request"})
        try:
            key = RSAAlgorithm.from_jwk(json.dumps(self.public_jwk))
            claims = jwt.decode(form["client_assertion"], key, algorithms=["RS256"], audience=token_url)
        except Exception:
            return httpx.Response(401, json={"error": "invalid_client"})
        lifetime = claims.get("exp", 0) - claims.get("iat", 0)
        if claims.get("iss") != self.client_id or claims.get("sub") != self.client_id or not 0 < lifetime <= 3600:
            return httpx.Response(401, json={"error": "invalid_client"})
        requested = set(form.get("scope", "").split())
        if not requested or not requested <= self.granted_scopes:
            return httpx.Response(400, json={"error": "invalid_scope"})
        proof = request.headers.get("DPoP")
        if self.dpop_required and not proof:
            return httpx.Response(400, json={"error": "invalid_dpop_proof"})
        jkt = None
        if proof:
            checked = self._proof(proof, "POST", token_url, None)
            if isinstance(checked, httpx.Response):
                return checked
            jkt = checked
        token = uuid.uuid4().hex
        self.tokens[token] = jkt
        return httpx.Response(
            200,
            json={"access_token": token, "token_type": "DPoP" if jkt else "Bearer", "expires_in": 3600},
        )

    def _api(self, request: httpx.Request) -> httpx.Response:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if token not in self.tokens:
            return httpx.Response(401, json={"errorCode": "E0000011"})
        jkt = self.tokens[token]
        if jkt is None and scheme != "Bearer":
            return httpx.Response(401, json={"errorCode": "E0000011"})
        if jkt is not None:
            url = str(request.url.copy_with(query=None))
            checked = self._proof(request.headers.get("DPoP", ""), request.method, url, token)
            if isinstance(checked, httpx.Response):
                return httpx.Response(401, json=checked.json(), headers=dict(checked.headers))
            if scheme != "DPoP" or checked != jkt:
                return httpx.Response(401, json={"errorCode": "E0000011"})
        if not self.has_admin_role:
            return httpx.Response(403, json={"errorCode": "E0000006"})
        path = request.url.path
        if path == "/api/v1/users":
            wanted = request.url.params.get("filter", "")
            prefix, suffix = 'profile.login eq "', '"'
            if not (wanted.startswith(prefix) and wanted.endswith(suffix)):
                return httpx.Response(400, json={"errorCode": "E0000031"})
            login = wanted[len(prefix) : -len(suffix)].lower()
            return httpx.Response(200, json=[u for u in self.users.values() if u["profile"]["login"].lower() == login])
        parts = path.strip("/").split("/")
        if len(parts) == 5 and parts[:3] == ["api", "v1", "users"] and parts[4] == "groups":
            if parts[3] not in self.users:
                return httpx.Response(404, json={"errorCode": "E0000007"})
            every = self.groups.get(parts[3], [])
            start = int(request.url.params.get("after", "0"))
            page = every[start : start + self.page_size]
            headers = {}
            if start + self.page_size < len(every):
                next_url = f"https://{self.domain}{path}?after={start + self.page_size}&limit={self.page_size}"
                headers["Link"] = f'<{next_url}>; rel="next"'
            return httpx.Response(200, json=page, headers=headers)
        if len(parts) == 4 and parts[:3] == ["api", "v1", "users"]:
            user = self.users.get(parts[3])
            return httpx.Response(200, json=user) if user else httpx.Response(404, json={"errorCode": "E0000007"})
        return httpx.Response(404, json={"errorCode": "E0000007"})
```

- [ ] **Step 2: Write the failing client tests**

`tests/test_okta_client.py`:

```python
from __future__ import annotations

import pytest

from tests._fake_okta import FakeOkta


@pytest.fixture
def signing_key():
    from app.auth.group_sources import okta_keys

    return okta_keys.generate_signing_key()


@pytest.fixture
def okta(signing_key):
    from app.auth.group_sources import okta_keys

    fake = FakeOkta(public_jwk=okta_keys.public_jwk(signing_key))
    fake.add_user("00u1", "alice@example.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "Everyone", "BUILT_IN")])
    return fake


def _client(okta, signing_key, **kwargs):
    from app.auth.group_sources.okta_client import OktaClient

    return OktaClient(
        kwargs.get("domain", okta.domain), kwargs.get("client_id", okta.client_id), signing_key, http=okta.client()
    )


def test_lists_a_users_groups_with_dpop(okta, signing_key):
    client = _client(okta, signing_key)
    groups = client.list_groups("00u1")
    assert [(g.id, g.name, g.type) for g in groups] == [
        ("00g1", "agnes-finance", "OKTA_GROUP"),
        ("00g2", "Everyone", "BUILT_IN"),
    ]
    assert okta.calls.count("POST /oauth2/v1/token") == 2


def test_token_is_reused_across_calls(okta, signing_key):
    client = _client(okta, signing_key)
    client.list_groups("00u1")
    client.get_user("00u1")
    assert okta.calls.count("POST /oauth2/v1/token") == 2


def test_works_when_dpop_is_not_required(okta, signing_key):
    okta.dpop_required = False
    client = _client(okta, signing_key)
    assert client.get_user("00u1").status == "ACTIVE"


def test_a_rotated_nonce_is_picked_up(okta, signing_key):
    client = _client(okta, signing_key)
    client.get_user("00u1")
    okta.nonce = "nonce-2"
    assert client.get_user("00u1").id == "00u1"


def test_find_by_login_ignores_case_and_returns_every_hit(okta, signing_key):
    okta.add_user("00u2", "Alice@Example.com")
    client = _client(okta, signing_key)
    assert sorted(u.id for u in client.find_by_login("ALICE@example.com")) == ["00u1", "00u2"]
    assert client.find_by_login("nobody@example.com") == []


def test_a_login_that_could_break_the_filter_is_never_sent(okta, signing_key):
    client = _client(okta, signing_key)
    assert client.find_by_login('a" or profile.login sw "') == []
    assert "GET /api/v1/users" not in okta.calls


def test_unknown_user_raises_not_found(okta, signing_key):
    from app.auth.group_sources.okta_client import OktaNotFound

    with pytest.raises(OktaNotFound):
        _client(okta, signing_key).get_user("00uMISSING")


def test_groups_are_read_across_pages(okta, signing_key):
    okta.page_size = 2
    okta.set_groups("00u1", [(f"00g{i}", f"agnes-{i}", "OKTA_GROUP") for i in range(5)])
    groups = _client(okta, signing_key).list_groups("00u1")
    assert [g.id for g in groups] == [f"00g{i}" for i in range(5)]


def test_next_link_to_another_host_is_refused(okta, signing_key, monkeypatch):
    from app.auth.group_sources.okta_client import OktaUnavailable

    okta.page_size = 1
    okta.set_groups("00u1", [("00g1", "a", "OKTA_GROUP"), ("00g2", "b", "OKTA_GROUP")])
    original = okta.handle

    def hostile(request):
        response = original(request)
        if "Link" in response.headers:
            response.headers["Link"] = '<https://evil.example.com/api/v1/users/00u1/groups?after=1>; rel="next"'
        return response

    monkeypatch.setattr(okta, "handle", hostile)
    with pytest.raises(OktaUnavailable) as raised:
        _client(okta, signing_key).list_groups("00u1")
    assert raised.value.code == "bad_response"
    assert all("evil" not in call for call in okta.calls)


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda o: setattr(o, "rate_limited", True), "rate_limited"),
        (lambda o: setattr(o, "fail_with", 503), "server_error"),
        (lambda o: setattr(o, "granted_scopes", set()), "scope_not_granted"),
        (lambda o: setattr(o, "has_admin_role", False), "role_missing"),
        (lambda o: setattr(o, "client_id", "0oaOTHER"), "client_rejected"),
    ],
)
def test_failures_map_to_codes(okta, signing_key, mutate, code):
    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    client = OktaClient(okta.domain, "0oaCLIENT", signing_key, http=okta.client())
    mutate(okta)
    with pytest.raises(OktaUnavailable) as raised:
        client.list_groups("00u1")
    assert raised.value.code == code


def test_rate_limit_is_unavailable(okta, signing_key):
    from app.auth.group_sources.okta_client import OktaUnavailable

    client = _client(okta, signing_key)
    client.get_user("00u1")
    okta.rate_limited = True
    with pytest.raises(OktaUnavailable) as raised:
        client.list_groups("00u1")
    assert raised.value.code == "rate_limited"


def test_a_key_okta_does_not_know_is_rejected(okta):
    from app.auth.group_sources import okta_keys
    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    stranger = okta_keys.generate_signing_key()
    with pytest.raises(OktaUnavailable) as raised:
        OktaClient(okta.domain, okta.client_id, stranger, http=okta.client()).get_user("00u1")
    assert raised.value.code == "client_rejected"


def test_network_failure_is_unavailable(signing_key):
    import httpx

    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    def boom(request):
        raise httpx.ConnectError("down")

    http = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(OktaUnavailable) as raised:
        OktaClient("acme.okta.com", "0oaCLIENT", signing_key, http=http).get_user("00u1")
    assert raised.value.code == "network"


def test_nothing_secret_reaches_the_logs_or_the_url(okta, signing_key, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    client = _client(okta, signing_key)
    client.list_groups("00u1")
    text = caplog.text
    body_marker = signing_key.splitlines()[1]
    assert body_marker not in text
    assert all(token not in text for token in okta.tokens)
    assert all("client_assertion" not in call and "access_token" not in call for call in okta.calls)
```

- [ ] **Step 3: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_okta_client.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.auth.group_sources.okta_client'`.

- [ ] **Step 4: Write the client**

`app/auth/group_sources/okta_client.py`:

```python
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from app.auth.group_sources import okta_keys

SCOPE = "okta.users.read"
_MAX_PAGES = 50
_NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')
_TOKEN_ERRORS = {
    "invalid_client": "client_rejected",
    "invalid_scope": "scope_not_granted",
    "invalid_dpop_proof": "dpop_rejected",
    "use_dpop_nonce": "dpop_rejected",
}


class OktaUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OktaNotFound(Exception):
    pass


@dataclass(frozen=True)
class OktaUser:
    id: str
    login: str
    status: str


@dataclass(frozen=True)
class OktaGroup:
    id: str
    name: str
    type: str


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error") or "") if isinstance(body, dict) else ""


class OktaClient:
    def __init__(
        self, domain: str, client_id: str, signing_key_pem: str, *, http: httpx.Client | None = None
    ) -> None:
        self._host = domain
        self._base = f"https://{domain}"
        self._client_id = client_id
        self._signing_key = signing_key_pem
        self._kid = okta_keys.public_jwk(signing_key_pem)["kid"]
        self._http = http
        self._dpop_key = ec.generate_private_key(ec.SECP256R1())
        jwk = json.loads(ECAlgorithm.to_jwk(self._dpop_key.public_key()))
        self._dpop_jwk = {"kty": jwk["kty"], "crv": jwk["crv"], "x": jwk["x"], "y": jwk["y"]}
        self._nonce: str | None = None
        self._access: str | None = None
        self._scheme = "Bearer"
        self._expires = 0.0
        self._lock = threading.Lock()

    def _client(self) -> httpx.Client:
        if self._http is None:
            from src.net.ssrf_safe_client import build_client

            self._http = build_client(timeout=10, https_only=True, follow_redirects=False)
        return self._http

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            return self._client().request(method, url, **kwargs)
        except Exception as exc:
            raise OktaUnavailable("network") from exc

    def _proof(self, method: str, url: str, access_token: str | None = None) -> str:
        claims: dict = {"htm": method, "htu": url, "iat": int(time.time()), "jti": uuid.uuid4().hex}
        if self._nonce:
            claims["nonce"] = self._nonce
        if access_token is not None:
            claims["ath"] = _b64(hashlib.sha256(access_token.encode()).digest())
        return jwt.encode(
            claims, self._dpop_key, algorithm="ES256", headers={"typ": "dpop+jwt", "jwk": self._dpop_jwk}
        )

    def _token(self) -> tuple[str, str]:
        with self._lock:
            if self._access and time.time() < self._expires - 60:
                return self._scheme, self._access
            url = f"{self._base}/oauth2/v1/token"
            response = None
            for _ in range(2):
                now = int(time.time())
                assertion = jwt.encode(
                    {
                        "iss": self._client_id,
                        "sub": self._client_id,
                        "aud": url,
                        "iat": now,
                        "exp": now + 300,
                        "jti": uuid.uuid4().hex,
                    },
                    self._signing_key,
                    algorithm="RS256",
                    headers={"kid": self._kid},
                )
                response = self._send(
                    "POST",
                    url,
                    data={
                        "grant_type": "client_credentials",
                        "scope": SCOPE,
                        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                        "client_assertion": assertion,
                    },
                    headers={"Accept": "application/json", "DPoP": self._proof("POST", url)},
                )
                fresh_nonce = response.headers.get("DPoP-Nonce")
                if response.status_code == 400 and _error(response) == "use_dpop_nonce" and fresh_nonce:
                    self._nonce = fresh_nonce
                    continue
                break
            self._raise_for_transport(response)
            if response.status_code != 200:
                raise OktaUnavailable(_TOKEN_ERRORS.get(_error(response), "unauthorized"))
            try:
                body = response.json()
                self._access = str(body["access_token"])
                self._scheme = "DPoP" if str(body.get("token_type", "")).lower() == "dpop" else "Bearer"
                self._expires = time.time() + float(body.get("expires_in", 3600))
            except (ValueError, KeyError, TypeError) as exc:
                raise OktaUnavailable("bad_response") from exc
            return self._scheme, self._access

    @staticmethod
    def _raise_for_transport(response: httpx.Response) -> None:
        if response.status_code == 429:
            raise OktaUnavailable("rate_limited")
        if response.status_code >= 500:
            raise OktaUnavailable("server_error")

    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        url = f"{self._base}{path}"
        response = None
        for _ in range(2):
            scheme, access = self._token()
            headers = {"Accept": "application/json", "Authorization": f"{scheme} {access}"}
            if scheme == "DPoP":
                headers["DPoP"] = self._proof("GET", url, access)
            response = self._send("GET", url, params=params, headers=headers)
            fresh_nonce = response.headers.get("DPoP-Nonce")
            if response.status_code == 401 and fresh_nonce and fresh_nonce != self._nonce:
                self._nonce = fresh_nonce
                continue
            break
        self._raise_for_transport(response)
        if response.status_code == 401:
            with self._lock:
                self._access = None
            raise OktaUnavailable("unauthorized")
        if response.status_code == 403:
            raise OktaUnavailable("role_missing")
        if response.status_code == 404:
            raise OktaNotFound(path)
        if response.status_code != 200:
            raise OktaUnavailable("bad_response")
        return response

    @staticmethod
    def _user(raw: dict) -> OktaUser:
        return OktaUser(
            id=str(raw["id"]), login=str(raw["profile"]["login"]), status=str(raw.get("status") or "")
        )

    def find_by_login(self, login: str) -> list[OktaUser]:
        if not login or '"' in login or "\\" in login:
            return []
        response = self._get("/api/v1/users", {"filter": f'profile.login eq "{login}"', "limit": "10"})
        try:
            users = [self._user(raw) for raw in response.json()]
        except (ValueError, KeyError, TypeError) as exc:
            raise OktaUnavailable("bad_response") from exc
        return [u for u in users if u.login.lower() == login.lower()]

    def get_user(self, user_id: str) -> OktaUser:
        response = self._get(f"/api/v1/users/{quote(user_id, safe='')}")
        try:
            return self._user(response.json())
        except (ValueError, KeyError, TypeError) as exc:
            raise OktaUnavailable("bad_response") from exc

    def list_groups(self, user_id: str) -> list[OktaGroup]:
        path = f"/api/v1/users/{quote(user_id, safe='')}/groups"
        params: dict = {"limit": "200"}
        groups: list[OktaGroup] = []
        for _ in range(_MAX_PAGES):
            response = self._get(path, params)
            try:
                for raw in response.json():
                    groups.append(
                        OktaGroup(id=str(raw["id"]), name=str(raw["profile"]["name"]), type=str(raw.get("type") or ""))
                    )
            except (ValueError, KeyError, TypeError) as exc:
                raise OktaUnavailable("bad_response") from exc
            match = _NEXT_LINK.search(response.headers.get("Link", ""))
            if not match:
                return groups
            target = urlparse(match.group(1))
            after = parse_qs(target.query).get("after", [""])[0]
            if target.scheme != "https" or target.hostname != self._host or target.path != path or not after:
                raise OktaUnavailable("bad_response")
            params = {"limit": "200", "after": after}
        raise OktaUnavailable("too_many_groups")
```

- [ ] **Step 5: Run the client tests**

Run: `.venv/bin/pytest tests/test_okta_client.py -q`
Expected: all pass. `test_lists_a_users_groups_with_dpop` asserts two token requests on purpose: the first is answered `use_dpop_nonce`, the second succeeds.

- [ ] **Step 6: Commit**

```bash
git add app/auth/group_sources/okta_client.py tests/_fake_okta.py tests/test_okta_client.py
git commit -m "feat: Okta client with private_key_jwt and DPoP, verified by a signing fake"
```

---

### Task 7: The `okta_sync` source

**Files:**
- Create: `app/auth/group_sources/apply.py`, `app/auth/group_sources/okta.py`, `tests/db_pg/test_okta_group_source_pg.py`
- Modify: `app/auth/group_resync.py` (register the Okta spec in `_sources()`), `app/api/access.py` (sentinel)

**Interfaces:**
- Consumes: `SourceSpec`, `has_verified_sign_in` (Task 3); `group_sync_state_repo`, `BoundGroupSyncState`, `BindingConflictError` (Task 2); `okta_config`, `types` (Task 5); `OktaClient`, `OktaUnavailable`, `OktaNotFound` (Task 6).
- Produces, in `app.auth.group_sources.apply`: `apply_fetch(source: str, added_by: str, user_id: str, result: FetchResult, fetch_started_at: datetime) -> str` returning `applied`, `superseded`, `unavailable`, `user_gone` or `conflict`.
- Produces, in `app.auth.group_sources.okta`:
  - `SOURCE = "okta_sync"`, `ADDED_BY = "system:okta-sync"`, `GONE_STATUSES = frozenset({"SUSPENDED", "DEPROVISIONED"})`
  - `configured() -> bool`
  - `fetch(user_id: str, email: str) -> FetchResult`
  - `spec() -> SourceSpec`
  - `@dataclass(frozen=True) class ProbeGroup(id: str, name: str, type: str, mirrored: bool)`
  - `@dataclass(frozen=True) class ProbeResult(ok: bool, error_code: str, okta_user_id: str, login: str, groups: tuple[ProbeGroup, ...])`
  - `probe(login: str, *, cfg: OktaConfig | None = None) -> ProbeResult`
  - `reset_clients() -> None` — drops cached clients, used after a key rotation
  - `set_client_factory(factory: Callable[[str, str, str], OktaClient] | None) -> None` for tests

- [ ] **Step 1: Write the failing tests**

`tests/db_pg/test_okta_group_source_pg.py`:

```python
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from tests._fake_okta import FakeOkta

SOURCE = "okta_sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from app.auth import group_resync
    from app.auth.group_sources import okta

    group_resync._reset_for_tests()
    yield pg_engine_with_schema
    okta.set_client_factory(None)
    group_resync._reset_for_tests()
    db_pg.dispose()


@pytest.fixture
def settings(monkeypatch):
    values = {"enabled": True, "domain": "acme.okta.com", "client_id": "0oaCLIENT", "group_prefix": ""}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    return values


@pytest.fixture
def okta_org(pg_instance, settings):
    from app.auth.group_sources import okta, okta_config, okta_keys
    from app.auth.group_sources.okta_client import OktaClient
    from src.repositories import system_secrets_repo

    pem = okta_keys.generate_signing_key()
    system_secrets_repo().upsert(okta_config.VAULT_KEY, pem)
    fake = FakeOkta(public_jwk=okta_keys.public_jwk(pem))
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    fake.add_user("00u1", "alice@example.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP")])
    return fake


@pytest.fixture
def alice(pg_instance):
    from src.repositories import google_group_sync_state_repo, users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    google_group_sync_state_repo().mark_google_sign_in("u-alice")
    return {"id": "u-alice", "email": "alice@example.com", "kind": "human"}


def _refresh(user) -> str:
    from app.auth import group_resync

    return group_resync.resync_user(user["id"], user["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)


def _groups(user_id: str) -> dict[str, str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]: r["description"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == SOURCE
    }


def _state(user_id: str) -> dict:
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo().get(user_id, SOURCE) or {}


def test_first_refresh_binds_by_login_and_writes_groups(okta_org, alice):
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}
    state = _state(alice["id"])
    assert (state["external_id"], state["external_tenant"], state["login_at_link"]) == (
        "00u1",
        "acme.okta.com",
        "alice@example.com",
    )


def test_later_refreshes_go_by_stored_id_not_by_login(okta_org, alice):
    _refresh(alice)
    okta_org.users["00u1"]["profile"]["login"] = "alice.renamed@example.com"
    okta_org.calls.clear()
    okta_org.set_groups("00u1", [("00g2", "agnes-sales", "OKTA_GROUP")])
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00g2": "agnes-sales"}
    assert "GET /api/v1/users" not in okta_org.calls


def test_login_match_ignores_case(okta_org, alice):
    okta_org.users["00u1"]["profile"]["login"] = "Alice@Example.COM"
    assert _refresh(alice) == "applied"
    assert _state(alice["id"])["external_id"] == "00u1"


def test_no_okta_user_means_no_groups(okta_org, alice):
    okta_org.users.clear()
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}
    assert _state(alice["id"]).get("external_id") is None


def test_two_okta_users_with_the_login_bind_nothing(okta_org, alice):
    okta_org.add_user("00u9", "ALICE@example.com")
    assert _refresh(alice) == "unavailable"
    assert _state(alice["id"])["last_outcome"] == "unavailable:ambiguous_login"
    assert _state(alice["id"]).get("external_id") is None


def test_empty_group_list_clears_memberships(okta_org, alice):
    _refresh(alice)
    okta_org.set_groups("00u1", [])
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {}


def test_unavailable_keeps_memberships(okta_org, alice):
    _refresh(alice)
    okta_org.rate_limited = True
    assert _refresh(alice) == "unavailable"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}
    assert _state(alice["id"])["last_outcome"] == "unavailable:rate_limited"


def test_suspended_user_loses_groups(okta_org, alice):
    _refresh(alice)
    okta_org.users["00u1"]["status"] = "SUSPENDED"
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}


def test_deleted_user_with_login_reused_is_a_conflict(okta_org, alice):
    _refresh(alice)
    del okta_org.users["00u1"]
    okta_org.add_user("00u2", "alice@example.com")
    okta_org.set_groups("00u2", [("00g7", "agnes-admins", "OKTA_GROUP")])
    assert _refresh(alice) == "conflict"
    assert _groups(alice["id"]) == {}
    assert _state(alice["id"])["external_id"] == "00u1"
    assert _refresh(alice) == "conflict"


def test_unlink_lets_the_account_rebind(okta_org, alice):
    from src.repositories import group_sync_state_repo

    _refresh(alice)
    del okta_org.users["00u1"]
    okta_org.add_user("00u2", "alice@example.com")
    okta_org.set_groups("00u2", [("00g7", "agnes-admins", "OKTA_GROUP")])
    _refresh(alice)
    group_sync_state_repo().unlink(alice["id"], SOURCE)
    assert _refresh(alice) == "applied"
    assert _state(alice["id"])["external_id"] == "00u2"
    assert _groups(alice["id"]) == {"okta:00g7": "agnes-admins"}


def test_binding_from_another_domain_is_ignored(okta_org, alice, settings):
    _refresh(alice)
    settings["domain"] = "other.okta.com"
    okta_org.domain = "other.okta.com"
    okta_org.users.clear()
    okta_org.add_user("00uX", "alice@example.com")
    okta_org.set_groups("00uX", [("00gX", "agnes-other", "OKTA_GROUP")])
    assert _refresh(alice) == "applied"
    state = _state(alice["id"])
    assert (state["external_id"], state["external_tenant"]) == ("00uX", "other.okta.com")
    assert _groups(alice["id"]) == {"okta:00gX": "agnes-other"}


def test_prefix_filters_groups_case_insensitively(okta_org, alice, settings):
    settings["group_prefix"] = "Agnes-"
    okta_org.set_groups(
        "00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP"), ("00g3", "AGNES-ops", "APP_GROUP")]
    )
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance", "okta:00g3": "AGNES-ops"}


def test_builtin_groups_are_skipped(okta_org, alice):
    okta_org.set_groups("00u1", [("00g0", "Everyone", "BUILT_IN"), ("00g1", "agnes-finance", "OKTA_GROUP")])
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}


def test_okta_admin_group_grants_no_admin(okta_org, alice):
    from src.repositories import user_group_members_repo

    okta_org.set_groups("00u1", [("00gA", "Admin", "OKTA_GROUP")])
    _refresh(alice)
    names = {r["name"] for r in user_group_members_repo().list_groups_with_meta_for_user(alice["id"])}
    assert "okta:00gA" in names and "Admin" not in names


def test_foreign_group_with_same_key_is_not_adopted(okta_org, alice):
    from src.repositories import user_groups_repo

    user_groups_repo().create("okta:00g1", description="made by hand", created_by="admin1")
    _refresh(alice)
    assert _groups(alice["id"]) == {}


def test_renamed_okta_group_keeps_its_key_and_updates_its_label(okta_org, alice):
    _refresh(alice)
    okta_org.set_groups("00u1", [("00g1", "agnes-finance-emea", "OKTA_GROUP")])
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance-emea"}


def test_password_account_gets_nothing(okta_org, pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-bob", email="bob@example.com", name="Bob")
    okta_org.add_user("00uB", "bob@example.com")
    okta_org.set_groups("00uB", [("00g1", "agnes-finance", "OKTA_GROUP")])
    okta_org.calls.clear()
    assert _refresh({"id": "u-bob", "email": "bob@example.com"}) == "not_eligible"
    assert okta_org.calls == []


def test_one_okta_user_never_binds_to_two_accounts(okta_org, alice, pg_instance):
    from src.repositories import google_group_sync_state_repo, users_repo

    _refresh(alice)
    users_repo().create(id="u-twin", email="ALICE@example.com", name="Twin")
    google_group_sync_state_repo().mark_google_sign_in("u-twin")
    assert _refresh({"id": "u-twin", "email": "ALICE@example.com"}) == "unavailable"
    assert _state("u-twin")["last_outcome"] == "unavailable:binding_conflict"


def test_disabled_or_incomplete_source_is_not_configured(okta_org, settings):
    from app.auth.group_sources import okta

    assert okta.configured() is True
    settings["enabled"] = False
    assert okta.configured() is False
    settings["enabled"] = True
    settings["client_id"] = ""
    assert okta.configured() is False


def test_missing_key_is_unavailable_and_deletes_nothing(okta_org, alice):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    _refresh(alice)
    system_secrets_repo().delete(okta_config.VAULT_KEY)
    assert _refresh(alice) == "unavailable"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}


def test_google_memberships_are_untouched(okta_org, alice):
    from src.repositories import user_group_members_repo, user_groups_repo

    google = user_groups_repo().ensure("team@example.com", created_by="system:google-sync")["id"]
    user_group_members_repo().add_member(alice["id"], google, "google_sync", "system:google-sync")
    _refresh(alice)
    okta_org.set_groups("00u1", [])
    _refresh(alice)
    rows = user_group_members_repo().list_groups_with_meta_for_user(alice["id"])
    assert {(r["name"], r["source"]) for r in rows} == {("team@example.com", "google_sync")}


def test_request_path_schedules_okta_when_enabled(okta_org, alice, monkeypatch):
    from app.auth import group_resync

    submitted: list[tuple] = []

    class _Executor:
        def submit(self, fn, *args):
            submitted.append(args)

    monkeypatch.setattr(group_resync, "_get_executor", lambda: _Executor())
    assert group_resync.schedule_if_stale(alice) is True
    assert submitted == [("u-alice", "alice@example.com", SOURCE)]


def test_probe_reports_groups_without_writing(okta_org, alice, settings):
    from app.auth.group_sources import okta

    settings["group_prefix"] = "agnes-"
    okta_org.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP")])
    result = okta.probe("alice@example.com")
    assert (result.ok, result.okta_user_id) == (True, "00u1")
    assert [(g.name, g.mirrored) for g in result.groups] == [("agnes-finance", True), ("hr-all", False)]
    assert _groups(alice["id"]) == {} and _state(alice["id"]) == {}


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda o: setattr(o, "has_admin_role", False), "role_missing"),
        (lambda o: setattr(o, "granted_scopes", set()), "scope_not_granted"),
        (lambda o: o.users.clear(), "user_not_found"),
    ],
)
def test_probe_says_what_to_fix(okta_org, mutate, code):
    from app.auth.group_sources import okta

    mutate(okta_org)
    result = okta.probe("alice@example.com")
    assert (result.ok, result.error_code) == (False, code)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_okta_group_source_pg.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.auth.group_sources.okta'`.

- [ ] **Step 3: Write the generic write path**

`app/auth/group_sources/apply.py`:

```python
from __future__ import annotations

import logging
from datetime import datetime

from app.auth.group_sources.types import FetchResult, Unavailable, UserGone

logger = logging.getLogger(__name__)


def apply_fetch(source: str, added_by: str, user_id: str, result: FetchResult, fetch_started_at: datetime) -> str:
    from src.repositories import group_sync_state_repo, user_groups_repo

    repo = group_sync_state_repo()
    if isinstance(result, Unavailable):
        repo.record(user_id, source, f"unavailable:{result.reason}", applied=False)
        return "unavailable"
    if isinstance(result, UserGone):
        outcome = "conflict" if result.conflict else "user_gone"
        if not repo.apply_snapshot(user_id, source, [], fetch_started_at, added_by):
            return "superseded"
        repo.record(user_id, source, outcome, applied=True)
        return outcome
    groups = user_groups_repo()
    group_ids: list[str] = []
    for group in result.groups:
        row = groups.ensure(group.key, description=group.label, created_by=added_by)
        if row.get("created_by") != added_by:
            logger.warning("%s: group %s exists but was not created by this source; skipped", source, group.key)
            continue
        if (row.get("description") or "") != group.label:
            groups.update(row["id"], description=group.label)
        group_ids.append(row["id"])
    if not repo.apply_snapshot(user_id, source, group_ids, fetch_started_at, added_by):
        return "superseded"
    repo.record(user_id, source, "applied", applied=True)
    return "applied"
```

- [ ] **Step 4: Write the source**

`app/auth/group_sources/okta.py`:

```python
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from app.auth.group_sources import okta_config
from app.auth.group_sources.okta_client import OktaClient, OktaNotFound, OktaUnavailable
from app.auth.group_sources.okta_config import OktaConfig
from app.auth.group_sources.types import ExternalGroup, FetchResult, Groups, Unavailable, UserGone

SOURCE = "okta_sync"
ADDED_BY = "system:okta-sync"
GONE_STATUSES = frozenset({"SUSPENDED", "DEPROVISIONED"})

_lock = threading.Lock()
_factory: Callable[[str, str, str], OktaClient] | None = None
_clients: dict[tuple[str, str, str], OktaClient] = {}


@dataclass(frozen=True)
class ProbeGroup:
    id: str
    name: str
    type: str
    mirrored: bool


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    error_code: str
    okta_user_id: str
    login: str
    groups: tuple[ProbeGroup, ...]


def set_client_factory(factory: Callable[[str, str, str], OktaClient] | None) -> None:
    global _factory
    with _lock:
        _factory = factory
        _clients.clear()


def reset_clients() -> None:
    with _lock:
        _clients.clear()


def _client(cfg: OktaConfig, signing_key: str) -> OktaClient:
    from app.auth.group_sources import okta_keys

    key = (cfg.domain, cfg.client_id, okta_keys.public_jwk(signing_key)["kid"])
    with _lock:
        client = _clients.get(key)
        if client is None:
            _clients.clear()
            build = _factory or OktaClient
            client = build(cfg.domain, cfg.client_id, signing_key)
            _clients[key] = client
        return client


def configured() -> bool:
    cfg = okta_config.load()
    return cfg.enabled and cfg.complete


def _mirrored(cfg: OktaConfig, name: str, group_type: str) -> bool:
    return group_type != "BUILT_IN" and name.lower().startswith(cfg.group_prefix.lower())


def fetch(user_id: str, email: str) -> FetchResult:
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BindingConflictError

    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.enabled and cfg.complete else None
    if not signing_key:
        return Unavailable("not_configured")
    repo = group_sync_state_repo()
    state = repo.get(user_id, SOURCE) or {}
    bound_id = state.get("external_id") if state.get("external_tenant") == cfg.domain else None
    try:
        client = _client(cfg, signing_key)
        if bound_id is None:
            hits = client.find_by_login(email)
            if not hits:
                return UserGone()
            if len(hits) > 1:
                return Unavailable("ambiguous_login")
            okta_user = hits[0]
            try:
                repo.link(
                    user_id,
                    SOURCE,
                    external_id=okta_user.id,
                    external_tenant=cfg.domain,
                    login_at_link=okta_user.login,
                )
            except BindingConflictError:
                return Unavailable("binding_conflict")
        else:
            try:
                okta_user = client.get_user(bound_id)
            except OktaNotFound:
                return UserGone(conflict=bool(client.find_by_login(email)))
        if okta_user.status in GONE_STATUSES:
            return UserGone()
        try:
            groups = client.list_groups(okta_user.id)
        except OktaNotFound:
            return UserGone()
    except OktaUnavailable as exc:
        return Unavailable(exc.code)
    return Groups(
        tuple(
            ExternalGroup(key=f"okta:{g.id}", label=g.name) for g in groups if _mirrored(cfg, g.name, g.type)
        )
    )


def _apply(user_id: str, email: str) -> str:
    from app.auth.group_sources.apply import apply_fetch
    from src.repositories import group_sync_state_repo

    started = group_sync_state_repo().db_now()
    return apply_fetch(SOURCE, ADDED_BY, user_id, fetch(user_id, email), started)


def _synced_names(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        row["name"]
        for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if row.get("source") == SOURCE
    }


def _state():
    from src.repositories import group_sync_state_repo
    from src.repositories.group_sync_state_pg import BoundGroupSyncState

    return BoundGroupSyncState(group_sync_state_repo(), SOURCE)


def _eligible(user_id: str, state: dict | None) -> bool:
    from app.auth.group_resync import has_verified_sign_in

    return has_verified_sign_in(user_id)


def spec():
    from app.auth.group_resync import SourceSpec

    return SourceSpec(
        name=SOURCE,
        label="okta-group",
        configured=configured,
        state=_state,
        eligible=_eligible,
        ineligible_outcome="not_eligible",
        apply=_apply,
        synced_names=_synced_names,
        audited_outcomes=frozenset({"applied", "user_gone", "conflict"}),
        audit_params=lambda trigger, added, removed, outcome: {
            "source": SOURCE,
            "trigger": trigger,
            "added": added,
            "removed": removed,
            "outcome": outcome,
        },
    )


def probe(login: str, *, cfg: OktaConfig | None = None) -> ProbeResult:
    cfg = cfg or okta_config.load()
    signing_key = okta_config.signing_key_pem() if cfg.complete else None
    if not signing_key:
        return ProbeResult(False, "not_configured", "", login, ())
    try:
        client = _client(cfg, signing_key)
        hits = client.find_by_login(login)
        if not hits:
            return ProbeResult(False, "user_not_found", "", login, ())
        if len(hits) > 1:
            return ProbeResult(False, "ambiguous_login", "", login, ())
        groups = client.list_groups(hits[0].id)
    except OktaUnavailable as exc:
        return ProbeResult(False, exc.code, "", login, ())
    except OktaNotFound:
        return ProbeResult(False, "user_not_found", "", login, ())
    return ProbeResult(
        True,
        "",
        hits[0].id,
        hits[0].login,
        tuple(ProbeGroup(g.id, g.name, g.type, _mirrored(cfg, g.name, g.type)) for g in groups),
    )
```

- [ ] **Step 5: Register the source in the engine and mark its groups read-only**

In `app/auth/group_resync.py`, change `_sources()` to:

```python
def _sources() -> dict[str, SourceSpec]:
    from app.auth.group_sources import okta

    with _lock:
        registered = dict(_extra_sources)
    return {GOOGLE_SOURCE: _google_spec(), okta.SOURCE: okta.spec(), **registered}
```

In `app/api/access.py`, add to `_SYNC_MANAGED_SENTINELS`:

```python
    "system:okta-sync": ("okta_managed_readonly", "Okta group sync", "the Okta admin console"),
```

- [ ] **Step 6: Run the source tests, the engine tests and the Google suites**

```bash
.venv/bin/pytest tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_group_engine_sources_pg.py \
  tests/test_group_engine_sources.py tests/db_pg/test_group_engine_characterization.py \
  tests/test_google_group_resync.py tests/db_pg/test_google_group_resync_pg.py tests/test_google_group_self_heal.py -q
```

Expected: all pass. A Google-only instance sees no change because `okta.configured()` is false without settings.

- [ ] **Step 7: Commit**

```bash
git add app/auth/group_sources/apply.py app/auth/group_sources/okta.py app/auth/group_resync.py \
  app/api/access.py tests/db_pg/test_okta_group_source_pg.py
git commit -m "feat: okta_sync group source with stable ID binding"
```

---

### Task 8: Admin REST API

**Files:**
- Create: `app/api/admin_group_sources.py`, `tests/db_pg/test_admin_group_sources_api.py`
- Modify: `app/main.py`, `src/audit_events.py`, `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`, `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py`, `docs/api-reference.md`, `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- Consumes: everything produced by Tasks 2, 5 and 7.
- Produces these routes under `/api/admin/group-sources/okta`, all `require_admin`:

| Method and path | Body | Answer | Audit action |
| --- | --- | --- | --- |
| `GET ""` | none | `OktaSourceStatus` | `group_source.read` |
| `PUT "/config"` | `OktaConfigBody(domain, client_id, group_prefix="")` | `OktaSourceStatus` | `group_source.config_update` |
| `POST "/key"` | none | `OktaSourceStatus` | `group_source.key_rotate` |
| `POST "/test"` | `OktaTestBody(login: str | None)` | `OktaTestResult` | `group_source.test` |
| `POST "/enable"` | none | `OktaTestResult` | `group_source.enable` |
| `POST "/disable"` | none | `OktaDisableResult(removed_memberships: int)` | `group_source.disable` |
| `GET "/bindings"` | query `only_conflicts`, `limit`, `offset` | `OktaBindings(bindings: list[OktaBinding])` | `group_source.bindings_read` |
| `DELETE "/bindings/{user_id}"` | none | 204 | `group_source.binding_unlink` |

- `OktaSourceStatus` fields: `enabled: bool`, `domain: str`, `client_id: str`, `group_prefix: str`, `key_present: bool`, `public_jwk: dict | None`, `vault_ready: bool`, `bound_users: int`, `conflicts: int`, `last_success_at: datetime | None`, `last_failure_at: datetime | None`, `last_failure_outcome: str | None`, `it_request: str`.
- `OktaTestResult` fields: `ok: bool`, `enabled: bool`, `error_code: str`, `hint: str`, `okta_user_id: str`, `login: str`, `groups: list[OktaTestGroup]`; `OktaTestGroup` fields `id, name, type, mirrored`.
- `OktaBinding` fields: `user_id, email, external_id, login_at_link, last_outcome, attempted_at, synced_at`.

- [ ] **Step 1: Write the failing API tests**

`tests/db_pg/test_admin_group_sources_api.py`:

```python
from __future__ import annotations

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from tests._fake_okta import FakeOkta
from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/admin/group-sources/okta"
ADMIN_EMAIL = "admin@test.com"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app.auth.jwt import create_access_token

    yield client, admin_token, create_access_token("analyst1", "analyst@test.com"), pg_engine
    from app.auth.group_sources import okta

    okta.set_client_factory(None)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _connect_fake(client, admin_token) -> FakeOkta:
    from app.auth.group_sources import okta
    from app.auth.group_sources.okta_client import OktaClient

    public_jwk = client.post(f"{BASE}/key", headers=_h(admin_token)).json()["public_jwk"]
    fake = FakeOkta(public_jwk=public_jwk)
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    return fake


def _configure(client, admin_token, **overrides):
    body = {"domain": "acme.okta.com", "client_id": "0oaCLIENT", "group_prefix": ""}
    body.update(overrides)
    return client.put(f"{BASE}/config", json=body, headers=_h(admin_token))


def _actions(pg_engine) -> list[str]:
    with pg_engine.connect() as conn:
        return [r[0] for r in conn.execute(sa.text("SELECT action FROM audit_log ORDER BY timestamp")).fetchall()]


def test_admin_gate(env):
    client, admin_token, analyst_token, _ = env
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=_h(analyst_token)).status_code == 403
    assert client.get(BASE, headers=_h(admin_token)).status_code == 200


def test_unconfigured_status(env):
    client, admin_token, _, _ = env
    body = client.get(BASE, headers=_h(admin_token)).json()
    assert (body["enabled"], body["domain"], body["key_present"], body["public_jwk"]) == (False, "", False, None)
    assert body["vault_ready"] is True


def test_config_is_validated_and_saved(env):
    client, admin_token, _, pg_engine = env
    assert _configure(client, admin_token, domain="https://acme.okta.com").status_code == 422
    assert _configure(client, admin_token, client_id="").status_code == 422
    resp = _configure(client, admin_token, group_prefix="agnes-")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["domain"], resp.json()["group_prefix"]) == ("acme.okta.com", "agnes-")
    assert "group_source.config_update" in _actions(pg_engine)


def test_key_generation_returns_only_the_public_part(env):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    client, admin_token, _, pg_engine = env
    resp = client.post(f"{BASE}/key", headers=_h(admin_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["key_present"] is True and set(body["public_jwk"]) == {"kty", "n", "e", "kid", "use", "alg"}
    stored = system_secrets_repo().get(okta_config.VAULT_KEY)
    assert stored and stored.splitlines()[1] not in resp.text
    assert body["public_jwk"]["kid"] in body["it_request"]
    with pg_engine.connect() as conn:
        audit_text = str(conn.execute(sa.text("SELECT params FROM audit_log")).fetchall())
    assert stored.splitlines()[1] not in audit_text


def test_no_endpoint_ever_returns_the_signing_key(env):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    client, admin_token, _, _ = env
    _configure(client, admin_token)
    client.post(f"{BASE}/key", headers=_h(admin_token))
    marker = system_secrets_repo().get(okta_config.VAULT_KEY).splitlines()[1]
    for method, path in [("GET", BASE), ("GET", f"{BASE}/bindings"), ("POST", f"{BASE}/test")]:
        resp = client.request(method, path, headers=_h(admin_token), json={} if method == "POST" else None)
        assert marker not in resp.text


def test_missing_vault_key_is_a_409(env, monkeypatch):
    client, admin_token, _, _ = env
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    _reset_ephemeral_key_for_tests()
    resp = client.post(f"{BASE}/key", headers=_h(admin_token))
    assert resp.status_code == 409 and "vault_key_not_configured" in resp.text


def test_test_reports_groups_for_the_admins_own_login(env):
    client, admin_token, _, pg_engine = env
    _configure(client, admin_token, group_prefix="agnes-")
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP")])
    body = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert (body["ok"], body["okta_user_id"]) == (True, "00u1")
    assert [(g["name"], g["mirrored"]) for g in body["groups"]] == [("agnes-finance", True), ("hr-all", False)]
    assert "group_source.test" in _actions(pg_engine)


@pytest.mark.parametrize(
    "mutate, code, hint_part",
    [
        (lambda f: setattr(f, "granted_scopes", set()), "scope_not_granted", "okta.users.read"),
        (lambda f: setattr(f, "has_admin_role", False), "role_missing", "Admin roles"),
        (lambda f: f.users.clear(), "user_not_found", "login"),
    ],
)
def test_test_says_what_to_fix(env, mutate, code, hint_part):
    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    mutate(fake)
    body = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert (body["ok"], body["error_code"]) == (False, code)
    assert hint_part in body["hint"]


def test_enable_requires_a_passing_test(env):
    from app.auth.group_sources import okta_config

    client, admin_token, _, pg_engine = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    body = client.post(f"{BASE}/enable", headers=_h(admin_token)).json()
    assert (body["ok"], body["enabled"], body["error_code"]) == (False, False, "user_not_found")
    assert okta_config.load().enabled is False

    fake.add_user("00u1", ADMIN_EMAIL)
    body = client.post(f"{BASE}/enable", headers=_h(admin_token)).json()
    assert (body["ok"], body["enabled"]) == (True, True)
    assert okta_config.load().enabled is True
    assert "group_source.enable" in _actions(pg_engine)


def test_changing_domain_disables_the_source(env):
    from app.auth.group_sources import okta_config

    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    client.post(f"{BASE}/enable", headers=_h(admin_token))
    assert okta_config.load().enabled is True
    assert _configure(client, admin_token, domain="other.okta.com").json()["enabled"] is False
    assert _configure(client, admin_token, domain="other.okta.com", group_prefix="x-").status_code == 200


def test_rotating_the_key_disables_the_source(env):
    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    client.post(f"{BASE}/enable", headers=_h(admin_token))
    assert client.post(f"{BASE}/key", headers=_h(admin_token)).json()["enabled"] is False


def test_disable_removes_okta_memberships_only(env):
    from src.repositories import group_sync_state_repo, user_group_members_repo, user_groups_repo, users_repo

    client, admin_token, _, pg_engine = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    okta_group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    manual = user_groups_repo().ensure("Finance", created_by="admin1")
    repo = group_sync_state_repo()
    repo.apply_snapshot("u1", "okta_sync", [okta_group["id"]], repo.db_now(), "system:okta-sync")
    user_group_members_repo().add_member("u1", manual["id"], "admin", "admin1")

    resp = client.post(f"{BASE}/disable", headers=_h(admin_token))
    assert resp.status_code == 200 and resp.json()["removed_memberships"] == 1
    rows = user_group_members_repo().list_groups_with_meta_for_user("u1")
    assert {(r["name"], r["source"]) for r in rows} == {("Finance", "admin")}
    assert user_groups_repo().get_by_name("okta:00g1") is not None
    assert "group_source.disable" in _actions(pg_engine)


def test_bindings_list_and_unlink(env):
    from src.repositories import group_sync_state_repo, users_repo

    client, admin_token, _, pg_engine = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    repo = group_sync_state_repo()
    repo.link("u1", "okta_sync", external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.record("u1", "okta_sync", "conflict", applied=True)

    listed = client.get(f"{BASE}/bindings?only_conflicts=true", headers=_h(admin_token)).json()["bindings"]
    assert [(b["email"], b["external_id"], b["last_outcome"]) for b in listed] == [
        ("u1@example.com", "00u1", "conflict")
    ]
    assert client.delete(f"{BASE}/bindings/u1", headers=_h(admin_token)).status_code == 204
    assert client.delete(f"{BASE}/bindings/u-missing", headers=_h(admin_token)).status_code == 404
    assert repo.get("u1", "okta_sync")["external_id"] is None
    assert "group_source.binding_unlink" in _actions(pg_engine)


def test_okta_groups_are_read_only_in_the_access_api(env):
    from src.repositories import user_groups_repo

    client, admin_token, _, _ = env
    group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    resp = client.delete(f"/api/admin/groups/{group['id']}", headers=_h(admin_token))
    assert resp.status_code == 409 and "okta_managed_readonly" in resp.text


def test_duckdb_backend_answers_a_typed_501(tmp_path, monkeypatch):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    resp = client.get(BASE, headers=_h(admin_token))
    assert resp.status_code == 501 and resp.json()["error"] == "requires_postgres_backend"
```

If `build_seeded_client` does not accept `"duckdb"` with `None`, replace the last test with the mechanism the SSO tests use for the same assertion (see the bottom of `tests/db_pg/test_admin_sso_api.py`).

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_admin_group_sources_api.py -q`
Expected: FAIL with 404 on every route.

- [ ] **Step 3: Write the router**

`app/api/admin_group_sources.py`:

```python
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.group_sources import okta, okta_config, okta_keys
from app.auth.rate_limit import limiter as _rate_limiter
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/group-sources/okta", tags=["admin-group-sources"])

RESOURCE = "group_source:okta"

_HINTS = {
    "not_configured": "Enter the Okta domain and client ID, and generate a key first.",
    "client_rejected": "Okta rejected the client. Check the client ID and that the public key shown here is the one saved on the Okta app.",
    "scope_not_granted": "Grant the okta.users.read scope on the app's Okta API Scopes tab.",
    "role_missing": "Assign the Read-only Administrator role on the app's Admin roles tab.",
    "dpop_rejected": "Okta rejected the proof-of-possession header. Check the server clock.",
    "unauthorized": "Okta rejected the request. Check the client ID and the public key.",
    "rate_limited": "Okta is rate limiting requests. Try again in a minute.",
    "server_error": "Okta answered with a server error. Try again later.",
    "network": "The Okta domain could not be reached from this server.",
    "bad_response": "Okta answered in an unexpected format.",
    "too_many_groups": "The user is in more groups than can be read. Set a group prefix in Okta or here.",
    "user_not_found": "No Okta user has this login. The Okta login must equal the account's email.",
    "ambiguous_login": "More than one Okta user has this login.",
}


class OktaConfigBody(BaseModel):
    domain: str
    client_id: str
    group_prefix: str = ""


class OktaTestBody(BaseModel):
    login: str | None = None


class OktaSourceStatus(BaseModel):
    enabled: bool
    domain: str
    client_id: str
    group_prefix: str
    key_present: bool
    public_jwk: dict[str, str] | None
    vault_ready: bool
    bound_users: int
    conflicts: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_failure_outcome: str | None
    it_request: str


class OktaTestGroup(BaseModel):
    id: str
    name: str
    type: str
    mirrored: bool


class OktaTestResult(BaseModel):
    ok: bool
    enabled: bool
    error_code: str
    hint: str
    okta_user_id: str
    login: str
    groups: list[OktaTestGroup]


class OktaDisableResult(BaseModel):
    removed_memberships: int


class OktaBinding(BaseModel):
    user_id: str
    email: str
    external_id: str | None
    login_at_link: str | None
    last_outcome: str | None
    attempted_at: datetime | None
    synced_at: datetime | None


class OktaBindings(BaseModel):
    bindings: list[OktaBinding]


def _repo():
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo()


def _it_request(public_jwk: dict | None) -> str:
    import json

    key_text = json.dumps(public_jwk, indent=2) if public_jwk else "(generate a key first)"
    return (
        "Okta service app for reading group memberships\n"
        "1. Applications > Create App Integration > API Services.\n"
        "2. Client authentication: Public key / Private key. Add key, then paste this public key:\n"
        f"{key_text}\n"
        "3. Okta API Scopes tab: grant okta.users.read.\n"
        "4. Admin roles tab: assign Read-only Administrator. Send back the Client ID.\n"
    )


def _status() -> OktaSourceStatus:
    from app.secrets_vault import can_store_secrets

    stats = _repo().stats(okta.SOURCE)
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem()
    public = okta_keys.public_jwk(signing_key) if signing_key else None
    return OktaSourceStatus(
        enabled=cfg.enabled,
        domain=cfg.domain,
        client_id=cfg.client_id,
        group_prefix=cfg.group_prefix,
        key_present=bool(signing_key),
        public_jwk=public,
        vault_ready=can_store_secrets(),
        it_request=_it_request(public),
        **stats,
    )


def _write(values: dict[str, Any]) -> None:
    from app.api.admin import _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _overlay_write_lock:
        reset_cache()
        _write_overlay_sections(config_path, {okta_config.SECTION: {"okta": values}})
        reset_cache()


def _probe_result(result: okta.ProbeResult, *, enabled: bool) -> OktaTestResult:
    return OktaTestResult(
        ok=result.ok,
        enabled=enabled,
        error_code=result.error_code,
        hint=_HINTS.get(result.error_code, ""),
        okta_user_id=result.okta_user_id,
        login=result.login,
        groups=[OktaTestGroup(id=g.id, name=g.name, type=g.type, mirrored=g.mirrored) for g in result.groups],
    )


@router.get("", response_model=OktaSourceStatus)
def get_okta_source(user: dict = Depends(require_admin)) -> OktaSourceStatus:
    """Settings, key presence and health of the Okta group source. Never returns the signing key."""
    status = _status()
    log_safe(user_id=user.get("id"), action="group_source.read", resource=RESOURCE)
    return status


@router.put("/config", response_model=OktaSourceStatus)
def put_okta_config(body: OktaConfigBody, user: dict = Depends(require_admin)) -> OktaSourceStatus:
    """Save the Okta domain, client ID and group prefix. Changing the domain or client ID turns the source off."""
    _repo()
    domain = body.domain.strip()
    problem = okta_config.domain_error(domain)
    if problem:
        raise HTTPException(status_code=422, detail=f"domain: {problem}")
    client_id = body.client_id.strip()
    if not client_id:
        raise HTTPException(status_code=422, detail="client_id is required")
    current = okta_config.load()
    values: dict[str, Any] = {"domain": domain, "client_id": client_id, "group_prefix": body.group_prefix.strip()}
    if (domain, client_id) != (current.domain, current.client_id):
        values["enabled"] = False
    _write(values)
    log_safe(
        user_id=user["id"],
        action="group_source.config_update",
        resource=RESOURCE,
        params={"domain": domain, "client_id": client_id, "group_prefix": values["group_prefix"]},
    )
    return _status()


@router.post("/key", response_model=OktaSourceStatus)
def rotate_okta_key(user: dict = Depends(require_admin)) -> OktaSourceStatus:
    """Generate a new signing key, store the private part in the vault and return the public part. Turns the source off."""
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    _repo()
    signing_key = okta_keys.generate_signing_key()
    try:
        system_secrets_repo().upsert(okta_config.VAULT_KEY, signing_key)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before generating a key",
        ) from exc
    _write({"enabled": False})
    okta.reset_clients()
    log_safe(
        user_id=user["id"],
        action="group_source.key_rotate",
        resource=RESOURCE,
        params={"kid": okta_keys.public_jwk(signing_key)["kid"]},
    )
    return _status()


@router.post("/test", response_model=OktaTestResult)
@_rate_limiter.limit("20/hour")
def test_okta_source(request: Request, body: OktaTestBody, user: dict = Depends(require_admin)) -> OktaTestResult:
    """Look one login up in Okta and list its groups. Writes nothing."""
    _repo()
    result = okta.probe((body.login or user["email"]).strip())
    log_safe(
        user_id=user["id"],
        action="group_source.test",
        resource=RESOURCE,
        params={"ok": result.ok, "error_code": result.error_code, "groups": len(result.groups)},
    )
    return _probe_result(result, enabled=okta_config.load().enabled)


@router.post("/enable", response_model=OktaTestResult)
@_rate_limiter.limit("20/hour")
def enable_okta_source(request: Request, user: dict = Depends(require_admin)) -> OktaTestResult:
    """Run the test for the caller's own login and turn the source on only if it passes."""
    _repo()
    result = okta.probe(user["email"])
    if result.ok:
        _write({"enabled": True})
    log_safe(
        user_id=user["id"],
        action="group_source.enable",
        resource=RESOURCE,
        params={"ok": result.ok, "error_code": result.error_code},
        result="success" if result.ok else "error:test_failed",
    )
    return _probe_result(result, enabled=result.ok)


@router.post("/disable", response_model=OktaDisableResult)
def disable_okta_source(user: dict = Depends(require_admin)) -> OktaDisableResult:
    """Turn the source off and remove every membership it wrote. Groups and their grants stay."""
    repo = _repo()
    _write({"enabled": False})
    removed = repo.purge_source(okta.SOURCE)
    log_safe(
        user_id=user["id"],
        action="group_source.disable",
        resource=RESOURCE,
        params={"removed_memberships": removed},
    )
    return OktaDisableResult(removed_memberships=removed)


@router.get("/bindings", response_model=OktaBindings)
def list_okta_bindings(
    only_conflicts: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: dict = Depends(require_admin),
) -> OktaBindings:
    """Accounts bound to an Okta user, or only those in conflict."""
    rows = _repo().list_bindings(okta.SOURCE, only_conflicts=only_conflicts, limit=limit, offset=offset)
    log_safe(
        user_id=user.get("id"),
        action="group_source.bindings_read",
        resource=RESOURCE,
        params={"only_conflicts": only_conflicts, "count": len(rows)},
    )
    return OktaBindings(bindings=[OktaBinding(**row) for row in rows])


@router.delete("/bindings/{user_id}", status_code=204)
def unlink_okta_binding(user_id: str, user: dict = Depends(require_admin)) -> None:
    """Forget an account's Okta binding and remove its Okta memberships; the next refresh matches by login again."""
    if not _repo().unlink(user_id, okta.SOURCE):
        raise HTTPException(status_code=404, detail="binding_not_found")
    log_safe(user_id=user["id"], action="group_source.binding_unlink", resource=f"{RESOURCE}:{user_id}")
```

Every handler calls `_repo()` first, so a DuckDB-backed instance answers the typed `501` before anything is written. `rotate_okta_key` calls `okta.reset_clients()` to drop cached clients that hold the old key.

Register the router in `app/main.py` next to `admin_sso_router`: one import line and one `app.include_router(admin_group_sources_router)`.

- [ ] **Step 4: Add the audit catalog and posture entries**

Append to `CATALOG` in `src/audit_events.py`, under a `# -- group sources --` section label at the bottom:

```python
    "group_source.read": AuditEvent("group_source.read", "read", "An admin read a group source's settings and health."),
    "group_source.config_update": AuditEvent(
        "group_source.config_update", "mutation", "A group source's settings were changed."
    ),
    "group_source.key_rotate": AuditEvent(
        "group_source.key_rotate", "mutation", "A group source's signing key was generated or rotated."
    ),
    "group_source.test": AuditEvent("group_source.test", "read", "An admin tested a group source's connection."),
    "group_source.enable": AuditEvent("group_source.enable", "mutation", "A group source was turned on."),
    "group_source.disable": AuditEvent(
        "group_source.disable", "mutation", "A group source was turned off and its memberships removed."
    ),
    "group_source.bindings_read": AuditEvent(
        "group_source.bindings_read", "read", "An admin listed accounts bound to a group source."
    ),
    "group_source.binding_unlink": AuditEvent(
        "group_source.binding_unlink", "mutation", "An account's binding to a group source was removed."
    ),
```

Add to `POSTURE` in `src/audit_posture.py`:

```python
    # -- app.api.admin_group_sources -------------------------------------------
    "DELETE /api/admin/group-sources/okta/bindings/{user_id}": "group_source.binding_unlink",
    "POST /api/admin/group-sources/okta/disable": "group_source.disable",
    "POST /api/admin/group-sources/okta/enable": "group_source.enable",
    "POST /api/admin/group-sources/okta/key": "group_source.key_rotate",
    "POST /api/admin/group-sources/okta/test": "group_source.test",
    "PUT /api/admin/group-sources/okta/config": "group_source.config_update",
```

and to `READ_POSTURE`:

```python
    "GET /api/admin/group-sources/okta": "group_source.read",
    "GET /api/admin/group-sources/okta/bindings": "group_source.bindings_read",
```

- [ ] **Step 5: Classify the routes for the surface guards**

1. `tests/test_documentation_api_triple_surface.py`, `_EXEMPT`: add one entry per path (`/api/admin/group-sources/okta`, `.../config`, `.../key`, `.../test`, `.../enable`, `.../disable`, `.../bindings`, `.../bindings/{user_id}`). Use the reason text of the `/api/admin/sso/config` entry as the model: CLI-reachable through `agnes admin group-source okta ...`, never MCP-exposed because it is an admin credential-provisioning write, and the GETs enumerate the instance's auth posture.
2. `tests/db_pg/test_endpoints_smoke.py`: add a smoke class modeled on `TestJiraSecretsSmoke`:

```python
class TestGroupSourcesSmoke:
    COVERED_ROUTES = {
        "GET /api/admin/group-sources/okta",
        "PUT /api/admin/group-sources/okta/config",
        "POST /api/admin/group-sources/okta/key",
        "POST /api/admin/group-sources/okta/test",
        "POST /api/admin/group-sources/okta/enable",
        "POST /api/admin/group-sources/okta/disable",
        "GET /api/admin/group-sources/okta/bindings",
        "DELETE /api/admin/group-sources/okta/bindings/{user_id}",
    }

    def test_every_route_answers_on_both_backends(self, seeded_app_both, monkeypatch):
        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        client, headers, backend = seeded_app_both["client"], _auth(seeded_app_both["admin_token"]), seeded_app_both["backend"]
        base = "/api/admin/group-sources/okta"
        calls = [
            ("GET", base, None),
            ("PUT", f"{base}/config", {"domain": "acme.okta.com", "client_id": "0oa1"}),
            ("POST", f"{base}/key", None),
            ("POST", f"{base}/test", {}),
            ("POST", f"{base}/enable", None),
            ("POST", f"{base}/disable", None),
            ("GET", f"{base}/bindings", None),
            ("DELETE", f"{base}/bindings/u-missing", None),
        ]
        for method, path, body in calls:
            resp = client.request(method, path, json=body, headers=headers)
            if backend == "duckdb":
                assert resp.status_code == 501 and resp.json()["error"] == "requires_postgres_backend", (method, path)
            else:
                assert resp.status_code in (200, 204, 404), (method, path, resp.text)
```

   Adapt the three accessor names (`client`, `admin_token`, `backend`) to what `seeded_app_both` actually yields; `TestJiraSecretsSmoke` in the same file shows them.
3. Parity sweeps: add the parameter-free routes to `_PG_ONLY_ROUTE_EXEMPTIONS` in `tests/db_pg/test_get_status_parity_sweep.py` (the two GETs) and `tests/db_pg/test_mutation_status_parity_sweep.py` (the PUT and the four POSTs), each with the reason `"group_sync_state_repo() is PG-only (A3 ratchet); see src/repositories/group_sync_state_pg.py"`.
4. `docs/api-reference.md`: add a block modeled on the `/api/admin/sso` block:

```markdown
### `/api/admin/group-sources/okta` — Okta group source (runtime-configured)

Reads each user's groups from the Okta API with a service app. Admin only; Postgres app-state only
(`501 requires_postgres_backend` otherwise). The signing key is generated server-side and never returned.

- /api/admin/group-sources/okta
- /api/admin/group-sources/okta/config
- /api/admin/group-sources/okta/key
- /api/admin/group-sources/okta/test
- /api/admin/group-sources/okta/enable
- /api/admin/group-sources/okta/disable
- /api/admin/group-sources/okta/bindings
- /api/admin/group-sources/okta/bindings/{user_id}
```

5. Regenerate the OpenAPI snapshot and the SPA types: `make update-openapi-snapshot`.

- [ ] **Step 6: Run the API tests and every guard this task touches**

```bash
.venv/bin/pytest tests/db_pg/test_admin_group_sources_api.py tests/db_pg/test_endpoints_smoke.py \
  tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py \
  tests/db_pg/test_pg_only_route_exemption_mechanism.py tests/test_audit_catalog.py tests/test_audit_route_posture.py \
  tests/test_audit_read_posture.py tests/test_audit_result_vocabulary.py tests/test_audit_declared_actions.py \
  tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py \
  tests/test_api_response_typing_ratchet.py tests/test_route_auth_guard.py -q
```

Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add app/api/admin_group_sources.py app/main.py src/audit_events.py src/audit_posture.py \
  tests/db_pg/test_admin_group_sources_api.py tests/test_documentation_api_triple_surface.py \
  tests/db_pg/test_endpoints_smoke.py tests/db_pg/test_get_status_parity_sweep.py \
  tests/db_pg/test_mutation_status_parity_sweep.py docs/api-reference.md tests/snapshots/openapi.json \
  web/src/api/schema.d.ts
git commit -m "feat: admin API for the Okta group source"
```

---

### Task 9: CLI

**Files:**
- Create: `cli/commands/admin_group_source.py`, `tests/db_pg/test_group_source_cli_parity.py`
- Modify: `cli/commands/admin.py`

**Interfaces:**
- Consumes: the routes from Task 8.
- Produces: `agnes admin group-source okta status|set|new-key|test|enable|disable|bindings|unlink`. Flags: `--json` on `status`, `test` and `bindings`; `--domain`, `--client-id`, `--group-prefix` on `set`; `--login` on `test`; `--conflicts` and `--limit` on `bindings`; `--yes` on `disable`, `new-key` and `unlink`.

- [ ] **Step 1: Write the failing parity tests**

`tests/db_pg/test_group_source_cli_parity.py`:

```python
from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from tests._cli import CliRunner
from tests._fake_okta import FakeOkta
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.test_cli_api_parity import _patch_cli_to_testclient

BASE = "/api/admin/group-sources/okta"


@pytest.fixture
def cli(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.admin_group_source"], client, admin_token)
    from cli.main import app as cli_app

    yield CliRunner(), cli_app, client, admin_token
    from app.auth.group_sources import okta

    okta.set_client_factory(None)


def _run(cli, *args, **kwargs):
    runner, cli_app, _, _ = cli
    return runner.invoke(cli_app, ["admin", "group-source", "okta", *args], **kwargs)


def _api(cli, method: str, path: str = ""):
    _, _, client, admin_token = cli
    return client.request(method, f"{BASE}{path}", headers={"Authorization": f"Bearer {admin_token}"})


def test_set_then_status_matches_the_api(cli):
    result = _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT", "--group-prefix", "agnes-")
    assert result.exit_code == 0, result.output
    from_cli = json.loads(_run(cli, "status", "--json").output)
    from_api = _api(cli, "GET").json()
    assert from_cli == from_api
    assert (from_api["domain"], from_api["client_id"], from_api["group_prefix"]) == ("acme.okta.com", "0oaCLIENT", "agnes-")


def test_set_keeps_values_that_were_not_passed(cli):
    _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT", "--group-prefix", "agnes-")
    _run(cli, "set", "--group-prefix", "team-")
    body = _api(cli, "GET").json()
    assert (body["domain"], body["client_id"], body["group_prefix"]) == ("acme.okta.com", "0oaCLIENT", "team-")


def test_new_key_prints_the_request_for_it_and_never_the_signing_key(cli):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    result = _run(cli, "new-key", "--yes")
    assert result.exit_code == 0, result.output
    assert "Create App Integration" in result.output and '"kid"' in result.output
    assert system_secrets_repo().get(okta_config.VAULT_KEY).splitlines()[1] not in result.output


def test_test_and_enable_follow_the_connection(cli):
    from app.auth.group_sources import okta
    from app.auth.group_sources.okta_client import OktaClient

    _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT")
    _run(cli, "new-key", "--yes")
    fake = FakeOkta(public_jwk=_api(cli, "GET").json()["public_jwk"])
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))

    failed = _run(cli, "enable")
    assert failed.exit_code == 1 and "No Okta user has this login" in failed.output
    assert _api(cli, "GET").json()["enabled"] is False

    fake.add_user("00u1", "admin@test.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP")])
    tested = _run(cli, "test")
    assert tested.exit_code == 0 and "agnes-finance" in tested.output
    assert _run(cli, "enable").exit_code == 0
    assert _api(cli, "GET").json()["enabled"] is True


def test_disable_asks_before_removing_memberships(cli):
    declined = _run(cli, "disable", input="n\n")
    assert declined.exit_code != 0
    confirmed = _run(cli, "disable", "--yes")
    assert confirmed.exit_code == 0 and "Removed 0" in confirmed.output


def test_bindings_and_unlink(cli):
    from src.repositories import group_sync_state_repo, users_repo

    users_repo().create(id="u1", email="u1@example.com", name="U1")
    repo = group_sync_state_repo()
    repo.link("u1", "okta_sync", external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    listed = _run(cli, "bindings")
    assert listed.exit_code == 0 and "u1@example.com" in listed.output and "00u1" in listed.output
    assert _run(cli, "unlink", "u1", "--yes").exit_code == 0
    assert repo.get("u1", "okta_sync")["external_id"] is None
    assert _run(cli, "unlink", "u-missing", "--yes").exit_code == 1
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_group_source_cli_parity.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'cli.commands.admin_group_source'`.

`admin@test.com` is the seeded admin of `build_seeded_client`. The failure message of `enable` is printed to stderr; if `tests._cli.CliRunner` keeps stderr apart from `output`, assert on `failed.stderr` instead.

- [ ] **Step 3: Write the CLI**

`cli/commands/admin_group_source.py`:

```python
from __future__ import annotations

import json
from typing import Optional

import typer

from cli.client import api_delete, api_get, api_post, api_put

BASE = "/api/admin/group-sources/okta"

admin_group_source_app = typer.Typer(help="Admin: group sources that mirror a directory's groups")
okta_app = typer.Typer(help="Okta group source: reads each user's groups from the Okta API")
admin_group_source_app.add_typer(okta_app, name="okta")


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except Exception:
        msg = resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _status() -> dict:
    resp = api_get(BASE)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_test(body: dict) -> None:
    if not body["ok"]:
        typer.echo(f"FAILED ({body['error_code']}): {body['hint']}", err=True)
        raise typer.Exit(1)
    typer.echo(f"OK: {body['login']} is Okta user {body['okta_user_id']}")
    for group in body["groups"]:
        marker = "mirrored" if group["mirrored"] else "skipped"
        typer.echo(f"  {group['name']}  [{group['type']}, {marker}]")


@okta_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show settings, key presence and health of the Okta group source."""
    body = _status()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Enabled:        {'yes' if body['enabled'] else 'no'}")
    typer.echo(f"Okta domain:    {body['domain'] or '(not set)'}")
    typer.echo(f"Client ID:      {body['client_id'] or '(not set)'}")
    typer.echo(f"Group prefix:   {body['group_prefix'] or '(all groups)'}")
    typer.echo(f"Signing key:    {'present' if body['key_present'] else 'missing'}")
    typer.echo(f"Bound accounts: {body['bound_users']}  (conflicts: {body['conflicts']})")
    typer.echo(f"Last success:   {body['last_success_at'] or 'never'}")
    if body["last_failure_outcome"]:
        typer.echo(f"Last failure:   {body['last_failure_outcome']} at {body['last_failure_at']}")


@okta_app.command("set")
def set_config(
    domain: Optional[str] = typer.Option(None, "--domain", help="Okta host name, e.g. acme.okta.com"),
    client_id: Optional[str] = typer.Option(None, "--client-id", help="Client ID of the Okta API Services app"),
    group_prefix: Optional[str] = typer.Option(None, "--group-prefix", help="Mirror only groups starting with this"),
) -> None:
    """Save the Okta domain, client ID and group prefix. Values not passed stay as they are."""
    current = _status()
    body = {
        "domain": current["domain"] if domain is None else domain,
        "client_id": current["client_id"] if client_id is None else client_id,
        "group_prefix": current["group_prefix"] if group_prefix is None else group_prefix,
    }
    resp = api_put(f"{BASE}/config", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Saved." + ("" if resp.json()["enabled"] else " The source is off; run `enable` after testing."))


@okta_app.command("new-key")
def new_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Generate a new signing key and print the request to send to the Okta admin. Turns the source off."""
    if not yes:
        typer.confirm("Generate a new key? The source is turned off until the new public key is in Okta.", abort=True)
    resp = api_post(f"{BASE}/key")
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(resp.json()["it_request"])


@okta_app.command("test")
def test(
    login: Optional[str] = typer.Option(None, "--login", help="Okta login to look up; defaults to your own email"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Look a login up in Okta and list its groups. Writes nothing."""
    resp = api_post(f"{BASE}/test", json={"login": login})
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    _print_test(resp.json())


@okta_app.command("enable")
def enable() -> None:
    """Test the connection with your own login and turn the source on if it passes."""
    resp = api_post(f"{BASE}/enable")
    if resp.status_code != 200:
        _fail(resp)
    _print_test(resp.json())
    typer.echo("The Okta group source is on.")


@okta_app.command("disable")
def disable(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Turn the source off and remove every membership it wrote. Groups and their grants stay."""
    if not yes:
        typer.confirm("Turn the source off and remove all memberships that came from Okta?", abort=True)
    resp = api_post(f"{BASE}/disable")
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Removed {resp.json()['removed_memberships']} memberships. The source is off.")


@okta_app.command("bindings")
def bindings(
    conflicts: bool = typer.Option(False, "--conflicts", help="Only accounts in conflict"),
    limit: int = typer.Option(50, "--limit", help="Maximum rows"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List accounts bound to an Okta user."""
    resp = api_get(f"{BASE}/bindings", params={"only_conflicts": str(conflicts).lower(), "limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()["bindings"]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No bindings.")
        return
    for row in rows:
        typer.echo(f"{row['email']}  {row['external_id']}  {row['last_outcome'] or '-'}  ({row['user_id']})")


@okta_app.command("unlink")
def unlink(user_id: str, yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Forget an account's Okta binding; its Okta memberships are removed and the next refresh matches by login."""
    if not yes:
        typer.confirm(f"Remove the Okta binding of {user_id}?", abort=True)
    resp = api_delete(f"{BASE}/bindings/{user_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Unlinked.")
```

Register it in `cli/commands/admin.py` next to the `admin_sso_app` lines:

```python
from cli.commands.admin_group_source import admin_group_source_app
```

```python
admin_app.add_typer(admin_group_source_app, name="group-source", help="Group sources that mirror a directory's groups")
```

- [ ] **Step 4: Run the CLI tests and the CLI guards**

Run: `.venv/bin/pytest tests/db_pg/test_group_source_cli_parity.py tests/test_cli_runner.py tests/test_cli_api_parity.py tests/test_documentation_api_triple_surface.py -q`
Expected: all pass. If a CLI help snapshot test exists (`grep -rln "admin sso" tests | xargs grep -l "help"`), regenerate it the way that test's failure message says.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/admin_group_source.py cli/commands/admin.py tests/db_pg/test_group_source_cli_parity.py
git commit -m "feat: agnes admin group-source okta commands"
```

---

### Task 10: Group sources panel on `/admin/server-config`

**Files:**
- Modify: `app/web/templates/admin_server_config.html`
- Create: `tests/test_group_sources_panel.py`

**Interfaces:**
- Consumes: the routes from Task 8. The existing page helpers `showBanner(msg, "success" | "error")`, `escHtml`, `confirmModal(text)` and the badge classes `badge--success`, `badge--warn`, `badge--danger`.
- Produces: a `<section class="cfg-section" id="group-sources-section">` and its inline script; a `SECTION_GROUPS` entry under "Services".

- [ ] **Step 1: Write the failing template tests**

`tests/test_group_sources_panel.py`:

```python
from __future__ import annotations

import re
from pathlib import Path

TEMPLATE = Path("app/web/templates/admin_server_config.html").read_text(encoding="utf-8")


def _section() -> str:
    start = TEMPLATE.index('id="group-sources-section"')
    return TEMPLATE[start : TEMPLATE.index("</section>", start)]


def test_panel_has_the_three_fields_and_no_secret_field():
    section = _section()
    for field_id in ("gs-okta-domain", "gs-okta-client-id", "gs-okta-prefix"):
        assert f'id="{field_id}"' in section
    assert 'type="password"' not in section


def test_panel_has_every_action():
    section = _section()
    for button_id in (
        "gs-okta-save",
        "gs-okta-new-key",
        "gs-okta-copy-request",
        "gs-okta-test",
        "gs-okta-enable",
        "gs-okta-disable",
    ):
        assert f'id="{button_id}"' in section


def test_panel_is_reachable_from_the_page_navigation():
    assert re.search(r'id:\s*"group-sources-section",\s*title:\s*"Group sources"', TEMPLATE)


def test_script_calls_the_admin_api_and_nothing_else_for_this_panel():
    assert 'const GS_OKTA_API = "/api/admin/group-sources/okta"' in TEMPLATE
    for path in ('"/config"', '"/key"', '"/test"', '"/enable"', '"/disable"', '"/bindings'):
        assert f"GS_OKTA_API + {path}" in TEMPLATE


def test_conflicts_can_be_unlinked_after_confirmation():
    assert 'id="gs-okta-conflicts"' in _section()
    assert 'GS_OKTA_API + "/bindings/" + encodeURIComponent(userId)' in TEMPLATE
    body = TEMPLATE[TEMPLATE.index("async function gsOktaUnlink") :]
    assert "await confirmModal(" in body[: body.index("\n  }\n")]


def test_disable_asks_for_confirmation():
    body = TEMPLATE[TEMPLATE.index("async function gsOktaDisable") :]
    body = body[: body.index("\n  }\n") + 4]
    assert "await confirmModal(" in body


def test_values_from_the_server_are_escaped_before_reaching_innerhtml():
    start = TEMPLATE.index("function gsOktaRender")
    block = TEMPLATE[start : TEMPLATE.index("async function gsOktaLoad")]
    for line in block.splitlines():
        if "innerHTML" in line and "${" in line:
            assert "escHtml(" in line, line


def test_panel_uses_design_tokens_only():
    section = _section()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", section)
    assert "var(--primary)" not in section
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_group_sources_panel.py -q`
Expected: FAIL with `ValueError: substring not found`.

- [ ] **Step 3: Add the panel markup**

Insert directly after the closing `</section>` of `id="sso-section"`:

```html
<section class="cfg-section" id="group-sources-section">
  <header>
    <h3>Group sources</h3>
    <div class="section-help">
      Mirror each user's groups from Okta. Groups are read every 15 minutes with a service app; sign-in does not change.
      <details class="cfg-help">
        <summary>How to set it up</summary>
        <ol>
          <li>Enter the Okta domain and save.</li>
          <li>Generate a key and send the copied request to your Okta admin.</li>
          <li>Enter the client ID they send back and save.</li>
          <li>Test, then turn the source on.</li>
        </ol>
      </details>
    </div>
  </header>
  <div class="section-body">
    <div id="gs-okta-status" class="cfg-loading">Loading</div>
    <div class="iw-form-field">
      <label for="gs-okta-domain">Okta domain</label>
      <input id="gs-okta-domain" type="text" placeholder="acme.okta.com" autocomplete="off">
    </div>
    <div class="iw-form-field">
      <label for="gs-okta-client-id">Client ID</label>
      <input id="gs-okta-client-id" type="text" autocomplete="off">
    </div>
    <div class="iw-form-field">
      <label for="gs-okta-prefix">Group prefix (optional)</label>
      <input id="gs-okta-prefix" type="text" placeholder="agnes-" autocomplete="off">
    </div>
    <div id="gs-okta-test-result"></div>
    <div id="gs-okta-conflicts"></div>
  </div>
  <div class="section-actions">
    <button type="button" class="btn btn-primary" id="gs-okta-save">Save</button>
    <button type="button" class="btn btn-secondary" id="gs-okta-new-key">Generate key</button>
    <button type="button" class="btn btn-secondary" id="gs-okta-copy-request">Copy request for IT</button>
    <button type="button" class="btn btn-secondary" id="gs-okta-test">Test</button>
    <button type="button" class="btn btn-secondary" id="gs-okta-enable">Turn on</button>
    <button type="button" class="btn btn-secondary" id="gs-okta-disable">Turn off</button>
  </div>
</section>
```

Add to `SECTION_GROUPS`, in the "Services" group next to the SSO entry:

```js
        { id: "group-sources-section", title: "Group sources" },
```

- [ ] **Step 4: Add the inline script**

Insert after the SSO script block (after its final `ssoLoad();` call):

```js
  const GS_OKTA_API = "/api/admin/group-sources/okta";
  let gsOktaState = null;

  function gsOktaRender(status) {
    gsOktaState = status;
    const badge = status.enabled
      ? '<span class="badge badge--success">On</span>'
      : '<span class="badge badge--warn">Off</span>';
    const key = status.key_present ? "Signing key present" : "No signing key yet";
    const health = status.last_failure_outcome
      ? `Last failure: ${escHtml(status.last_failure_outcome)}`
      : `Last success: ${escHtml(status.last_success_at || "never")}`;
    const conflicts = status.conflicts
      ? ` <span class="badge badge--danger">${escHtml(String(status.conflicts))} identity conflicts</span>`
      : "";
    document.getElementById("gs-okta-status").innerHTML =
      `${badge} ${escHtml(key)}. Bound accounts: ${escHtml(String(status.bound_users))}. ${health}.${conflicts}`;
    document.getElementById("gs-okta-status").classList.remove("cfg-loading");
    document.getElementById("gs-okta-domain").value = status.domain;
    document.getElementById("gs-okta-client-id").value = status.client_id;
    document.getElementById("gs-okta-prefix").value = status.group_prefix;
    document.getElementById("gs-okta-copy-request").disabled = !status.key_present;
    document.getElementById("gs-okta-disable").disabled = !status.enabled;
  }

  function gsOktaRenderTest(result) {
    const box = document.getElementById("gs-okta-test-result");
    if (!result.ok) {
      box.innerHTML = `<span class="badge badge--danger">Failed</span> ${escHtml(result.hint || result.error_code)}`;
      return;
    }
    const rows = result.groups.map((g) =>
      `<li>${escHtml(g.name)} <span class="badge ${g.mirrored ? "badge--success" : "badge--warn"}">${g.mirrored ? "mirrored" : "skipped"}</span></li>`
    ).join("");
    box.innerHTML = `<span class="badge badge--success">Passed</span> ${escHtml(result.login)} is in ${escHtml(String(result.groups.length))} groups.<ul>${rows}</ul>`;
  }

  async function gsOktaCall(method, path, body) {
    const options = { method, credentials: "include", headers: { "Content-Type": "application/json" } };
    if (body !== undefined) options.body = JSON.stringify(body);
    return fetch(GS_OKTA_API + path, options);
  }

  async function gsOktaConflicts() {
    const resp = await fetch(GS_OKTA_API + "/bindings?only_conflicts=true", { credentials: "include" });
    return resp.ok ? (await resp.json()).bindings : [];
  }

  async function gsOktaRenderConflicts() {
    const box = document.getElementById("gs-okta-conflicts");
    const rows = await gsOktaConflicts();
    const items = rows.map((b) =>
      `<li>${escHtml(b.email)} <button type="button" class="btn btn-secondary" data-gs-unlink="${escHtml(b.user_id)}">Unlink</button></li>`
    ).join("");
    box.innerHTML = rows.length
      ? "<p>Identity conflicts. Unlinking lets the account match by login again.</p><ul>" + items + "</ul>"
      : "";
    box.querySelectorAll("[data-gs-unlink]").forEach((button) => {
      button.addEventListener("click", () => gsOktaUnlink(button.getAttribute("data-gs-unlink")));
    });
  }

  async function gsOktaLoad() {
    const resp = await gsOktaCall("GET", "");
    if (resp.status === 501) {
      document.getElementById("gs-okta-status").textContent = "Group sources need the Postgres app-state backend.";
      document.querySelectorAll("#group-sources-section input, #group-sources-section button").forEach((el) => { el.disabled = true; });
      return;
    }
    if (!resp.ok) { showBanner("Could not load the Okta group source.", "error"); return; }
    const status = await resp.json();
    gsOktaRender(status);
    if (status.conflicts) await gsOktaRenderConflicts();
  }

  async function gsOktaUnlink(userId) {
    if (!(await confirmModal("Remove this account's Okta binding? Its Okta memberships are removed until the next refresh."))) return;
    const resp = await fetch(GS_OKTA_API + "/bindings/" + encodeURIComponent(userId), { method: "DELETE", credentials: "include" });
    if (!resp.ok) { showBanner("Could not unlink the account.", "error"); return; }
    showBanner("Unlinked.", "success");
    await gsOktaLoad();
  }

  async function gsOktaSave() {
    const resp = await fetch(GS_OKTA_API + "/config", {
      method: "PUT", credentials: "include", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        domain: document.getElementById("gs-okta-domain").value.trim(),
        client_id: document.getElementById("gs-okta-client-id").value.trim(),
        group_prefix: document.getElementById("gs-okta-prefix").value.trim(),
      }),
    });
    const body = await resp.json();
    if (!resp.ok) { showBanner(String(body.detail || "Could not save."), "error"); return; }
    gsOktaRender(body);
    showBanner("Saved.", "success");
  }

  async function gsOktaNewKey() {
    if (gsOktaState && gsOktaState.key_present && !(await confirmModal("Generate a new key? The source is turned off until the new public key is in Okta."))) return;
    const resp = await fetch(GS_OKTA_API + "/key", { method: "POST", credentials: "include" });
    const body = await resp.json();
    if (!resp.ok) { showBanner(String(body.detail || "Could not generate a key."), "error"); return; }
    gsOktaRender(body);
    showBanner("Key generated. Copy the request for IT.", "success");
  }

  async function gsOktaCopyRequest() {
    if (!gsOktaState) return;
    await navigator.clipboard.writeText(gsOktaState.it_request);
    showBanner("Request copied.", "success");
  }

  async function gsOktaTest() {
    const resp = await fetch(GS_OKTA_API + "/test", {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    if (!resp.ok) { showBanner("The test could not run.", "error"); return; }
    gsOktaRenderTest(await resp.json());
  }

  async function gsOktaEnable() {
    const resp = await fetch(GS_OKTA_API + "/enable", { method: "POST", credentials: "include" });
    if (!resp.ok) { showBanner("Could not turn the source on.", "error"); return; }
    const result = await resp.json();
    gsOktaRenderTest(result);
    if (result.ok) showBanner("The Okta group source is on.", "success");
    await gsOktaLoad();
  }

  async function gsOktaDisable() {
    if (!(await confirmModal("Turn the source off and remove all memberships that came from Okta?"))) return;
    const resp = await fetch(GS_OKTA_API + "/disable", { method: "POST", credentials: "include" });
    if (!resp.ok) { showBanner("Could not turn the source off.", "error"); return; }
    const body = await resp.json();
    showBanner(`Removed ${body.removed_memberships} memberships. The source is off.`, "success");
    await gsOktaLoad();
  }

  document.getElementById("gs-okta-save").addEventListener("click", gsOktaSave);
  document.getElementById("gs-okta-new-key").addEventListener("click", gsOktaNewKey);
  document.getElementById("gs-okta-copy-request").addEventListener("click", gsOktaCopyRequest);
  document.getElementById("gs-okta-test").addEventListener("click", gsOktaTest);
  document.getElementById("gs-okta-enable").addEventListener("click", gsOktaEnable);
  document.getElementById("gs-okta-disable").addEventListener("click", gsOktaDisable);
  gsOktaLoad();
```

The functions that write `innerHTML` (`gsOktaRender`, `gsOktaRenderTest`, `gsOktaRenderConflicts`) sit above `gsOktaLoad` on purpose: the escaping test reads that stretch of the template.

- [ ] **Step 5: Run the panel tests and the page guards**

```bash
.venv/bin/pytest tests/test_group_sources_panel.py tests/test_admin_server_config.py \
  tests/test_server_config_page_effect_ui.py tests/test_design_system_contract.py \
  tests/test_product_copy_locale.py tests/test_no_ui_emoji.py tests/test_ui_vocabulary_contract.py \
  tests/test_sso_test_signin_guard.py tests/test_admin_server_config_danger_js.py -q
```

Expected: all pass.

- [ ] **Step 6: Look at it in a browser**

Start the app with the `local-chat-ui` skill's recipe, open `/admin/server-config`, and check in both the default theme and with `AGNES_INSTANCE_THEME=blue`: the panel renders, Save shows a validation error for `https://acme.okta.com`, Generate key enables Copy request for IT, and the copied text contains the four steps and the public key. On a DuckDB-backed local run the panel must show the Postgres notice with every control disabled. Attach both screenshots to the PR.

- [ ] **Step 7: Update the visual gate baseline**

`web/gates/pages.json` holds `/admin/server-config` at `maxDiffRatio: 0.001`, so a new panel fails the visual gate until the baseline is refreshed. Follow `docs/frontend-gates.md` to regenerate the baseline for that page only, and commit the updated baseline files it names.

- [ ] **Step 8: Commit**

```bash
git add app/web/templates/admin_server_config.html tests/test_group_sources_panel.py
git commit -m "feat: Group sources panel on the server configuration page"
```

Add the regenerated gate baseline files to the same commit by their explicit paths.

---

### Task 11: Documentation

**Files:**
- Create: `docs/auth-group-sources.md`, `changelog.d/okta-group-source.md`
- Modify: `docs/auth-groups.md`, `docs/on-prem-deployment.md`, `docs/README.md`, `app/user_docs/admin-access.md`, `GLOSSARY.md`

**Interfaces:**
- Consumes: the finished behavior of Tasks 3 to 10. Nothing in code depends on this task.

- [ ] **Step 1: Write the operator page**

`docs/auth-group-sources.md` with these sections, written from the implemented behavior:

1. **What it does** — one paragraph: groups read from the Okta API every 15 minutes, sign-in unchanged, Postgres app-state only.
2. **Set it up** — the six admin steps from the spec's *Admin setup* section, with both the panel and the `agnes admin group-source okta` commands.
3. **What the Okta admin does** — the four steps, plus: DPoP may stay on; the app needs only `okta.users.read` and the Read-only Administrator role.
4. **Who gets groups** — accounts with a verified sign-in (Google, or external SSO); password and magic-link accounts never; the Okta login must equal the account email, case-insensitively.
5. **How a user is identified** — first match by login, then the stored Okta ID; what a conflict is and how `unlink` resolves it.
6. **Group names** — `okta:<id>` keys with the Okta name as description; read-only in `/admin/access`; built-in Okta groups are skipped; an Okta group never maps to Admin or Everyone.
7. **Outcomes table** — one row per outcome string the admin can see in status: `applied`, `user_gone`, `conflict`, and each `unavailable:<code>` with its meaning and fix. Copy the codes from `_HINTS` in `app/api/admin_group_sources.py` so the page and the product agree.
8. **Turning it off** — removes every Okta membership; groups and grants stay; turning it on again restores memberships within 15 minutes of each user's next request.
9. **Rotating the key and changing the domain** — both turn the source off until the next passing test; nothing is deleted meanwhile.
10. **Limits** — one Okta user lookup and one group listing per active user per 15 minutes; 10,000 groups per user at most.

Link it from `docs/README.md` in the authentication group, and from the top of `docs/auth-groups.md` with one sentence saying that page covers Google and this one covers Okta.

- [ ] **Step 2: Add the on-prem row**

In `docs/on-prem-deployment.md` Appendix A, add a row in the existing table format:

```markdown
| Your Okta org (`https://<your-okta-domain>`) | only when the Okta group source is turned on; one token request an hour and two API calls per active user per 15 minutes | Leave the group source off. |
```

- [ ] **Step 3: Update the end-user admin page**

In `app/user_docs/admin-access.md`, section "Where members come from", extend the synced-groups paragraph to name Okta, and add one sentence: a group that comes from Okta is shown by its key with the Okta name as its description, and search finds it by either. Do not give directions by screen position; link `/admin/server-config` and `/admin/access` by path.

- [ ] **Step 4: Add the glossary term**

Use the `agnes-domain-language` skill. Add a new area `## Access` to `GLOSSARY.md` with:

```markdown
**Group Source**: A configured connection to a directory that Agnes reads group memberships from, such as Google Workspace or Okta. It only reads; it never changes the directory.
_Avoid_: Group sync provider, directory connector, source
```

- [ ] **Step 5: Write the changelog fragment**

`changelog.d/okta-group-source.md`:

```markdown
### Added
- **Groups from Okta.** An admin can connect Okta as a group source: Agnes reads each user's Okta groups with a
  service app every 15 minutes and mirrors them as read-only groups, without changing how people sign in. Set it up
  in the Group sources panel on the server configuration page or with `agnes admin group-source okta`; the signing
  key is generated in Agnes and only its public part leaves. Requires the Postgres app-state backend. See
  `docs/auth-group-sources.md`.

### Fixed
- **Refreshing groups no longer works for accounts that do not sign in with Google.** `POST /auth/refresh-groups`
  answered with Workspace groups for any account whose email exists in Workspace, including a password account; it
  now answers `409 not_google_account` on the Postgres backend.

### Internal
- The group refresh engine takes a source, so Google and Okta share scheduling, the cross-replica claim and
  audit-on-change. Google behavior is unchanged.
```

- [ ] **Step 6: Run the documentation guards**

```bash
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py \
  tests/test_api_docs_coverage.py -q
```

Expected: `verify_syncmap.py` exits 0; all tests pass.

- [ ] **Step 7: Commit**

```bash
git add docs/auth-group-sources.md docs/auth-groups.md docs/on-prem-deployment.md docs/README.md \
  app/user_docs/admin-access.md GLOSSARY.md changelog.d/okta-group-source.md
git commit -m "docs: Okta group source"
```

---

### Task 12: Live verification against a real Okta org

Everything before this task runs against a fake. This task checks the three things the fake cannot prove and the spec lists as not verified. It needs a person to provide an Okta developer org.

**Files:**
- Create: `tests/test_live_okta.py`

**Interfaces:**
- Consumes: `OktaClient` from Task 6.
- Needs from a person: environment variables `OKTA_LIVE_DOMAIN`, `OKTA_LIVE_CLIENT_ID`, `OKTA_LIVE_KEY_FILE` (path to a PEM whose public key is saved on the Okta app) and `OKTA_LIVE_LOGIN` (a user in at least one group).

- [ ] **Step 1: Write the live tests**

```python
"""Live Okta tests. Run with: pytest tests/test_live_okta.py -m live -v

Requires OKTA_LIVE_DOMAIN, OKTA_LIVE_CLIENT_ID, OKTA_LIVE_KEY_FILE and OKTA_LIVE_LOGIN. Read-only.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.live

DOMAIN = os.environ.get("OKTA_LIVE_DOMAIN", "")
CLIENT_ID = os.environ.get("OKTA_LIVE_CLIENT_ID", "")
KEY_FILE = os.environ.get("OKTA_LIVE_KEY_FILE", "")
LOGIN = os.environ.get("OKTA_LIVE_LOGIN", "")


@pytest.fixture
def client():
    if not (DOMAIN and CLIENT_ID and KEY_FILE and LOGIN):
        pytest.skip("Set OKTA_LIVE_DOMAIN, OKTA_LIVE_CLIENT_ID, OKTA_LIVE_KEY_FILE and OKTA_LIVE_LOGIN.")
    from app.auth.group_sources.okta_client import OktaClient

    return OktaClient(DOMAIN, CLIENT_ID, Path(KEY_FILE).read_text(encoding="utf-8"))


def test_login_lookup_finds_exactly_one_user(client):
    hits = client.find_by_login(LOGIN)
    assert len(hits) == 1 and hits[0].login.lower() == LOGIN.lower()


def test_groups_are_listed_by_stored_id(client):
    user = client.find_by_login(LOGIN)[0]
    assert client.get_user(user.id).id == user.id
    groups = client.list_groups(user.id)
    assert groups, "the live user must be in at least one group"
    print("\n".join(f"{g.type:12} {g.id} {g.name}" for g in groups))


def test_unknown_login_is_empty_and_unknown_id_is_not_found(client):
    from app.auth.group_sources.okta_client import OktaNotFound

    assert client.find_by_login("nobody-" + LOGIN) == []
    with pytest.raises(OktaNotFound):
        client.get_user("00uDOESNOTEXIST0000")
```

- [ ] **Step 2: Run it three ways and record the answers in the PR**

```bash
OKTA_LIVE_DOMAIN=... OKTA_LIVE_CLIENT_ID=... OKTA_LIVE_KEY_FILE=... OKTA_LIVE_LOGIN=... \
  .venv/bin/pytest tests/test_live_okta.py -m live -v -s
```

1. With the service app's "Require Demonstrating Proof of Possession (DPoP) header" **on** (the default). Expected: 3 passed.
2. With that setting **off**. Expected: 3 passed.
3. If the org has an Active Directory or LDAP integration: with a user who is in an imported group. Record whether a row of type `APP_GROUP` is printed. This answers the spec's open question; if no such org is available, write "not verified" in the PR and leave the sentence in `docs/auth-group-sources.md` saying so.

If run 1 fails with `dpop_rejected`, read Okta's error body with a debugger breakpoint in `OktaClient._token`, fix the proof, and add the failing shape to `tests/_fake_okta.py` so the fake rejects it too.

- [ ] **Step 3: Walk the admin flow on a running instance**

On a Postgres-backed dev instance, as an admin signed in with Google:

1. Open `/admin/server-config`, enter the domain, save.
2. Generate a key, copy the request, perform the four Okta steps, enter the client ID, save.
3. Test: your own groups are listed.
4. Turn on. In `/admin/access`, find one of your Okta groups by its Okta name.
5. Remove yourself from that group in Okta. Within 15 minutes plus one request, it is gone from your account in Agnes and the audit log holds an `auth.refresh_groups` row with `source: okta_sync`.
6. Turn off. Your Okta memberships are gone; the group rows are still there.
7. Sign in with a password account whose email exists in Okta: it has no Okta groups.

Record each step's result in the PR description.

- [ ] **Step 4: Commit**

```bash
git add tests/test_live_okta.py
git commit -m "test: live checks for the Okta client"
```

---

### Task 13: Final verification and pull request

**Files:** none new.

- [ ] **Step 1: Sync-map and guards**

```bash
python3 scripts/verify_syncmap.py
```

Expected: exit 0. A warning about added comments means a comment slipped in; remove it.

- [ ] **Step 2: Impacted lane, then the fast lane once**

```bash
source .venv/bin/activate
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q
.venv/bin/pytest tests/db_pg/test_group_sync_state_pg.py tests/db_pg/test_group_engine_sources_pg.py \
  tests/db_pg/test_okta_group_source_pg.py tests/db_pg/test_admin_group_sources_api.py \
  tests/db_pg/test_group_source_cli_parity.py tests/db_pg/test_refresh_groups_origin.py \
  tests/db_pg/test_google_group_resync_pg.py tests/db_pg/test_endpoints_smoke.py -q
```

Expected: all pass. Compare the pass count of the Google files with the Task 1 baseline; it must not be lower.

- [ ] **Step 3: Check the shipped diff for comments, customer names and absolute paths**

```bash
git diff origin/main --stat
git diff origin/main -- app cli src migrations | grep -nE "^\+\s*(#|//)" | grep -vE "noqa|type: ignore"
git diff origin/main | grep -niE "/Users/|/home/" 
```

Expected: the second and third commands print nothing.

- [ ] **Step 4: Review**

Run `/agnes-review --adversarial`. Fix every blocking finding and re-run the affected tests.

- [ ] **Step 5: Open the pull request**

Open it as a draft so CI runs. The description must contain:

- **Baseline** — the Task 1 pass count and the final pass count for the same files.
- **Why** — one paragraph per decision in "Decisions this plan assumes", including the deviation on identity storage and the two decisions not in the spec.
- **How on-prem gets it** — same code path; only outbound destination is the customer's own Okta host, listed in Appendix A.
- **Live verification** — the Task 12 results, including what stayed unverified.
- **Screenshots** — the panel in both themes.
- **Follow-ups** — steps 2 to 4 of the spec; `google_group_sync_state` stays as it is until step 4 moves Google behind the adapter interface.

Mark it ready only after the person who asked for this has seen it run.

---

## Self-review notes

- **Spec coverage:** *The shared engine* → Tasks 2, 3. *Okta: groups via the API* → Tasks 6, 7. *Admin setup* → Tasks 5, 8, 9, 10. *User identity* (Okta rows only) → Tasks 2, 7. *Configuration and secrets* → Tasks 5, 8. *What the customer's IT sets up* (Okta API part) → Tasks 8 (`it_request`), 11. *Account origin gap* → Task 4. Not covered on purpose, each named above as a later plan: the OIDC presets, `microsoft` alias, `oidc_claim`, `entra_directory`, Google behind the interface, Google `sub`, widening `user_external_identities`, `sso_config` multi-row schema.
- **Executed while writing this plan:** the code and tests of Task 2 (model, migration, repository: 14 tests), Task 5 (`okta_keys`, `okta_config`: 22 tests; the config-section test was not run) and Task 6 (client and fake Okta: 18 tests) were extracted from this document and run green, together with the registry, migration-drift and backend-split guards named in Task 2 Step 8. The engine refactor (Task 3), the source (Task 7), the API, CLI and panel were not executed.
- **Known soft spots a reviewer should read first:** the DPoP behavior in `OktaClient` is written from Okta's documentation and proven only against the fake until Task 12 runs; the visual gate baseline in Task 10 depends on local Playwright; `test_duckdb_backend_answers_a_typed_501` and the smoke class depend on fixture accessor names the task tells the implementer to confirm in neighboring tests.
