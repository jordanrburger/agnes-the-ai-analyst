# Postgres migrations playbook

Agnes's app state lives in Postgres (via SQLAlchemy 2.0 + Alembic). Analytics
stays on DuckDB. This document is the operator + developer playbook for the
PG side; the DuckDB inline ladder in `src/db.py` is **frozen** (PG-first
ratchet, A3 — see "The PG-first ratchet (A3)" below): existing
`src/repositories/*.py` ↔ `*_pg.py` pairs and DuckDB schema steps stay
maintained, but no new one may be added. `SCHEMA_VERSION` is pinned at
`src/db.py::FROZEN_DUCKDB_SCHEMA_VERSION`; every new migration from here on
is Alembic-only. See "Adding a PG-only feature" below for the developer
recipe, and "Extending an EXISTING (frozen pre-A3) pair" for the no-schema-
change case on a repo that already has a DuckDB half.

## Module layout

```
alembic.ini                              ; Alembic config, no DB URL
migrations/                              ; revision chain
  env.py                                 ; reads DATABASE_URL / AGNES_DB_URL (legacy alias)
  script.py.mako
  shipped/                               ; append-only ratchet — one empty marker file per id ever shipped (issue #2086)
  versions/
    0001_baseline.py                     ; empty anchor
    0002_audit_log.py
    0003_rbac.py                         ; users + user_groups + members + grants
    0004_ops_triad.py                    ; table_registry + sync_state + sync_history
    0005_config_and_pat.py               ; metric_definitions + instance_templates + PATs
    0006_lookup.py                       ; view_ownership + column_metadata + bq_metadata_cache + user_sync_settings

src/db_pg.py                             ; engine + session singleton
src/models/                              ; SQLAlchemy 2.0 models (one file per cluster)
src/repositories/*_pg.py                 ; Postgres impls (mirror DuckDB ones)

tests/db_pg/                             ; PG fixtures + tests
  conftest.py                            ; pg_engine via testcontainers/embedded/pgserver
  snapshot.py                            ; schema snapshot for round-trip tests
  test_alembic_skeleton.py
  test_alembic_roundtrip.py              ; round-trip + drift discipline
  test_audit_contract.py                 ; cross-engine contract test pattern
  test_*_pg.py                           ; per-cluster PG-side tests

scripts/migrate_duckdb_to_pg/__init__.py ; data migration framework
scripts/migrate_duckdb_to_pg/__main__.py ; CLI: python -m scripts.migrate_duckdb_to_pg
```

## URL resolution

```bash
# Production
export DATABASE_URL="postgresql+psycopg://agnes:***@10.x.y.z:5432/agnes"

# Dev (defaults to a local pgserver-bundled binary; no install needed)
unset DATABASE_URL AGNES_DB_URL  # tests pick up automatically
```

Resolution order: explicit `cfg.attributes["sqlalchemy.url"]` (used by tests) →
`DATABASE_URL` env → `AGNES_DB_URL` env (legacy alias, emits deprecation warning at
runtime). No silent default to SQLite or file paths.

## Local dev via Docker Compose

The repo ships `docker-compose.postgres.yml` as a backward-compatible
**overlay**: existing `docker compose up` continues to run the
DuckDB-only path; adding the overlay brings up a Postgres service plus
a one-shot migrate service.

```bash
# Bring up app + Postgres, run migrations, then start uvicorn
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up

# Or set once in your shell so plain `docker compose up` picks it up
export COMPOSE_FILE=docker-compose.yml:docker-compose.postgres.yml
docker compose up
```

What the overlay does:

- Adds a `postgres:16-alpine` service with a named volume (`postgres_data`).
- Adds a one-shot `migrate` service that runs `python -m app.db_migrate`
  (shipped in the image) against the Postgres above, then exits.
- Wires `DATABASE_URL=postgresql+psycopg://agnes:${POSTGRES_PASSWORD}@postgres:5432/agnes`
  into both `migrate` and `app`. The `app` service waits for `migrate`
  to exit 0 before booting uvicorn, so a botched upgrade blocks the
  whole stack with a clear log trail.
- Binds Postgres to `127.0.0.1:5432` on the host so a misconfigured
  firewall can't expose it to the public internet.

`POSTGRES_PASSWORD` is read from `.env`; defaults to `agnes` for
zero-config local dev (change before any multi-user / exposed
deployment).

## Production wiring

For managed Postgres (Cloud SQL, RDS, Azure DB), **do NOT use the
postgres overlay** — point `DATABASE_URL` at the managed instance and
run the migration step in your deploy pipeline.

### Cloud SQL — TCP from private IP

```bash
# In .env or Secret Manager → injected into the systemd unit's
# EnvironmentFile= (or container env)
DATABASE_URL=postgresql+psycopg://agnes:${PG_PW}@10.x.y.z:5432/agnes
```

### Cloud SQL — Unix socket (Cloud SQL Auth Proxy or private IP)

```bash
# Note the URL-encoded socket path: %2F = /
DATABASE_URL=postgresql+psycopg://agnes:${PG_PW}@/agnes?host=/cloudsql/${PROJ}:${REGION}:${INST}
```

The `cfg.attributes["sqlalchemy.url"]` trick in `migrations/env.py`
exists specifically so the `%`-encoded socket path doesn't break
configparser's interpolation.

### Migration step in CI/CD

Run `python -m app.db_migrate` against the production DB **before** the new
image starts serving traffic — this is the standard expand-then-deploy
pattern. The migration is idempotent (re-running on a head DB is a
no-op), so a re-deploy after a failed image pull is safe.

```bash
# Recommended pattern: a one-shot pre-deploy job in your pipeline
docker run --rm \
  -e DATABASE_URL="${DATABASE_URL}" \
  ghcr.io/keboola/agnes-the-ai-analyst:${IMAGE_TAG} \
  python -m app.db_migrate

# Then deploy the app image. The image already contains alembic + the
# migrations dir — no extra build step needed.
```

> **Startup self-migration (#636).** On a Postgres backend the app brings the
> schema to the image's Alembic head **itself at boot**, mirroring the DuckDB
> ladder's self-migration on connect: when the DB is behind (or never
> stamped), the pending migrations are applied in-process under a Postgres
> advisory lock, so concurrent replicas serialize and the late starter
> no-ops. Set `AGNES_PG_AUTO_MIGRATE=0` to disable this and **fail closed at
> boot** instead — for deployments whose pipeline owns migrations via the
> pre-deploy `python -m app.db_migrate` above (the error names the current and
> head revisions). Three cases always fail closed regardless of the flag: a DB
> *ahead* of the image (app rollback after a newer image migrated — roll the
> image forward, never auto-downgrade), a failed upgrade (never serve on
> a half-migrated schema), and a renumbered-revision repair whose schema check
> has not passed (see *When the boot refuses after a repair*). With the flag set
> the boot applies nothing: on a database with no repair pending it does one extra
> read and otherwise behaves as before. `python -m app.db_migrate` ignores both
> flags, so a separate migrate step still migrates. For emergency recovery only, set
> `AGNES_SKIP_PG_REVISION_CHECK=1` to boot past all of it (you will hit
> schema errors until you migrate), and remove it afterwards. DuckDB backends self-migrate on connect
> and are unaffected.

For rollback discipline: every Alembic revision in this repo has a
real `downgrade()` body, validated by `test_full_chain_roundtrip` on every PR and by
`test_pairwise_roundtrip` on every PR that changes a migration. To roll a database back, stop every app
process and use the helper, which takes the schema to the exact revision set of
a release (run it from the image you are leaving, so it knows every applied
revision):

```bash
# From a checkout with the release tags (reads migrations/versions at the tag):
DATABASE_URL=... python scripts/ops/alembic_downgrade.py --target-ref v1.6.0 --dry-run
DATABASE_URL=... python scripts/ops/alembic_downgrade.py --target-ref v1.6.0

# Inside the image there is no git history: name the target's head ids instead.
docker run --rm -e DATABASE_URL=... ghcr.io/keboola/agnes-the-ai-analyst:${IMAGE_TAG} \
  python scripts/ops/alembic_downgrade.py --target-rev <head-id> --dry-run
```

Never use `alembic downgrade -1` (or `<rev>-1`): it is a relative walk, so
when the revision graph has more than one head it reverts an arbitrary branch,
more than one revision, or fails with "Ambiguous walk". The helper reverts
exactly one revision per step, only one that no other applied revision depends
on.

### Copilot upgrade and rollback

Copilot schema changes apply on application upgrade, independently of its
rollout switch. Revisions `0497_chat_early_admission` and
`0498_copilot_background_runs` validate existing data and add constraints/indexes
under table locks, with a five-second lock timeout and 120-second statement
timeout. Admission validation can block reads too. The published
`0499_copilot_gateway_foreground` schema remains for historical runtime references;
removing its active executor does not remove that DDL. `0500_llm_call_intents`
creates an empty table without backfilling old requests.

Before adopting an image with these revisions, drain active chat work, preserve
a verified Postgres backup and rehearse that exact image's migrations on a
restored copy. Record elapsed time and resulting revision; schedule a maintenance
window where the table size or workload requires it. The managed upgrade helper's
pre-migration targets the actual database before replacing serving containers.
A timeout leaves adoption blocked for investigation and a planned retry; do not
remove required constraints, stamp ahead or bypass revision verification.

If the engine must be withdrawn after upgrade:

1. Turn off `copilot_conversations` to refuse new model/admission work. Pending
   undispatched questions settle with `admission_disabled`; their saved messages
   and status/Stop receipts remain. Stop active work and verify its exact
   termination before changing providers or runtimes. Valid completed background
   results wait for re-enable without spending retry attempts.
2. Prefer a correction on the same or newer schema, or a tested rollback image
   that explicitly understands the current schema and receipt contracts. Keep
   compatible gateway, worker, sidecar and sandbox images together. A tag-only
   rollback does not reverse DDL, and an older image correctly refuses a database
   ahead of its migration head.
3. If an older schema is required, stop every application, gateway, worker and
   other writer, then use the exact-target downgrade helper above in dry-run mode
   from the image being left. Admission downgrade refuses **every** remaining
   `chat_turns` row with `generation IS NULL`, including terminal receipts; merely
   emptying the pending queue is insufficient. A reviewed maintenance plan must
   preserve the required transcript, usage and receipt evidence and explicitly
   retire those unowned receipts before the downgrade can proceed. There is no
   automatic receipt-retirement step in this release. Keep the newer image until
   that plan and the exact target schema have been tested on a restored copy.
4. Restoring the verified pre-upgrade database and matching release is an
   alternative only under the operator's recovery plan, including recovery or
   explicit acceptance of writes made after that backup. Never combine an old
   image with an unmodified newer database or treat flag-off as a schema rollback.

The registry rollback workflow re-points image tags only. It neither implements
receipt retirement nor restores a database. After any recovery, verify the actual
image identity, exact schema head, historical references and retained messages
before reopening admission. Do not use `AGNES_SKIP_PG_REVISION_CHECK` as the
rollout's rollback mechanism.

### Connection-pool tuning

`src/db_pg.py` defaults to `pool_size=5, max_overflow=10, pool_timeout=30s`
— i.e. up to 15 concurrent connections per app process, each request
waiting up to 30s for one before failing. Cloud SQL's per-instance
connection cap (default 100, configurable up to thousands depending on
tier) is the binding constraint. For a 3-VM MIG running 1 uvicorn
worker each, 3 × 15 = 45 connections — comfortably inside the default
cap. Scale `pool_size` proportionally if you increase uvicorn workers
per VM.

Override with `AGNES_PG_POOL_SIZE` / `AGNES_PG_MAX_OVERFLOW` /
`AGNES_PG_POOL_TIMEOUT_S` (env vars, see `config/.env.template`) — the
defaults above are unchanged unless set. A process running the
`extraction` worker lane (`AGNES_WORKER_LANES=extraction`, see
`app/worker/runtime.py` and the `extraction-worker` compose service)
sizes `pool_size` automatically when `AGNES_PG_POOL_SIZE` is unset:
`extraction.concurrency + extraction.facts.concurrency`, capped at 64 —
a corpus-extraction slot and a facts-extraction pass each hold a
connection for their whole run, not per-statement, so the plain
request-scoped default of 5 starves under concurrent crawls + facts
passes (live finding, 2026-09: the pool exhausted 30×/10min under 2
facts passes + 4 crawls sharing one engine, failing 44 documents'
ingest with `TimeoutError` and forcing 27 facts-LLM-cache lookups to
fall through to a paid model call). Every other role/process is
unaffected. The resolved pool settings are logged once, at engine
creation.

When a caller gives up waiting for a connection, the process logs a warning,
`database connection wait timed out`, at most once a minute per connection pool
(a process normally has one). It lists everything holding or waiting for a
connection in that pool, grouped by the code that asked for it, with the oldest
age in each group: `held` has a connection,
`connecting` has passed the thread limit and is waiting on the pool or its
liveness check, `waiting` has not passed the thread limit yet. The
`connection_holds` field repeats this per connection with its thread and request
id. Many old `held` entries from one place point at that code; many `connecting`
entries and few `held` ones point at the database not answering, where a larger
pool would not help. The line holds code locations and ids, never SQL or
parameters.

Worker threads (FastAPI's sync handlers, `asyncio.to_thread`, the job
worker, and any thread running its own `asyncio.run` loop) share all but two
of those connections; the last two are kept for code running on the app's
event loop, which the lifespan registers at startup. A pool of three or fewer
connections keeps one for the threads and reserves only the rest. A synchronous database call on the loop
blocks every request until it gets a connection, so without the reserve a
burst of threads that drains the pool froze the whole process for up to
`pool_timeout` (live finding, 2026-10-28: about 90 memory-check sessions in
20 minutes on the default 5 + 10 pool). Threads queue for their share first
come, first served. A thread waits up to `pool_timeout` for its turn and
then fails with the pool's usual `TimeoutError`. If the event loop is
holding more than its two connections at that moment, the thread can wait up
to `pool_timeout` once more for a connection. New code still keeps database
calls off the loop.

## Running migrations

```bash
# Upgrade to every head (never `upgrade head`, which refuses several heads)
DATABASE_URL=... alembic upgrade heads

# Downgrade to a release's revision set (never `alembic downgrade -1`)
DATABASE_URL=... python scripts/ops/alembic_downgrade.py --target-ref <tag> --dry-run

# A new revision (never `alembic revision`)
python3 scripts/dev/new_migration.py <slug>
```

All pending revisions run in one transaction, so a failed run leaves the
database exactly where it started and the running image keeps serving. The
cost is that Postgres-side work one revision leaves queued reaches every later
revision of the same run. A table carrying a `DEFERRABLE INITIALLY DEFERRED`
constraint queues a deferred check for every row a revision inserts, every
update that changes the constrained columns, and every update of a row already
written earlier in the run (a table rewrite counts), and any later
`ALTER TABLE` on it in the run fails with `cannot ALTER TABLE ... because it
has pending trigger events`. So, for such a table: inside a revision, put
every `ALTER TABLE` before any `UPDATE`, `INSERT` or `DELETE` of its rows, and
end a revision that changes its rows with `SET CONSTRAINTS <name> IMMEDIATE`
followed by `SET CONSTRAINTS <name> DEFERRED`, which runs the queued checks at
once and leaves nothing for a later revision.

## Two pull requests that add a migration

A revision id never changes, and the chain may have several heads. Two pull
requests written against the same `main` each add a revision whose
`down_revision` is the head they saw. Git merges the two files without a
conflict, Alembic loads two heads, and a database upgrades both with
`alembic upgrade heads`, which is what the app, `python -m app.db_migrate` and
the compose `migrate` service already run.

Create a revision with:

```bash
python3 scripts/dev/new_migration.py <slug>
```

It writes `migrations/versions/YYMMDD_<slug>.py` and the empty marker
`migrations/shipped/<revision_id>`. The id is the date plus the slug and fits
the 32 characters of `alembic_version.version_num`. `down_revision` is every
head of your tree, as a tuple when there are several, so the revision always
runs after everything its author could see. Fill in `upgrade()` and an exact
`downgrade()`.

**The date is only a name.** Order comes from `down_revision`, never from the
id. A revision dated earlier than one a database has already applied is a new
node in the graph; `upgrade heads` applies it on top of that database.

**Only backward references, and no redundant ones.** Never use `depends_on`, and
never list in `down_revision` a revision that another listed parent already
descends from. Alembic does not keep such a revision in `alembic_version`, and
sibling revisions that name it later fail `upgrade heads` with `KeyError`
(#4400, E24). `tests/test_alembic_revision_ratchet.py` rejects both.

**Two siblings that touch the same object.** Siblings may run in either order.
`tests/db_pg/test_alembic_head_order.py` guards this: when the tree has several
heads it upgrades an empty database through every ordered pair of heads and
fails when one order raises or the schemas differ. It runs on the merged tree,
so the second of two clashing pull requests finds out after merging `main`, or
in the merge queue. The fix is to order them: point the unmerged revision's
`down_revision` at the sibling now on `main`. If that sibling descends from the
old parent, it replaces the old parent; otherwise list both. Reset any dev
database that already applied the revision, because it would skip the sibling.
The test compares schemas only, so order an `UPDATE` whose result depends on
the order the same way. When several heads accumulate on `main`, the next
revision made with `new_migration.py` follows all of them, so the count does
not keep growing.

**Never rename or renumber a revision.** `release.yml` builds a `:dev-<slug>`
image on every branch push and that image migrates its database at boot, so any
pushed id may already be applied somewhere. Merging `main` into a branch never
conflicts under `migrations/versions/`. A branch older than the dated ids can
conflict on `migrations/HEAD`: delete that file, `main` no longer has it. If a
conflict does appear under `migrations/versions/`, two revisions share one id:
`git merge --abort` and ask a person, because a database may already carry that
id.

**Legacy ids.** Revisions up to `0723_artifact_query_timing` are numbered
`NNNN_name`; they stay as they are, with their `migrations/renumbered/*.json`
boot repairs (see the next section). No new repair file is written, because a
dated id is not renamed. A database stamped with a dated id this image does not
know is AHEAD of the image (roll the image forward), never stranded.

## A revision on more than one branch

This applies to every branch that instances deploy from besides `main`, to a
cherry-pick in either direction, and to merging such a branch back.

Alembic treats every ancestor of a stamped revision as applied. So a revision
that is already on a branch instances deploy from keeps its id and its
`down_revision`. Give it a new parent and every database that ran it skips that
parent: the upgrade succeeds, the app boots, and the objects are missing. Those
databases cannot be reset. "Point your `down_revision` at the sibling" in the
section above is only for a revision that is not yet on the target branch.
`scripts/verify_syncmap.py` (rule `migration-reparented`) blocks a change that
gives a revision present on the target branch a parent outside its old
ancestry; the lift of [a patch release](#a-migration-a-patch-release-carries)
stays allowed. CI runs it on pull requests into `main`, `integration` and
`release/**`. For another branch run it yourself:

```bash
python3 scripts/verify_syncmap.py --base origin/<branch> --migration-parents
```

It only compares with the target branch, so it cannot see a revision that was
re-pointed while being picked: compare a picked file with its source.

**Merge `main` into the branch, or the branch into `main`.** Keep every id and
parent. Two heads are expected, and the next revision made with
`new_migration.py` follows both. A conflict on `migrations/HEAD` (a branch older
than the dated ids) is resolved by deleting the file.

**Cherry-pick a revision.** Take the file and its `migrations/shipped/` marker
byte for byte. If the tree then fails to load with `KeyError: '<parent>'`, the
pick left a parent behind: pick that revision too. If the parent must not come,
leave the original where it is and write a new revision with
`new_migration.py` whose `upgrade()` is idempotent, so the database that ran the
original can run it as well.

**One change under two ids.** Every database must be able to run both files:

- The revision on `main` owns the body and creates with `IF NOT EXISTS`
  (`if_not_exists=True`, `ADD COLUMN IF NOT EXISTS`). Editing its body is safe:
  a database that ran it does not run it again. Keep its `downgrade()`.
- The other copy keeps its file, id and parents, and its `upgrade()` and
  `downgrade()` become `pass`. Two copies that both drop would fail a downgrade.
- Empty the copy in the merge commit that brings the two files together, never
  earlier: until then it is the only thing that creates those objects on its
  branch.

`IF NOT EXISTS` accepts an object of any shape, so use it only when both bodies
build the same thing. If they differ, add a new revision that converges them.

**No downgrade back across that merge.** Once a database holds both ids, a
downgrade to a build that has only the copy runs the `main` revision's
`downgrade()`, which drops the objects, while the copy stays stamped and never
creates them again. Roll forward instead; if the older build is required,
restore the database backup taken before the upgrade.

**An instance on a side branch cannot run a plain `main` image** until `main`
holds every revision the instance ran. The boot refuses and names the unknown
revision (a numbered id can be reported as stranded). Deploy an image that has
it; never stamp over it.

| What fails | Cause | Fix |
|---|---|---|
| `DuplicateTable` or `DuplicateColumn` after merging two branches | one change under two ids | *One change under two ids* above |
| `KeyError: '<revision>'` while Alembic loads the tree | a cherry-pick left a parent behind | *Cherry-pick a revision* above |
| `verify_syncmap` reports `migration-reparented` | a revision on the base was re-pointed | restore its `down_revision`; fix with a new revision |
| `test_alembic_head_order.py` fails, your revision is not on the target branch | siblings touch one object | order them (section above) |
| the same, both revisions already deploy somewhere | siblings touch one object | make both bodies run in either order; converge what still differs with a new revision |
| the roundtrip tests fail on `DROP ... does not exist` | two revisions drop one object | empty the copy's `downgrade()` |
| an instance refuses to boot on an unknown revision | the image lacks a revision the database ran | deploy an image that has it |

## A database stranded by a renumbered revision

Revision ids are immutable once shipped — see
`migrations/shipped/`, the append-only directory of marker files
`tests/test_alembic_revision_ratchet.py` checks on every PR. This section is
what to do when that discipline was violated before the ratchet existed
(issue #2086: `facts_ingest_runs` shipped as `0077_facts_ingest_runs`, then
got renumbered to `0078_facts_ingest_runs` when `0077_ontology_drafts` was
inserted ahead of it).

**What the state is.** A database that had already applied the OLD id is
stamped in `alembic_version` at a string no image's `migrations/versions/`
contains any more — not the current one, not any past or future one, because
the id itself stopped existing the moment it was renamed. `assert_pg_at_head`
cannot tell this apart from a plain app rollback by the stamped string alone,
so it disambiguates using this repo's strict `NNNN_name` numbering: an
unknown id whose leading 4-digit prefix is <= the shipped head's prefix
cannot have come from a newer image (a newer image's head number only goes
up), so it must be a **STRANDED** database rather than one that is merely
**AHEAD** — a distinct `RuntimeError` names the id and says so, instead of
telling the operator to "roll the image forward" (impossible: no image knows
that id) or restore a backup (usually unnecessary: the database's data is
fine, only its migration bookkeeping is confused).

**Why stamping forward without applying the skipped revision is unsafe.** The
stranded id is missing exactly the migration(s) that were inserted ahead of
it when it got renumbered — in the #2086 case, the `ontology_drafts` table.
Simply `UPDATE alembic_version SET version_num = '<the new id>'` would tell
Alembic "you are here" for a database that is NOT actually there: every
later migration that assumes `ontology_drafts` exists (a `add_column` on it,
a foreign key into it, …) now runs against a schema silently missing it, and
future `alembic upgrade heads` runs never revisit the gap because, as far as
Alembic is concerned, that step is already behind it.

**The automatic repair.** `src/db_pg.py`'s `RENUMBERED_REVISION_REPAIRS` maps
a stranded id to the revision(s) that were inserted ahead of it and the id
that now occupies its old position in the chain. It merges the hand-written
`CATALOGED_REVISION_REPAIRS` with the `migrations/renumbered/*.json` files
`migrations/renumbered/` holds (the legacy repairs of the previous section). `ensure_pg_at_head()` (the
self-migrating startup path — see "Adding a PG-only feature" below for how
that path fits together) checks the DB's stamped revision against this map
before its normal behind-head upgrade: on a match it applies the listed
revision(s)' DDL directly, then atomically re-stamps `alembic_version` to the
map's target id (guarded by `WHERE version_num = <the stranded id>` plus a
rowcount check), then falls through to the ordinary upgrade-to-head — so one
boot cycle both repairs the gap and catches the database up to the image's
real head. `assert_pg_at_head()` — the check-only path used where
`ensure_pg_at_head()` doesn't run — never applies this repair itself; it only
names it.

The published Copilot branch ending at `0479_llm_call_intents` is one such
case: its four revisions now follow `0495_artifact_visits_reader` as
`0497_chat_early_admission` through `0500_llm_call_intents`. Its repair
applies only the twenty artifact revisions from `0476_artifact_working_copy_page`
through `0495_artifact_visits_reader`, then stamps `0500_llm_call_intents`.
It preserves the already applied admission, background-run, executor and
call-intent schema and rows. Earlier published Copilot revision ids retain
their own repair routes to the same current chain.

The repair tolerates objects that already exist, because an operator may have
applied some of the DDL by hand or the stranded id's own revision may have
created the same object. Each statement a listed revision issues through
`alembic.op` runs in its own savepoint. A duplicate-object error skips that one
statement and the rest of the revision still runs. Three things roll the whole
repair back and refuse the boot, with the database still on the stranded id: any
other error, a duplicate-object error from a statement the revision runs directly
on `op.get_bind()`, and a data statement (`INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`,
`MERGE`) after a skip in the same revision, because that backfill may already have
run and running it twice can damage rows. After such a refusal, finish that
revision by hand and re-stamp, as in the recipe below.

A skip only proves that something of that name exists, and a revision guarded by
its own catalog check (`if table exists: return`) stops without raising anything.
So the re-stamp also records the stranded id in a comment on `alembic_version`,
in the same transaction, and once the database reaches head the boot compares it
with the SQLAlchemy models that `test_no_model_migration_drift` holds equal to the
migration chain. The comparison counts only what the replayed revisions name: a
gap whose table and object are both named by the upgrade code of one revision in
that repair's `apply`. Docstrings, `downgrade()` and `table.column` foreign-key
targets do not count. Extra objects and differences elsewhere in the schema are
ignored, so drift that has nothing to do with the repair should not refuse the boot.
A table a revision only refers to can still count if that revision also uses the
column's name, and then the fix is the same as for any other refusal. Anything counted
refuses the boot and is named in the error: tables, columns and their types,
nullability and defaults, indexes, unique constraints and foreign keys. The comment
stays until the comparison passes, so a crash, a failed upgrade or a refused boot is
checked again on the next boot, with `AGNES_PG_AUTO_MIGRATE=0` as well. A database
with no comment is never compared, and ordinary migrations never run through any of
this. A database role that does not own `alembic_version` cannot clear the comment: it
still boots once the check passes, and the check repeats on each boot until a boot or
`python -m app.db_migrate` runs as the owning role. `app.db_migrate` exits 0 either
way, so read its log for the warning.

The comparison has limits. Check constraints, views, triggers, functions and
sequences are not in the models, so a guarded revision that stops early can still
leave one of them missing. A name a revision builds at run time is not seen. A
revision that deliberately skips an index on a large table declares it: a
module-level `deferred_indexes(bind) -> set[str]` that applies the revision's own
skip rule to the database, returns the index names it leaves for an operator, and is
what its `upgrade()` uses (`migrations/versions/0642_inbox_push.py`). While the repair
replays the revision it records what `deferred_indexes` returned when that `upgrade()`
called it, so the record is the decision the replay made, with no second count, and writes the names into the
pending-check comment on `alembic_version`, beside the repaired ids. The comparison reads that
recorded set and never re-evaluates the rule, so a table pruned below the threshold
after the replay does not turn a deferred index into a gap. It does not count a
missing index in that set, and still counts every other gap. A revision that skips
an index without declaring it makes that repair refuse until the index exists.

**When the boot refuses after a repair.** Only a database whose `alembic_version`
holds a key of `RENUMBERED_REVISION_REPAIRS`, or whose comment records one, can
reach these errors. Start by reading both:

```sql
SELECT version_num FROM alembic_version;
SELECT obj_description('alembic_version'::regclass);
```

- *"The repair of renumbered revision(s) ... left the schema short of what those
  revisions create"*: the repair and the upgrade have committed. Add what the
  error lists, taking the definition from the revision file, or restore a backup,
  and restart. The check runs again and clears the comment when it passes.
- *"Automatic repair of renumbered revision ... failed"*: nothing changed and the
  database is still on the stranded id. The cause follows in the error, often a data
  statement after a skip. Finish that revision by hand, confirm its backfill ran,
  and follow the recipe below for the rest of that repair's `apply` list and the
  re-stamp.
- *"Automatic Alembic upgrade to head failed"* with a duplicate-object error: the
  repair has committed and its `apply` list reaches past its `stamp`, so the upgrade
  replays revisions that already ran. Seven old branch ids have this shape,
  `0289_artifact_follows_and_events` and `0296` to `0301` of the same name; `main`
  and release tags never carried them, so only a database a branch image migrated can
  be on one. Re-stamp to the last revision in the list and restart:
  `UPDATE alembic_version SET version_num = '0311_sharepoint_chat_marks';`

`AGNES_SKIP_PG_REVISION_CHECK=1` boots past all of these in an emergency, on a schema
that may be missing what the error named.

**Generic manual recipe**, for a stranding this map does not (yet) cover, or
for an operator who wants to apply the fix by hand instead of relying on the
next boot's auto-repair:

```bash
# 1. Identify the gap: which revision(s) exist in the CURRENT chain between
#    the stranded id's old position and where it was renumbered to. Read the
#    migration file(s)' upgrade() bodies — do not guess; a botched CREATE TABLE
#    against a database whose real state you're unsure of is the failure mode
#    this whole section exists to avoid.

# 2. Apply exactly that DDL by hand (adapt column/table names — this is
#    illustrative, not literal SQL to paste):
psql "$DATABASE_URL" -c '
    CREATE TABLE <the_skipped_table> (
        id VARCHAR PRIMARY KEY,
        ...
    );
    CREATE INDEX <the_skipped_index> ON <the_skipped_table> (...);
'

# 3. Re-stamp alembic_version — guarded by WHERE + a rowcount check so an
#    unexpected concurrent change is caught rather than silently overwritten:
psql "$DATABASE_URL" -c "
    UPDATE alembic_version
       SET version_num = '<the id that now occupies the old position>'
     WHERE version_num = '<the stranded id>';
"
# Confirm exactly one row changed ("UPDATE 1") before continuing.

# 4. Restart the app. ensure_pg_at_head() (or a manual `alembic upgrade
#    heads`) picks up from the freshly-stamped id and migrates the rest of
#    the way normally — the stranded id no longer matches any
#    RENUMBERED_REVISION_REPAIRS key, so this is now an ordinary
#    behind-head upgrade.
```

Whichever path is used, **never renumber a revision id to "fix" this** — that
only moves the strand to whichever id gets reused. Register the repair in
`RENUMBERED_REVISION_REPAIRS` once identified, so the next database (or the
next operator) that hits the same stranded id self-heals on its next boot
instead of needing this recipe again.

**Branch builds that shipped other ids: the source-access revisions.** Images
built from the BigQuery source-permissions branch carried its two revisions
under several ids while `main` moved underneath it. The ids that ship are
`0184_source_user_credentials` (on `0183_artifact_search_reindex`) and
`0185_chat_session_origin`, the ones the last branch images used, so a
database those images migrated needs no repair. Because that line never ran
`main`'s `0184_chat_upload_storage`, the two lines are joined by an empty
merge revision, `0186_merge_source_access` (down revisions
`0184_chat_upload_storage` and `0185_chat_session_origin`), and
`0187_table_enforcement_mode` (the per-table BigQuery enforcement override)
follows the merge. A database at either `0184_chat_upload_storage` or
`0185_chat_session_origin` upgrades to head the ordinary way.
`RENUMBERED_REVISION_REPAIRS` carries one entry for each older id an earlier
branch image stamped (`0179_source_user_credentials`,
`0180_source_user_credentials`, `0181_source_user_credentials`,
`0181_chat_session_origin`, `0182_source_user_credentials`,
`0182_chat_session_origin`, `0183_chat_session_origin`): each applies the
`main` revisions that branch never ran, up to `0183_artifact_search_reindex`,
then re-stamps to `0184_source_user_credentials` or
`0185_chat_session_origin`, and the merge brings in the rest.

## A migration a patch release carries

A patch release (`release_cut.py --patch` on `release/YYYY.W`, see
[`RELEASING.md`](RELEASING.md#cutting-on-a-release-branch-release-branch-cutyml))
is cut from the release tag, not from `main`. When the fix it carries adds an
Alembic revision `F`, that revision names as parents `P` (one or several) the
heads `main` had when it was written, and the release may lack them. `R` is the
release's set of heads (`alembic heads` in a checkout of the tag `vYYYY.W.P`).
Neither obvious pick works:

- **Cherry-pick as it is.** The release tree no longer loads (`KeyError: '<P>'`),
  so the patch image does not start.
- **Re-parent `F` onto `R` on the release branch only.** The patched database
  is stamped `F`. The next full release has `F` after `P`, so Alembic treats
  every revision between `R` and `P` as applied and skips them: the instance
  boots without an error, with those tables missing.

Several heads do not change this: the problem is a parent the release lacks,
not the number of heads. When every `P` is in the release, the pick needs no
lift. Otherwise `F` is first **lifted** on `main`, in an ordinary pull request,
and the patch then picks that file byte-identical to `main`, together with its
`migrations/shipped/<F>` marker, so every later
release carries `F` exactly as the patched database has it. `C` is every
revision whose `down_revision` lists `F`:

- `F`: `down_revision` = the heads of `R` that `F` descends from on `main`
  (`R'`; a tuple when there are several), and the same ids in its `Revises:`
  line. A head of `R` that `F` does not descend from stays out. When `F`
  descends from no head of `R`, stop and plan the patch with the release
  operator.
- Each `C`: `F`'s old parents `P` join `F` in its `down_revision`, except a `P`
  that another parent of `C`, `F` included, already descends from in the
  lifted tree.
  `C` keeps its body and becomes the merge point of the two lines.
- No `C` (`F` is a head on `main`): nothing more. `F` stays a head, an old
  parent that no other revision follows becomes a head too, and the next
  revision made with `new_migration.py` follows all of them. No empty merge
  revision is needed.

```text
before   R ─ … ─ P ─ F ─ C ─ … ─ heads
after    R ─ … ─ P ─ C ─ … ─ heads
         └── F ──────┘
release  R ─ F
```

No revision id changes, so nothing goes into `migrations/renumbered/`. Its
records name only legacy `NNNN_name` ids, so they matter only when `F` is one:
a record whose `stamp` is `F` no longer implies the revisions between `R` and
`P` after the lift, so it keeps its `apply` entries, appends `C` and stamps `C`;
when `C` also merges another line, the record lists that line's revisions the
database has not run before `C`, in dependency order.
A record that stamps a revision whose ancestry the lift does not change stays
as it is.

After the lift, `F` and the revisions between `R` and `P` sit on sibling lines,
so they run in either order: the patched database runs `F` first, one already
at `P` runs `F` after them. The same holds for each head of `R` that `F` does
not descend from. `F` must therefore commute with all of them: when `F` needs
something one of them creates, or both touch the same table, column, index,
constraint, default or rows (a backfill counts), treat the order as changing
the result: proving otherwise takes more review than a patch is worth, so the
fix waits for the next full release. `tests/db_pg/test_alembic_head_order.py`
permutes only the tree's current heads, so it does not replace this reading.

A database that a `main` build migrated to exactly `F` (its build had `F` as a
head) really holds both lines, but the lifted chain reads a lone `F` as missing
everything between `R` and `P`. Before the lifted `main` reaches it, add a
row for each `P` that no row of `alembic_version` descends from in the lifted
tree, with the application stopped, in one transaction, keeping every row it
has: `BEGIN; INSERT INTO alembic_version VALUES ('<P>'); COMMIT;`. A `P` that
another row already covers stays out: Alembic refuses overlapping rows. Never
restamp a database the patch migrated: it is
also at `F` but lacks those revisions. A database at any other revision
upgrades without help.

A build from before a lift names `F` with its old parents, so the lifted file
gives the same id a different ancestry, and `scripts/ops/alembic_downgrade.py`
reads the lifted tree of the image it runs in. To roll back from inside the
image to such a build whose heads include `F` itself or a revision before `C`,
repeat `--target-rev` for every head of the target build and for each `P` the
target build has (an ancestor of its heads in its own tree) that none of those
heads descends from in the lifted tree (for the
`0708_drop_data_app_signals` lift:
`--target-rev 0707_chat_message_copied_from --target-rev 0708_drop_data_app_signals`),
and check the dry run reverts nothing the target build has. A lone `F` makes
the helper revert everything on the main line that the release does not have.
The helper leaves the lifted tree's heads in `alembic_version`, which the old
build reads as overlapping (`P` is an ancestor of `F` there): after it, with the
application stopped, replace the rows with exactly the target build's heads in
one transaction. When the build's heads are `C` or later, its own head ids are
enough, because `C` descends from both lines.

The full procedure, with the commands for the pick and its checks, is the fleet's
[hotfix reference](https://github.com/keboola/agnes-fleet/blob/main/.claude/skills/agnes-release/references/hotfix.md#a-patch-that-carries-a-migration).

## The PG-first ratchet (A3)

Postgres is the canonical app-state backend and the only one that grows. The
DuckDB app-state backend is frozen: the existing DuckDB↔PG repository pairs
and the `src/db.py` migration ladder stay maintained (bugfixes, contract
tests, method parity) until a later cleanup deletes them, but no new DuckDB
app-state surface is added — no new `src/repositories/<name>.py` DuckDB
module, no new `_REGISTRY` entry with a DuckDB backend, and no new
`_vN_to_v(N+1)` step in `src/db.py`. The freeze covers app-state only:
analytics DuckDB, the `extract.duckdb` contract, `analytics.duckdb` and DuckDB
extensions such as BigQuery or FTS are untouched and stay DuckDB-only by
design.

Static ratchets hold the freeze in place:

- `tests/test_repository_registry.py::test_registry_backends_are_symmetric` —
  a `_REGISTRY` entry carries every backend (a frozen pre-A3 pair) or
  Postgres only, never DuckDB alone.
- `tests/test_repository_registry_pg_first_ratchet.py` and
  `tests/db_pg/test_repo_module_pg_first_ratchet.py` — pin the frozen keys and
  modules, so no new full pair or DuckDB-only module appears, even a
  well-formed one.
- `tests/test_db_schema_version_frozen.py` — keeps `SCHEMA_VERSION` at
  `src/db.py::FROZEN_DUCKDB_SCHEMA_VERSION`, the ceiling of the DuckDB ladder.

Every caller reaches a repository through its `*_repo()` factory in
`src/repositories/__init__.py`, never by instantiating the class or calling
`get_system_db()` directly, whatever backends the repo has. Two guards check
this. `tests/test_backend_split_guard.py` is static: it scans for direct repo
instantiation and `get_system_db()` callers. The status-parity sweeps built on
`tests/db_pg/_parity_sweep_util.py` are dynamic: they drive both backends
through a `TestClient` and diff the HTTP status of every parameter-free route.
A route backed by a PG-only repo is expected to diverge, so it is listed
(route → one-line reason) in the `_PG_ONLY_ROUTE_EXEMPTIONS` dict of the sweep
that covers it (`tests/db_pg/test_get_status_parity_sweep.py` or
`tests/db_pg/test_mutation_status_parity_sweep.py`), and
`assert_pg_only_exemptions_fail_clean` still requires the DuckDB side to
answer the typed `501` with `body["error"] == "requires_postgres_backend"` —
not a raw 500, and not an unrelated 4xx.

On an existing frozen pair, a Postgres-only optimisation needs a DuckDB path
too: if a query uses a PG-native construct such as a window function, the
DuckDB sibling either uses the same syntax (DuckDB supports most of PG's
window functions) or implements an equivalent in DuckDB's dialect. A schema
change on such a pair is Alembic-only, like any other (see the end of
"Extending an EXISTING (frozen pre-A3) pair").

Future backends join through the same factory layer, whatever happens to the
frozen DuckDB backend; `src/db_state_machine.py` already reserves the
`DUCKDB_QUACK` value for DuckDB's multi-process protocol.

## Adding a PG-only feature (post-A3)

**This is the default path for any new app-state table or repository.** The
DuckDB app-state backend is frozen (see "The PG-first ratchet (A3)"
above) — a new feature never touches `src/db.py` or gets a DuckDB
repo module.

1. **Define the SQLAlchemy model** under `src/models/<cluster>.py`. Import
   `Base` from `src.db_pg`, and add the import to `src/models/__init__.py`.
2. **Create the Alembic migration** — `python3 scripts/dev/new_migration.py
   <slug>`, never `alembic revision`. It names the revision `YYMMDD_<slug>`,
   sets `down_revision` to every head of your tree and creates the empty marker
   file `migrations/shipped/<revision_id>` — the append-only directory of every
   id that ever shipped (issue #2086, see "A database stranded by a renumbered
   revision" below). Write the operations in it and verify `downgrade()` is the
   true inverse of `upgrade()`; `test_no_model_migration_drift` names what is
   still missing. Nothing lands in `src/db.py` — `SCHEMA_VERSION` does not move.
   See "Two pull requests that add a migration" above.
   `tests/test_alembic_revision_ratchet.py` fails until the marker is there. One
   marker file per id, never a shared list: two PRs adding different markers
   never conflict. A marker is never deleted or renamed
   (`scripts/verify_syncmap.py` rejects it).
3. **Run round-trip + drift + pairwise tests**:
   ```bash
   pytest tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py
   ```
4. **Build ONLY the PG repository**, `src/repositories/<name>_pg.py`. There
   is no DuckDB sibling to mirror.
5. **Register it PG-only** in `src/repositories/__init__.py` `_REGISTRY`:
   ```python
   "<name>": {PG: ("src.repositories.<name>_pg", "<Name>PgRepository")},
   ```
   No `DUCKDB` key. `tests/test_repository_registry.py::test_registry_backends_are_symmetric`
   accepts this shape; `tests/test_repository_registry_pg_first_ratchet.py`
   and `tests/db_pg/test_repo_module_pg_first_ratchet.py` are the ratchets
   that keep a *new* DuckDB-backed entry or module from sneaking in
   elsewhere.
6. **A route that can reach this repo on a DuckDB-backed instance must fail
   clean, not crash.** Resolving the repo there raises
   `src.repositories.RequiresPostgresBackend` automatically (the factory's
   `_build()` does this for any PG-only entry) — the app-wide handler in
   `app/main.py` turns it into a `501` naming the feature. You do not need a
   bespoke try/except in the handler; just let the exception propagate.
7. **If the route is swept by `tests/db_pg/test_get_status_parity_sweep.py`
   / `test_mutation_status_parity_sweep.py`**, add its `"METHOD path"` key
   (with a one-line reason as the value — `_PG_ONLY_ROUTE_EXEMPTIONS` is a
   `dict[str, str]`) to that file's `_PG_ONLY_ROUTE_EXEMPTIONS` — the sweep's
   `assert_pg_only_exemptions_fail_clean` still requires the DuckDB side to
   answer a TYPED `501` (`body["error"] == "requires_postgres_backend"`),
   not merely some 4xx, so a genuine crash — or an unrelated 403/404 that
   fires before the repo is even reached — is still caught.
8. **Write PG-side tests** under `tests/db_pg/test_<cluster>_pg.py` and a
   PG-only-shaped test in the style of `tests/db_pg/test_mcp_sources_contract.py`
   (there is no DuckDB half to parametrize against — just exercise the PG
   repo directly).

Skip the `scripts/migrate_duckdb_to_pg/__init__.py:TASKS` step entirely — a
brand-new table has no DuckDB-side data to carry over. One registration in
that file still applies: if the table's primary key is anything other than a
plain `id` column, add it to `_PK_COLUMNS` — the PG→PG copy/validate paths
(cloud↔side-car DR) iterate `Base.metadata` and default to `SELECT id`, so
an unregistered non-`id` PK fails them
(`tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map`
names the miss).

## Extending an EXISTING (frozen pre-A3) pair — no schema change

A new **method** on a repository that already has a DuckDB↔PG pair — a new
query or write path over columns that already exist — is not a schema
change and is unaffected by the freeze:

1. Add the method to the PG repo (`src/repositories/<name>_pg.py`) **and**
   its DuckDB sibling (`src/repositories/<name>.py`) in the same PR — this
   pair is frozen at "maintained", not "abandoned". Mirror signatures
   (`tests/db_pg/test_repo_method_parity.py` checks this statically).
2. Extend `tests/db_pg/test_<cluster>_contract.py` with the new behavior,
   parametrized over both backends.

**A genuine schema change on an existing pair's table (new column, new
index, new constraint) follows "Adding a PG-only feature" above, not this
section** — the DuckDB ladder is frozen regardless of whether the table
itself predates the ratchet. The new column lands in Postgres only; the
DuckDB side of that repo simply does not gain the capability that depends on
it. (`src/db_pg.py` `Base.metadata` still needs the model change either way.)

## Adding an index on a table that may already be huge in production

A migration runs at process start, inside the startup revision repair's own
transaction — `CREATE INDEX CONCURRENTLY` cannot run there (it needs
Alembic's `autocommit_block()` to commit that transaction first; see
`migrations/versions/0098_corpus_chunks_file_id_index.py`'s docstring). A
plain `CREATE INDEX` is fine for a cheap B-tree (that migration does exactly
that, unconditionally) but holds a SHARE lock for as long as the build takes
— seconds for a small/medium table, several MINUTES for a GIN or other
expensive index over a table already at production scale (tens of millions
of rows), stalling every writer for the duration.

The pattern (`migrations/versions/0101_corpus_chunks_fts_index.py`): count
the target table's rows first (`op.get_bind().execute(sa.text("SELECT
COUNT(*) FROM …")).scalar()`), build in place under a threshold comfortably
above what a fresh/lightly-loaded instance has and comfortably below the
scale that made the migration necessary in the first place, and above it
SKIP the build with a `logger.warning(...)` naming the EXACT `CREATE INDEX
CONCURRENTLY IF NOT EXISTS …` statement an operator must run out-of-band,
once, off-peak. Put the skip rule in a module-level `deferred_indexes(bind)`
that `upgrade()` calls, so a renumbered-revision repair that replays the revision
records the skipped index as deferred (see `0642_inbox_push.py`). Whatever the index
accelerates must still WORK without it —
just slower (a sequential scan) — so a deployment that hits the skip branch
degrades, it does not break. Unit-test both branches by faking `alembic.op`
(`op.get_bind()` returning a stub whose `.scalar()` reports a controlled row
count) rather than actually seeding millions of rows — see
`tests/db_pg/test_corpus_chunks_fts_index_migration.py`.

## Adding a column that needs a backfill on an already-huge table

Sibling of the index pattern above. A nullable column with no default is a
metadata-only `ALTER TABLE` — instant, no rewrite, safe at any size — so the
column itself always lands. A `GENERATED … STORED` column is NOT: adding one
rewrites the whole table and every index on it under an `ACCESS EXCLUSIVE`
lock, with no `CONCURRENTLY` form, so reach for a plain column the repository
writes on insert instead. What is expensive is populating the rows that
already exist, and that follows the index pattern: count first, backfill in
place under a threshold, above it skip and log the operator follow-up.

`migrations/versions/0114_corpus_chunks_tsv.py` (`corpus_chunks.tsv`, the
stored tokenized body the retrieval ranking reads instead of re-tokenizing
`text` per matched row) is the worked example. Three things make it safe:

1. **New rows are covered from the moment the migration lands** —
   `CorpusChunksPgRepository.add_many` writes the column on every insert.
2. **Every reader falls back per row** — `COALESCE(tsv, to_tsvector('simple',
   text))` in `search_candidates`, so a row the backfill has not reached
   ranks exactly as it did before the column existed (slower, never wrong),
   and a partially backfilled table is a normal state, not a broken one.
   The `WHERE` clause and the `0101` GIN index stay on the *expression* for
   the same reason — an index on the new column would not see NULL rows.
3. **The backfill is batched, keyset-paginated by primary key, one short
   transaction per batch, idempotent** (`scripts/backfill_corpus_chunks_tsv.py`,
   run from inside the app container) — never a long lock, never a long
   transaction pinning vacuum, safe to interrupt and re-run. Its in-place
   threshold sits well under the index pattern's 1,000,000 because an
   `UPDATE` that rewrites every row is heavier than an index build over
   them: each row gets a new heap version and, being non-HOT, a new entry
   in every index on the table.

## Adding a new table that needs a data backfill on an already-huge sibling

Sibling problem to the index one above: a NEW table can be created cheaply
(`CREATE TABLE` is instant, no lock contention), but if it needs to be
POPULATED from an existing, already-huge table, that backfill itself is the
expensive part — and the same "don't run it inside the migration's own
boot-time transaction" reasoning applies.

`migrations/versions/0105_fact_collection_stats.py` (TCRD-296 synthesis
E.21) is the worked example: `fact_collection_stats`/`fact_collection_
membership`/`edge_collection_membership` are a maintained summary over
`claims` (already at 2M+ rows on a live instance), and the migration
creates the tables ONLY — no backfill. Two things make that safe:

1. **New writes are covered from the moment the migration lands** — every
   `INSERT INTO claims` from that point on maintains the summary
   incrementally in the SAME transaction (`FactsPgRepository.add_claim` ->
   `_bump_collection_stats_on_new_claim`), so the table is never MORE than
   one deploy behind reality for anything written after the upgrade.
2. **Every reader of the summary has a built-in fallback** to the original
   full-scan query, embedded in the SQL itself (an uncorrelated `NOT EXISTS
   (SELECT 1 FROM fact_collection_stats)` branch inside the same `UNION`,
   not a Python-side round trip) — so a database that hasn't been backfilled
   yet simply serves the pre-migration behavior, slower but correct, never
   a wrong answer.

The backfill itself is a REPOSITORY method (`rebuild_collection_stats`,
bounded per collection — never one giant transaction over the whole
table) an operator runs once, out of band, after the upgrade:
`agnes admin facts stats rebuild` / `POST /api/admin/facts/stats/rebuild`.
This is the "operator runs the CLI once after upgrade" escape hatch this
doc's own "Adding an index…" section above mentions — pick it whenever the
backfill's cost is unpredictable (scales with existing data, not with the
migration's own DDL) rather than a fixed, small `UPDATE`.

## The four load-bearing tests

These run on every PR and protect against the most dangerous mistakes:

  - `test_baseline_upgrade_creates_only_alembic_version` — baseline must
    never grow user tables.
  - `test_full_chain_roundtrip` — `upgrade heads → downgrade base → upgrade heads`
    preserves the schema bit-for-bit. Catches a missing or broken
    `downgrade()` body.
  - `test_pairwise_roundtrip` — for every (N, N+1) pair, `upgrade N →
    upgrade N+1 → downgrade N` restores the schema. Catches single-step
    botches that the full-chain test might mask.
  - `test_no_model_migration_drift` — `Base.metadata` matches `head`
    schema, no extras on either side. Catches forgotten migrations and
    model/SQL drift.

## The People and Directory downgrade stash

Rolling back to `0586_session_analysis_snapshots`, or to any revision between it and
`0614_agent_responsibilities`, keeps what people and admins wrote. Each of these
downgrades copies every row and value it drops or rewrites into the table
`directory_downgrade_stash (field, key, value jsonb)`, and the matching upgrade
restores them with the same ids:

- `0587`–`0593`: job descriptions, help records, directory corrections,
  Capabilities and their evidence and asks, agent units, agent placement
  (`unit_path`, `parent_agent_id`), the contact flags and the correction field
  `name`;
- `0606`: the per-source rows, the admin edits, the stable person ids and the
  source settings;
- `0607`: the import history;
- `0608`: linked unmatched records and the aliases an admin added;
- `0609`: HR and SCIM sources with their headers, their source rows, unmatched
  records, SCIM resources, webhook events, vendor identities and the people only
  those sources held;
- `0613`: the managers' confirmations of corrections (`confirmed_by`,
  `confirmed_at`);
- `0614`: the agents' approved Responsibilities, with who proposed and who
  approved each line.

References such as `directory_admin_edits.report_id` and
`help_records.capability_id` come back with them. A row whose user, agent or
holder was deleted while the database was rolled back is skipped. A downgrade
with nothing to keep leaves no stash table behind, and each upgrade drops it once
it is empty. Main's code at `0586` runs on a rolled-back database that still
holds the stash table.

A rollback below `0608_directory_identity_sync` keeps the aliases an admin added
(stashed as `admin_alias`, restored by the `0608` upgrade once `0606` has rebuilt
`directory_identities`) and drops provider data that the next full read brings
back: the sync rows' `manager_external_id`, `aliases` and `account_status`, the
sync cursors and `last_sweep_at`, and the photo cache.

A rollback below `0618_directory_person_read_error` drops the last per-person
read error, which the next read records again.

`0623_artifact_previews_4x3` marks every finished artifact screenshot
`superseded`, so the preview sweep takes each one again in the 4:3 shape at the
`render.previews.backfill_per_hour` pace; cards show the page sheet until then.
Its downgrade does nothing: the screenshots taken after it stay valid.

Pattern for a new revision: a `STASH_DOWNGRADE` that runs first in
`downgrade()` and a `DROP_STASH_IF_EMPTY` at its end, a `RESTORE_FROM_STASH` and
a `DROP_STASH_IF_EMPTY` that run last in `upgrade()`, no import from `src.` or
`app.` (freeze any app logic in the migration, as `0606` does with its
re-derive), and a round-trip test on data named after what it keeps, such as
`tests/db_pg/test_alembic_people_section_downgrade_keeps_data.py`.

## DuckDB → Postgres data migration

`scripts/migrate_duckdb_to_pg/` copies app state from a DuckDB
`system.duckdb` file into Postgres. The migration is **idempotent** —
re-running is safe via `INSERT ... ON CONFLICT (pk) DO NOTHING`.

```bash
# Dry-run first against a snapshot copy
python -m scripts.migrate_duckdb_to_pg \
  --duckdb-path /var/agnes-snapshot/system.duckdb \
  --dry-run --verbose

# Live migration
DATABASE_URL="postgresql+psycopg://..." \
  python -m scripts.migrate_duckdb_to_pg \
  --duckdb-path /var/agnes-snapshot/system.duckdb

# Single-table verification
python -m scripts.migrate_duckdb_to_pg --only users --verbose
```

The CLI returns exit code 1 if any post-copy validation fails (row count
mismatch or PK-set checksum diverged), and exit code 2 when the source
DuckDB file does not exist — a missing source during an operator-driven
cutover means a mis-mounted volume, not a fresh install. The
docker-compose `data-migrate` one-shot passes `--missing-source-ok`,
which turns the missing-source case into a logged no-op (exit 0) so a
brand-new data volume (fresh Postgres-backend deployment, no prior
DuckDB) can boot compose from scratch. The flag cannot be combined with
`--reset-target` (a one-time cutover requires an existing source).

## Backend choice for tests

### Local testing

The PG test suite (`tests/db_pg/`) runs against `pgserver` by default — that
ships a Postgres 16 binary inside its wheel, so no Docker or system PG is
required. To run against a real container instead:

```bash
AGNES_TEST_PG_BACKEND=container .venv/bin/pytest tests/db_pg/  # needs Docker
AGNES_TEST_PG_BACKEND=embedded  .venv/bin/pytest tests/db_pg/  # needs system postgres
```

CI matrices that want higher fidelity should set `container` explicitly.

| `AGNES_TEST_PG_BACKEND=` | Where it gets PG | When to use |
|---|---|---|
| _(unset)_ / `pgserver` | userland-bundled Postgres 16 from the `pgserver` PyPI package | default — works on any dev box, no install needed |
| `container` | testcontainers boots `postgres:16-alpine` via Docker | CI or local fidelity runs with Docker |
| `embedded` | pytest-postgresql + system `postgres` binary | dev laptop with Postgres installed |

The `pgserver` cluster is disposable, so `tests/db_pg/conftest.py` turns its
durability off (`fsync`, `synchronous_commit` and `full_page_writes` are
`off`) and sizes `max_connections` to 32 per xdist worker, never below the
Postgres default of 100. At 32 workers the default 100 produced about 2,300
`too many clients` errors in one full run. Only the shared run server
loses durability: a server from `_start_dedicated_pgserver` keeps the Postgres
defaults, so a test that needs crash-safe writes starts one of those.

`AGNES_TEST_PGDATA_ROOT=/dev/shm` is a test-harness setting, read by the pytest
fixtures like `AGNES_TEST_PG_BACKEND` and never by the application. It puts only the Postgres data directory on a
RAM disk (Linux). Pytest's own temp directory stays on disk because some tests
refuse `/dev/shm` paths. The session-start reaper sweeps orphaned data dirs
from this root as well as from the temp dir. On macOS leave it unset or point
it at any writable directory.

Every test that takes `pg_engine`, `pg_engine_at_head` or the `pg` leg of
`state_backend` gets a database of its own. Each xdist worker builds
`<worker db>_tmpl` at alembic head with the baseline seeds once, and each test
gets `CREATE DATABASE … TEMPLATE …` of it (or of `template1` when the test asked
for an empty `public`), with `STRATEGY FILE_COPY` on Postgres 15 and later,
dropped `WITH (FORCE)` at teardown
(`tests/db_pg/_clone_db.py`). Commits, locks, isolation levels and separate
connections stay real. `pg_engine_with_schema` and fixtures that take
`_pg_url` or `_pg_engine_session` directly still share the worker database.
`build_seeded_client` reuses one app per worker; a test that changes the app's
routes, middleware or anything `create_app()` reads passes `fresh_app=True`.

## Future improvements

Cheap upgrades that the project research validated but hasn't yet landed:

- **`atlas migrate lint` CI step** — Atlas reads the Alembic-generated
  SQL and surfaces lock risks, missing indexes on FK columns, and unsafe
  column drops *before* a migration ships. Pure linter; doesn't replace
  Alembic. 30-min wire-up.
- **Expand/contract branch discipline (OpenStack pattern)** — Alembic
  supports named branches; the dual-write window during repository
  cutover maps directly. See
  https://docs.openstack.org/neutron/latest/contributor/alembic_migrations.html
  No new tooling required.
- **pgroll** for *post-migration* zero-downtime schema evolution. Defer
  until pgroll hits v1.0 and a Python SDK lands; for the one-time DuckDB
  cutover, the Alembic + OpenStack pattern is sufficient.
