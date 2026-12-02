---
paths: ["migrations/**", "scripts/dev/new_migration.py"]
---

# Alembic migrations

A revision id never changes and the chain may have several heads, so two PRs
that add a migration never touch the same line.

- Create a revision with `python3 scripts/dev/new_migration.py <slug>`. The id
  is `YYMMDD_<slug>` (32 characters at most), `down_revision` is every head of
  your tree, and the empty `migrations/shipped/<id>` marker is created with it.
  Do not run `alembic revision` and do not number a file by hand.
- The date in an id is only a name. Order comes from `down_revision` and
  `depends_on`, so a revision dated earlier than one already applied still
  runs on a database that has the later one.
- Never rename, renumber or re-parent a revision, yours included once pushed:
  a dev image builds on every branch push and may have applied it.
- `tests/db_pg/test_alembic_head_order.py` upgrades the heads in every order
  and fails when one order breaks or gives another schema. It fails after you
  merge `main` when your revision and a sibling now on `main` touch the same
  object: add `depends_on = "<that sibling's id>"` to your revision. You cannot
  name a revision that is not in your tree. If your revision was already pushed,
  reset any dev database that applied it: Alembic would treat the sibling as
  applied there and skip it.
- Merging `main` into your branch never conflicts in `migrations/`. If two
  revisions share one id, stop and ask: a database may already carry it.
- Legacy ids `NNNN_name` and `migrations/renumbered/*.json` stay for the
  databases that carry them; no new repair file is written.

Full rules: [`docs/migrations.md`](../../docs/migrations.md) → "Two pull
requests that add a migration".
