### Internal
- A new `migration-reparent-notice` workflow comments the exact `renumber_migration.py` plan on every open, non-draft pull request whose Alembic revision lost its parent when a migration lands on `main`, and asks for a person when a pull request reuses a revision id `main` now holds with different content. It reads revision files as data and never runs pull request code.
