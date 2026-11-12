---
paths: ["migrations/**", "scripts/dev/renumber_migration.py"]
---

# Alembic migrations

`migrations/HEAD` holds one line: the id of the chain's single head. Every PR
that adds a revision rewrites it to its own id, so two PRs on the same parent
conflict in git as soon as one lands, instead of failing every `test-pg` shard
in the merge queue with `Multiple head revisions are present`.

- After `alembic revision`, and after merging `main` when `migrations/HEAD`
  conflicts, run `python3 scripts/dev/renumber_migration.py`. It re-parents
  and renumbers only this branch's own revisions onto `main`'s head, moves
  their `migrations/shipped/` markers, renames the old id in files the branch
  changed, rewrites `migrations/HEAD`, and stages the result.
- An open pull request whose only conflict with `main` is `migrations/HEAD`
  is renumbered and pushed by the `migration-renumber` workflow after it
  proves the result; pull before your next push. `--merge` makes the script
  merge `main` first and refuse any other conflict.
- Never renumber a revision `main` already has: databases are stamped with it
  (issue #2086). The script refuses by construction; do not do it by hand.
- A pushed id may already be applied to that branch's dev database, so the
  script writes `migrations/renumbered/<old id>.json`, a repair the app runs at
  boot. Commit it with the renumber and never delete one.
- Resolving the conflict by keeping your own line without re-parenting leaves
  two heads; `tests/test_alembic_revision_ratchet.py` fails on it.

Full rules: [`docs/migrations.md`](../../docs/migrations.md) → "Two pull
requests on the same parent".
