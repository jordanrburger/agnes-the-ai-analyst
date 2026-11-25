# Runbook: query a production database safely

For anyone, human or agent, who runs SQL against a live instance's database
(Postgres app-state, `extract.duckdb`, any customer database). A query that
looks harmless can scan millions of rows and slow down the instance for its
users.

## Before every query

1. Open a read-only transaction and set a `statement_timeout`.
2. Run `EXPLAIN` on the query first. Do not use `EXPLAIN ANALYZE`: it runs
   the query.
3. Read the plan. Stop and rewrite the query if you see:
   - `Seq Scan` on a large table where a filter could use an index,
   - estimated rows in the millions,
   - a `Nested Loop` over large inputs, or a sort or hash of a large table.
4. Run the query only when the plan is small. Add `LIMIT` when you only
   need examples.

A generated script follows the same steps for each of its queries.

## Example (Postgres)

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
EXPLAIN SELECT count(*) FROM corpus_chunks WHERE source_id = '<id>';
-- plan uses an index, estimated rows are small -> run it:
SELECT count(*) FROM corpus_chunks WHERE source_id = '<id>';
ROLLBACK;
```

If the plan stays large, ask the instance's operator before running it,
or run it on a copy of the data.

To look at operational state (SharePoint sync, jobs, extraction runs) without
the app's own database user, use a short-lived read-only login:
[debug-database-access.md](debug-database-access.md).
