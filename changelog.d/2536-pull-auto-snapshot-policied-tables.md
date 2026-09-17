### Added
- **`agnes pull` no longer silently skips an access-policied table.** Follow-up
  to #1979: the first time an analyst has no local copy of a `server_only`
  table carrying a table access policy, `agnes pull` now auto-fetches their
  own filtered slice via the same `POST /api/v2/scan` mechanism `agnes
  snapshot create` uses, claiming the table's own bare name so `agnes query
  "SELECT * FROM <table>"` (scope local) just works afterward. Refresh is
  manual only — an existing auto-snapshot is left alone on later pulls, still
  subject to the existing policy/group-membership staleness check. Gated by a
  new cost cap, `access_policies.max_bytes_per_auto_snapshot` (default 10
  GiB, matching `data_source.bigquery.max_bytes_per_materialize`'s own
  default; `0` disables auto-snapshot entirely). Exceeding the cap, or the
  table's engine being unable to price the scan, is never a silent skip —
  `agnes pull` names the table and points at `agnes snapshot create <table>
  --select ... --where ...` for a narrower fetch. See
  [`docs/table-access-policies.md`](../docs/table-access-policies.md) →
  *`agnes pull` auto-snapshot*.
