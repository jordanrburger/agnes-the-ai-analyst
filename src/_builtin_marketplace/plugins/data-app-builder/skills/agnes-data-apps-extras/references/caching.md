# Caching query results in a hosted app

`dataapp-development/references/duckdb-caching.md` explains the idea (do not
re-query the warehouse on every page render) but its code calls Keboola
Snowflake workspaces. **In Agnes, use this recipe instead.** The only data
path is `runQuery` in `server/agnesQuery.ts` (`POST /api/query`), so the cache
wraps `runQuery`; there is no workspace, no `pullFromSnowflake`, no Keboola
Storage.

## When to cache

Cache when the app is read-only and the figures may be a few minutes old. Skip
it when the page must show a write the user just made (app-owned tables, see
`app-tables.md`) or needs sub-minute freshness.

Where a table is `local` or `materialized`, a query is cheap and a cache mostly
saves latency. Where it is `remote` (for example BigQuery) every query scans
data, so caching also saves cost. Check the table's `query_mode` with
`listTables()` before deciding.

## The recipe: a TTL cache around `runQuery`

Put this in the app's server code, next to `agnesQuery.ts`:

```typescript
import { runQuery, DATA_IDENTITY, type QueryResult } from "./agnesQuery.js";

type Entry = { at: number; result: QueryResult };

const TTL_MS = Number(process.env.CACHE_TTL_MS) || 15 * 60 * 1000;
const MAX_ENTRIES = 200;
const entries = new Map<string, Entry>();
const inflight = new Map<string, Promise<QueryResult>>();

export async function cachedQuery(
  sql: string,
  opts: { viewerToken?: string; force?: boolean } = {},
): Promise<QueryResult> {
  if (DATA_IDENTITY === "viewer") return runQuery(sql, { viewerToken: opts.viewerToken });

  const hit = entries.get(sql);
  if (hit && !opts.force && Date.now() - hit.at < TTL_MS) return hit.result;

  const pending = inflight.get(sql);
  if (pending) return pending;

  const run = runQuery(sql)
    .then((result) => {
      if (entries.size >= MAX_ENTRIES) entries.delete(entries.keys().next().value as string);
      entries.set(sql, { at: Date.now(), result });
      return result;
    })
    .finally(() => inflight.delete(sql));
  inflight.set(sql, run);
  return run;
}
```

Use `cachedQuery(sql, { viewerToken: viewerTokenFrom(req) })` in route handlers
instead of `runQuery`. In `data_identity: viewer` it passes straight through to
`runQuery` and caches nothing.

## Rules that are specific to Agnes

- **Cache only in owner data identity.** In `data_identity: viewer` each
  viewer sees a different slice, and Agnes checks owner ∩ viewer grants live on
  every query. A cached row would outlive a revoked grant until the TTL ends,
  and a shared entry would show one person another's rows, so the recipe does
  not cache in viewer mode at all. If viewer mode is too slow or too costly,
  fix the query (aggregate in SQL, filter earlier) or switch the app to owner
  identity only when every viewer may see the same output.
- **Owner mode** shares one entry per query: every viewer sees the same
  output anyway. A grant the owner loses still reaches the cache only through
  a fresh query, so keep the TTL short for sensitive data.
- **Warm-up at boot** has no viewer: call `runQuery(sql, { asOwner: true })`,
  and only in owner mode.
- **Results are capped.** `runQuery` returns at most `limit` rows
  (`truncated` is set when more exist). Cache aggregates, not raw tables, and
  never total or chart rows you cannot prove are complete (see below).
- **The process restarts.** A redeploy or a wake from sleep empties the cache.
  That is fine for a TTL cache; never keep anything in it that must survive.
- **Never put the cache or `process.env` in a response** (section 8 of
  `SKILL.md`). Expose freshness as `{ lastRefresh, entries }` only.

## Refresh and freshness checks

- Do not add a refresh route that every viewer can call: `requireViewer` admits
  anyone with a grant on the app, and each forced refresh is a query billed to
  the owner, on a `remote` table a scan. Let the TTL expire on its own. If an
  on-demand refresh is genuinely needed, allow it only for a verified viewer
  whose `groups` contain the group you decided may refresh, and refuse a second
  forced refresh within a minute.
- A cheap probe can skip a heavy re-run only for inserts and deletes:
  `SELECT COUNT(*) AS n FROM <table>` does not change when an existing row is
  edited, so a refresh gated on it alone serves stale figures. Keep the TTL as
  the unconditional refresh, and use a probe only on a column that moves with
  every change, such as `MAX(updated_at)`, when the table has one. On a
  `remote` table a probe is itself a query; use the TTL alone.
- Show the age of the data in the UI ("updated 6 min ago") so a stale figure
  is visible.

## When the app slices the same data many ways

If one dataset feeds many filters and charts, fetch it once with
`runQuery`, then aggregate in the server in plain TypeScript, but only when
`result.truncated` is `false`. When it is `true` the rows are a partial sample
and every total computed from them is wrong, so push the aggregation into the
SQL (`GROUP BY`) or page through the data until it is complete. Reaching for an
in-memory DuckDB adds a native dependency to `package.json`; only do it when
the dataset is large enough that hand-written aggregation is the problem, and
check the deploy log after adding it. The Node and Python harnesses under
`dataapp-development/templates/duckdb-cache/` still show the DuckDB shape, but
replace their Snowflake pull with `runQuery` (or `asOwner` in a warm-up).
