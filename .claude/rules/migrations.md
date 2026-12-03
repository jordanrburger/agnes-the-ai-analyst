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
- The date in an id is only a name. Order comes from `down_revision` alone, so
  a revision dated earlier than one already applied still runs on a database
  that has the later one.
- Never use `depends_on` and never list a parent that another listed parent
  already descends from: either can make `upgrade heads` crash.
- Never rename or renumber a revision.
- `tests/db_pg/test_alembic_head_order.py` upgrades the heads in every order
  and fails when one order breaks or gives another schema. It fails after you
  merge `main` when your revision and a sibling now on `main` touch the same
  object: point your revision's `down_revision` at that sibling, replacing the
  old parent it descends from, or adding to it when it does not. Only a revision
  that is not on `main` may be edited this way, and a dev database that already
  applied it must be reset, because it would skip the sibling.
- Merging `main` into your branch never conflicts in `migrations/`. If two
  revisions share one id, stop and ask: a database may already carry it.
- Legacy ids `NNNN_name` and `migrations/renumbered/*.json` stay for the
  databases that carry them; no new repair file is written.

Full rules: [`docs/migrations.md`](../../docs/migrations.md) → "Two pull
requests that add a migration".
