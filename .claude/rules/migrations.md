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
  that is not yet on the target branch may be edited this way, and a dev
  database that already applied it must be reset, because it would skip the
  sibling.
- A revision on a branch that instances deploy from (`main` or a long-lived
  side branch) keeps its id and `down_revision`: a new parent is skipped
  without an error on every database that ran it.
- Cherry-pick a revision byte for byte, with its parents. When a parent must
  not come, write a new idempotent revision instead.
- One change under two ids: the one on `main` creates with `IF NOT EXISTS`, the
  other gets empty `upgrade()`/`downgrade()` in the merge commit that brings
  them together.
- Merging between branches never needs a renumber; delete a conflicting
  `migrations/HEAD`. If two revisions share one id, stop and ask: a database
  may already carry it.
- Legacy ids `NNNN_name` and `migrations/renumbered/*.json` stay for the
  databases that carry them; no new repair file is written.

Full rules, with a table of what a red check or a refused boot means:
[`docs/migrations.md`](../../docs/migrations.md) → "Two pull requests that add a
migration" and "A revision on more than one branch".
