# Agnes — data access (available in every directory)

This machine has Agnes connected to the org's data platform through the
`agnes` MCP server. Its tools run outside the command sandbox, so prefer them
over shell commands. Server-side tools (catalog, schema, describe, metrics,
semantic layer, glossary, library, stack…) come from the `agnes_server` MCP
server; local-data tools (`query` with scope, snapshots, `pull`, `disk_info`)
come from `agnes`. When asked about org data, follow this protocol:

1. **Discover first** — `catalog`, then `schema` and `describe` (a few rows)
   for each table you will touch. Never `SELECT *` blindly.
2. **Check `query_mode`** per table: `local` → `query` with `scope="auto"`
   runs on the laptop; `remote` → `snapshot_create` with `estimate=true`
   first, or `query` with `scope="server"` for one-shot server-side
   execution; `server_only` → the data is not on the laptop, so `query` runs
   server-side (`scope="auto"` falls back to it, `scope="server"` asks for it
   directly). Pass `scope` on every `query` call — left out, it means
   `"server"` — and read where it ran from the result.
3. **Reuse snapshots** across questions; `snapshot_list` before fetching;
   drop with `snapshot_drop` when done.
4. **Business metrics**: look up canonical definitions first — `metrics_list`
   and `metric_get`. Never invent metric SQL.
5. **Semantic layer**, where the instance has one: read it in ONE pass —
   `get_semantic_context` — then work from what you read rather than
   re-fetching per object, and `validate_semantic_query` before running.

If the Agnes tools are not listed yet, call `server_info` and try again — the
server may still be starting. Full protocol: `skills_show` with
`agnes-data-querying`. Data freshness is maintained automatically
(SessionStart hook, once reviewed with `/hooks`); manual refresh:
`agnes update` in a terminal.
