# Catalog and query

A user lists the tables they may reach and runs SQL against them; with no
local copy the query runs server-side and says so.

## Sub-features

- `catalog-list` lists reachable tables with their query mode.
- `query-server-fallback` runs a query server-side when nothing is synced
  locally, with a `[scope]` note.
- `query-truncation` names the limit that cut a server answer and its value.
- `catalog-page` the catalog in the web app (`/catalog`).

## How to get to it (user POV)

- `agnes catalog`, `agnes schema <table>`, `agnes query "<sql>"` in a terminal.
- `/catalog` in the browser, which redirects to `/library?scope=available`.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. No data source is needed: a Postgres instance always serves
  its own telemetry tables (`agnes_llm_calls`, `agnes_audit`,
  `agnes_sessions`, `agnes_turns`, `agnes_telemetry`, `agnes_issues`, ...)
  with `query_mode` `internal`.

- **List.** `cli catalog --json`. Exit `0`; `tables[].id` includes
  `agnes_audit` and `agnes_llm_calls`.
- **Query.** `cli query "SELECT count(*) AS n FROM agnes_llm_calls"`. Exit
  `0`; stderr `[scope] no local data yet — running server-side`; a one-row
  table with `n`.
- **Query truncation.** Run `cli query "SELECT * FROM range(10)" --limit 3`
  and check stderr for the request limit of 3 rows. Save `query.max_rows: 2`
  in Server config and repeat against the same running server. Check stderr
  for the server row ceiling of 2 rows. Save `query.max_result_bytes: 100`
  and run `cli query "SELECT repeat('x', 200)"` and check stderr for the
  100-byte size cap and stdout for an empty result.
- **A query that sees your own action.** Do something audited first (the
  `agent-profiles` feature's create), then `cli query "SELECT DISTINCT action
  FROM agnes_audit WHERE action LIKE 'agent%'"`; `agent.create` is listed.
- **Schema.** `cli schema agnes_audit` lists `timestamp`, `user_id`,
  `action`, `resource`, `params`, `result`.
- **Browser.** Navigate to `http://127.0.0.1:9100/catalog`; it lands on
  `/library?scope=available`.

## Gotchas

- `agnes query --local` fails on these tables: nothing is pulled. That is the
  expected refusal, not a bug.
- Real connector data (Keboola, BigQuery, ...) needs credentials this launch
  does not have. Verify connector changes against a deployed instance or the
  connector's own fixtures, and say which.
