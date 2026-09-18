# `agnes pull`: auto-snapshot for RLS-policied tables instead of a hard skip

Tracking issue: [#2536](https://github.com/keboola/agnes-the-ai-analyst/issues/2536)
Follows on from: [#1979](https://github.com/keboola/agnes-the-ai-analyst/issues/1979) (Table Access Policies)

## Problem

A table with an access policy attached can never be `agnes pull`-distributed —
`cli/lib/pull.py:1087` skips it outright (`if info.get("server_only"): continue`),
and a later `agnes query --scope local` on it fails with "table does not exist".
That interlock is correct and stays: a raw parquet pull is one shared file with
no caller identity in the loop, so it structurally cannot be filtered.

The only way today to get *any* local copy of a policied table's data is to
know about, and explicitly run, `agnes snapshot create <table> --select ...
--where ...`. An ordinary analyst who just runs `agnes pull` gets nothing for
that table and no hint that a filtered copy is even possible.

## Goal

When `agnes pull` encounters a table with `access_policy=true` in the manifest,
instead of skipping it, transparently fetch the caller's own filtered slice
via the exact mechanism `agnes snapshot create` already uses, and store it
using the same `SnapshotMeta` / staleness machinery — so it behaves, from the
analyst's point of view, like an ordinary pulled table that happens to be
smaller.

## Design decisions (confirmed)

1. **Cost guard: reuse the materialize guardrail.** Auto-fetch is gated by the
   same style of cap as `data_source.bigquery.max_bytes_per_materialize`
   (single source of truth: `app.api.v2_scan._bq_dry_run_bytes`, per
   `docs/architecture.md`). A new config key,
   `access_policies.max_bytes_per_auto_snapshot` (default matches the existing
   10 GiB materialize default; `0` disables auto-snapshot entirely, falling
   back to today's skip behavior), caps the *estimated* scan. If the estimate
   exceeds the cap (or estimation isn't available for the table's engine),
   `pull` does **not** silently skip — it reports the table by name and tells
   the analyst to run `agnes snapshot create <table> --select ... --where ...`
   themselves with a narrower shape. No silent large/slow pulls.
2. **Refresh cadence: manual only.** `pull` auto-fetches a policied table's
   slice **once**, the first time it has no local copy. On every subsequent
   `pull`, an existing auto-snapshot is left alone — no implicit re-scan, no
   added latency to the steady-state pull path. The existing staleness check
   (`_stale_policy_snapshot_names`, `cli/lib/pull.py:2005`) still applies: if
   the policy or the caller's own group membership changed, the stale copy is
   blocked (view removed) exactly like today, and the analyst re-fetches it
   explicitly with `agnes snapshot refresh <name>` (or a future `agnes pull
   --refresh-policied`, out of scope for v1). This mirrors `agnes snapshot
   create`'s own model: you decide when to pay for a fresh read.

## Why this is mostly wiring, not new machinery

Per the research behind this doc:

- The manifest (`app/api/sync.py::_table_manifest_entry`, line ~1971) already
  carries `access_policy` (bool) and a live, per-caller
  `access_policy_fingerprint` on every fetch — no manifest schema change.
- `SnapshotMeta` (`cli/snapshot_meta.py`), `_stale_policy_snapshot_names`, and
  `snapshot_views_blocked` are fully built and reusable as-is.
- The server-side distribution interlock (`app/api/admin.py:8108-8131`,
  `PoliciedRowDistributionError`) guarantees a policied row is never plain
  distributable — `pull` never needs to re-derive "is this safe to
  auto-snapshot," `access_policy=true` in the manifest is sufficient.

## What changes

1. **`cli/lib/pull.py:1087`** — the `if info.get("server_only"): continue`
   branch splits: unpolicied `server_only` tables (e.g. an available-but-not-
   subscribed data package) keep skipping exactly as today; a table with
   `access_policy=true` AND no existing local auto-snapshot instead calls a
   new internal helper, `_auto_snapshot_policied_table(table_id, manifest_entry)`,
   modeled directly on `cli/commands/snapshot.py::_create_snapshot`'s
   scan-and-materialize path (default shape: `SELECT *` from the table, no
   `--where` — the whole point is "give me what I'm allowed to see," the
   policy itself is the filter).
2. **Cost check before the scan** — call the same estimate path
   `agnes snapshot create --estimate` uses; skip-with-message (not silent
   skip) when it exceeds `access_policies.max_bytes_per_auto_snapshot`.
3. **`SnapshotMeta` stamped exactly like a manual snapshot** — same
   `policy_fingerprint` / `policy_table_id` fields, so the existing staleness
   sweep on the *next* `pull` treats it identically to a hand-created one.
4. **Naming**: the auto-snapshot claims the table's own bare name (not a
   synthetic `<table>_auto` name) — this is the mirror image of
   `_blocked_snapshot_names` freeing a bare id once a table stops resolving;
   here we proactively reclaim that name so `agnes query "SELECT * FROM
   <table>"` just works, matching how an unpolicied pulled table works today.
5. **Disclosure**: unchanged — the existing `[scope]` / `row_scope` note on
   the resulting local table still applies whenever it's queried.
6. **New config key** `access_policies.max_bytes_per_auto_snapshot` in
   `config/instance.yaml.example`, documented in `docs/table-access-policies.md`
   and `docs/DATA_SOURCES.md` alongside the existing materialize guardrail.

## Explicitly out of scope (unchanged from #1979's own call)

- Pre-materialized per-group static parquet files ("Outlook v2" in #1979).
  This feature is on-demand, per-caller, computed at pull time — never a
  static file shared across a group.
- Automatic re-fetch/refresh on every `pull` (see cadence decision above).
- Extending this to a `materialized`-query_mode row backed by a SQL join
  across two policied tables (the `X-Agnes-Policy-Fingerprint` header is only
  set when exactly one policied table is touched per scan,
  `app/api/v2_scan.py:1148`) — v1 is single-table only.

## Test plan (TDD-first per repo convention)

- Unit: `cli/lib/pull.py`'s new branch — policied+no-local-copy triggers
  auto-snapshot call; policied+existing-local-copy does not re-fetch;
  unpolicied `server_only` still skips exactly as before.
- Unit: cost-guard skip path — estimate over cap produces the "run snapshot
  create yourself" message, not a silent skip, and does not attempt the scan.
- E2E: extend `tests/test_rls_pilot_e2e.py` (the #1979 pilot fixture) — alice
  runs plain `agnes pull` on the two-group pilot table with no prior snapshot,
  gets her own filtered slice locally, `agnes query "SELECT * FROM orders"`
  (scope local) now succeeds instead of failing, and returns only her rows.
  A second `agnes pull` with no policy/group change does not re-scan (assert
  on call count / no new server request). A group-membership change then a
  `pull` marks the old auto-snapshot stale via the existing mechanism.
- Regression: confirm `agnes snapshot create` and manual `refresh` behavior is
  completely unchanged — this feature only adds a new *trigger* for the same
  existing path, changes no existing snapshot semantics.

## Open items for implementation (not blocking, but worth a second look)

- Exact wording/format of the "estimate exceeded, run snapshot create
  yourself" message — should match existing pull output conventions
  (`cli/query_hints.py` helpers) rather than a bespoke string.
- Whether `agnes pull --dry-run`/verbose output should list auto-snapshot
  candidates before actually running them, mirroring `--estimate`'s spirit
  without adding a second flag vocabulary (repo convention: no new boolean
  scope flags).
