### Added

- Coding-agent sessions received over OpenTelemetry now appear in the admin session list, KPIs, facets, transcript viewer, download and search, marked by source (web chat, uploaded, telemetry), client (Claude Code, Codex) and owner status (verified, claimed, assigned, unassigned). The `source` filter (`/api/admin/sessions/list|search|kpis`, saved views, `agnes admin sessions list|search|kpis --source`) accepts `upload` and `telemetry`. Totals of telemetry sessions include subagent model calls and show their share. An unassigned session is listed in Sessions and counted as a session there, but counts toward no user and is not in adoption statistics or the digest session count until its identity is assigned. Deleting a telemetry session through retention or account deletion removes it from the overviews together with its admin annotations. Requires the Postgres app-state backend.

### Changed

- The sessions page labels the `cli` source "All coding clients", since it now also covers Codex and telemetry sessions.

### Internal

- Usage event rows are built by one shared helper, `usage_event_rows`, with a golden snapshot pinning the rows the session file path writes.
