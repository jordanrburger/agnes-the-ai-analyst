### Internal
- Migrations order themselves through `down_revision` alone: `depends_on` and a parent that another parent already includes are rejected, because either could make `alembic upgrade heads` crash. A hand-numbered new revision is rejected too, and two leftover instructions now point at `scripts/dev/new_migration.py`.
