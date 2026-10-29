### Internal
- An open pull request whose Alembic revision lost its number to a migration
  that landed on `main` is now renumbered and pushed by the `migration-renumber`
  workflow, when the merge with `main` conflicts only in `migrations/HEAD`. It
  proves the result first (one Alembic head, the revision ratchet, an upgrade
  from an empty database and from each old id through its boot repair, on
  Postgres) and comments the old and new ids on the pull request. Forks,
  stacked pull requests, other conflicts and the `no-auto-renumber` label keep
  the comment-only notice. `renumber_migration.py --merge` does the same merge
  and renumber in one command by hand. Pushing needs the `migration-renumber`
  environment's `MIGRATION_RENUMBER_TOKEN`; without it the workflow only comments.
