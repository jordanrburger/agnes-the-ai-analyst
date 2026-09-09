/**
 * Thin client for the Agnes REST API, in the shape of the upstream
 * `kbcQuery.ts` helper KAI's baked scaffold ships: reads AGNES_URL/AGNES_TOKEN
 * from the environment (injected by the Agnes control plane as an
 * owner-scoped service token, rotated on every deploy — see
 * docs/superpowers/specs/2026-07-21-data-apps-design.md §8) and calls the
 * normal Agnes REST endpoints. No SDK, no special sandbox wiring — this is
 * literally the same API the `agnes` CLI and MCP tools call.
 */

const AGNES_URL = process.env.AGNES_URL ?? "http://app:8000";
const AGNES_TOKEN = process.env.AGNES_TOKEN ?? "";
// Injected by the Agnes control plane at deploy time — the app's own slug,
// read once into a constant (never re-read `process.env` per call, and never
// put it — or AGNES_TOKEN — into a response the app sends back to a browser).
const AGNES_APP_SLUG = process.env.AGNES_APP_SLUG ?? "";

/**
 * `owner` (default): every call runs as the app owner's `AGNES_TOKEN` —
 * today's behaviour. `viewer`: the app was switched to
 * `data_identity=viewer` (`PATCH /api/data-apps/{slug}`), so a request
 * carrying the proxy's `X-Agnes-Viewer-Token` should authenticate as the
 * viewer instead — see `agnesViewer.ts` `viewerTokenFrom`.
 */
export const DATA_IDENTITY = process.env.AGNES_DATA_IDENTITY ?? "owner";

/**
 * In `viewer` mode a request that forgot to pass the viewer token must NOT
 * quietly fall back to the owner's token — that would show every viewer the
 * owner's data under a "viewer" label, the one bug this mode exists to
 * prevent. Pass `asOwner: true` for a deliberate owner-scoped call (a cache
 * warm-up, a background job) that has no viewer to act for.
 */
function authHeaders(viewerToken?: string, asOwner = false): Record<string, string> {
  if (DATA_IDENTITY === "viewer" && !viewerToken && !asOwner) {
    throw new Error(
      "AGNES_DATA_IDENTITY=viewer: this call needs the viewer token from the request " +
        "(agnesViewer.ts viewerTokenFrom) — refusing to fall back to the owner token",
    );
  }
  return {
    "Content-Type": "application/json",
    Authorization: `Bearer ${viewerToken ?? AGNES_TOKEN}`,
  };
}

async function agnesFetch(
  path: string,
  init: RequestInit = {},
  viewerToken?: string,
  asOwner = false,
): Promise<Response> {
  const res = await fetch(`${AGNES_URL}${path}`, {
    ...init,
    headers: { ...authHeaders(viewerToken, asOwner), ...(init.headers ?? {}) },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`Agnes API ${path} -> ${res.status}: ${body}`);
  }
  return res;
}

export interface QueryResult {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
}

/**
 * Run a read-only SQL query against Agnes — exactly `POST /api/query` (the
 * same endpoint the CLI/MCP use). RBAC-scoped to the app owner's grants by
 * default; pass `viewerToken` (from `agnesViewer.ts` `viewerTokenFrom`,
 * only present when `DATA_IDENTITY === "viewer"`) to instead run the query
 * as **owner ∩ viewer** — Agnes evaluates both sides live, never just one.
 */
export async function runQuery(
  sql: string,
  {
    limit = 1000,
    viewerToken,
    asOwner = false,
  }: { limit?: number; viewerToken?: string; asOwner?: boolean } = {},
): Promise<QueryResult> {
  const res = await agnesFetch(
    "/api/query",
    {
      method: "POST",
      body: JSON.stringify({ sql, limit }),
    },
    viewerToken,
    asOwner,
  );
  return (await res.json()) as QueryResult;
}

export interface CatalogTable {
  id: string;
  name: string;
  description?: string | null;
  source_type?: string | null;
  sync_strategy?: string | null;
  query_mode: string;
}

/** List the tables this app's owner can see — `GET /api/catalog/tables`. */
export async function listTables(viewerToken?: string): Promise<CatalogTable[]> {
  const res = await agnesFetch("/api/catalog/tables", {}, viewerToken, viewerToken === undefined);
  const body = (await res.json()) as { tables: CatalogTable[]; count: number };
  return body.tables;
}

/** Look up a single table's profile (row counts, column stats) by name. */
export async function getTableProfile(tableName: string, viewerToken?: string): Promise<Record<string, unknown>> {
  const res = await agnesFetch(`/api/catalog/profile/${encodeURIComponent(tableName)}`, {}, viewerToken, viewerToken === undefined);
  return (await res.json()) as Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// App-owned tables (write-back path) — the ONLY sanctioned way this app
// writes data back into Agnes. See `.claude/skills/agnes-data-apps-extras/
// references/app-tables.md` for the full contract (limits, error codes,
// reading current state). `agnesFetch` already surfaces a non-2xx response
// as `Agnes API <path> -> <status>: <body>`, where `<body>` is the upstream
// JSON (its `detail`/`error` code included) — never a request header, and
// never re-thrown with anything added that could leak one.
// ---------------------------------------------------------------------------

export interface DeclareTableColumn {
  name: string;
  type: string;
}

export interface DeclareTableOptions {
  primaryKey?: string[];
  description?: string;
}

export interface DeclareTableResult {
  created: boolean;
  columns_added: string[];
  view: string;
  table_registry_id: string;
}

/**
 * Declare a new app-owned table, or additively evolve an existing one —
 * `PUT /api/data-apps/{slug}/tables/{table}`. Call this once at startup (or
 * ship `agnes-config/tables.json` in the repo instead — either is fine, but
 * a table must be declared before `appendRows` can write to it).
 *
 * Evolution is additive-only: a type change or column removal on an already
 * declared table fails (`schema_incompatible`) rather than being applied.
 */
export async function declareTable(
  table: string,
  columns: DeclareTableColumn[],
  opts: DeclareTableOptions = {},
): Promise<DeclareTableResult> {
  const body: Record<string, unknown> = { columns };
  if (opts.primaryKey !== undefined) body.primary_key = opts.primaryKey;
  if (opts.description !== undefined) body.description = opts.description;
  const res = await agnesFetch(`/api/data-apps/${AGNES_APP_SLUG}/tables/${encodeURIComponent(table)}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
  return (await res.json()) as DeclareTableResult;
}

export interface AppendRowsResult {
  table: string;
  rows_written: number;
  part: string;
}

/**
 * Append a batch of rows to a declared app-owned table —
 * `POST /api/data-apps/{slug}/tables/{table}/rows`. Rows are append-only;
 * Agnes stamps `_submission_id`, `_submitted_at`, and (when identity is
 * available) `_submitted_by` on every row — never send those columns
 * yourself.
 *
 * `viewerAssertion` is the raw `X-Agnes-Viewer` header value this app
 * receives on the inbound request (see `getViewer()` in `agnesViewer.ts`) —
 * pass it through unchanged to attribute the row to that viewer. It is
 * ATTRIBUTION the app owner could forge for their own app, not
 * authorization; omit it and `_submitted_by` is left NULL.
 */
export async function appendRows(
  table: string,
  rows: Record<string, unknown>[],
  viewerAssertion?: string,
): Promise<AppendRowsResult> {
  const body: Record<string, unknown> = { rows };
  if (viewerAssertion !== undefined) body.viewer_assertion = viewerAssertion;
  const res = await agnesFetch(`/api/data-apps/${AGNES_APP_SLUG}/tables/${encodeURIComponent(table)}/rows`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  return (await res.json()) as AppendRowsResult;
}
