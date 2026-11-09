### Internal
- Alembic runs all pending revisions in one transaction again, so a failed
  upgrade leaves the database where it started and the running image keeps
  serving; the migration guide now says how a revision that changes rows of
  a table with a deferred constraint keeps a later revision's `ALTER TABLE`
  working.
