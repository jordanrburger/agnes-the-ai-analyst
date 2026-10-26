### Internal
- `scripts/dev/pr_next_step.py` recognises a pull request whose Alembic revision lost its parent to another merged migration (`migration-parent-taken`) and prints the exact `renumber_migration.py` recipe instead of a generic "merge main and resolve".
- `scripts/dev/renumber_migration.py` checks the single head by reading the revision files instead of importing them through Alembic, so it never executes migration code.
