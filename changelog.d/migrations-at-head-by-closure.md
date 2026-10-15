### Internal

- The Postgres startup revision check, the startup auto-migration and `/api/health` now decide "at head" by Alembic revision closure instead of comparing a single id, so a database stamped at several parallel heads boots and reports `ok`, while a revision the image does not contain is still refused as AHEAD or STRANDED. `/api/health` reports `current` and `expected` as sorted lists on Postgres. Behaviour on a single-head chain is unchanged.
