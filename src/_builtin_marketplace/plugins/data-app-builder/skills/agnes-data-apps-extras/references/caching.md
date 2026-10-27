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

function cacheKey(sql: string, viewerSub?: string): string {
  if (DATA_IDENTITY !== "viewer") return sql;
  if (!viewerSub) throw new Error("viewer data identity: cache needs the viewer's sub");
  return `${viewerSub}\u0000${sql}`;
}

export async function cachedQuery(
  sql: string,
  opts: { viewerToken?: string; viewerSub?: string; force?: boolean } = {},
): Promise<QueryResult> {
  const key = cacheKey(sql, opts.viewerSub);
  const hit = entries.get(key);
  if (hit && !opts.force && Date.now() - hit.at < TTL_MS) return hit.result;

  const pending = inflight.get(key);
  if (pending) return pending;

  const run = runQuery(sql, { viewerToken: opts.viewerToken })
    .then((result) => {
      if (entries.size >= MAX_ENTRIES) entries.delete(entries.keys().next().value as string);
      entries.set(key, { at: Date.now(), result });
      return result;
    })
    .finally(() => inflight.delete(key));
  inflight.set(key, run);
  return run;
}
```

Use `cachedQuery(sql, { viewerToken: viewerTokenFrom(req), viewerSub: getViewer(req)?.sub })`
in route handlers instead of `runQuery`.

## Rules that are specific to Agnes

- **Viewer data identity.** In `data_identity: viewer` each viewer sees a
  different slice, so a cache shared across viewers would show one person
  another's rows. The key above includes the viewer's `sub`, and a request
  with no viewer throws instead of falling back to a shared entry. If in doubt,
  do not cache in viewer mode.
- **Owner mode** shares one entry per query: every viewer sees the same
  output anyway.
- **Warm-up at boot** has no viewer: call `runQuery(sql, { asOwner: true })`,
  and only in owner mode.
- **Results are capped.** `runQuery` returns at most `limit` rows
  (`truncated` is set when more exist). Cache aggregates, not raw tables.
- **The process restarts.** A redeploy or a wake from sleep empties the cache.
  That is fine for a TTL cache; never keep anything in it that must survive.
- **Never put the cache or `process.env` in a response** (section 8 of
  `SKILL.md`). Expose freshness as `{ lastRefresh, entries }` only.

## Refresh and freshness checks

- A `POST /api/refresh` route that calls `cachedQuery(sql, { force: true })`
  lets the owner refresh on demand. Gate it with `requireViewer`.
- To refresh only when the data changed, compare a cheap probe before
  re-running the heavy query: `SELECT COUNT(*) AS n FROM <table>` on a `local`
  or `materialized` table, or the table's profile via `getTableProfile`. On a
  `remote` table a probe is itself a query; use the TTL alone.
- Show the age of the data in the UI ("updated 6 min ago") so a stale figure
  is visible.

## When the app slices the same data many ways

If one dataset feeds many filters and charts, fetch it once with
`runQuery`, then aggregate in the server in plain TypeScript. Reaching for an
in-memory DuckDB adds a native dependency to `package.json`; only do it when
the dataset is large enough that hand-written aggregation is the problem, and
check the deploy log after adding it. The Node and Python harnesses under
`dataapp-development/templates/duckdb-cache/` still show the DuckDB shape, but
replace their Snowflake pull with `runQuery` (or `asOwner` in a warm-up).
