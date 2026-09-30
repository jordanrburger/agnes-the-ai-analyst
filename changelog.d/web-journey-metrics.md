### Added
- **Web chat journey metrics (#2951 phase 1).** The web chat now measures
  four client-side journeys — page load, new chat, opening a past session,
  and time to first streamed token — and posts their timings (duration,
  long-task count/time, layout shift; no message content, no user id) to a
  new endpoint. Admins read the aggregated p50/p75/p95 at `GET
  /api/admin/telemetry/web-journeys` (`agnes admin telemetry web-journeys`),
  next to the other telemetry reads. Off by a kill switch
  (`features.web_journey_metrics`, on by default) and requires the Postgres
  app-state backend; a DuckDB-backed instance never sends or stores a
  sample. See `docs/observability.md` → *Web journey metrics*.
