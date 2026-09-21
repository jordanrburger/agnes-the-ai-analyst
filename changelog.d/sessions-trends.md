### Added

- Analyst sessions (`/admin/sessions`) now answers **"is this getting worse?"**: the Sessions, Tool error rate and Cost tiles each carry a sparkline of the window's own trend, bucketed to fit it (hourly up to two days, daily up to four months, weekly beyond) so a 24-hour window is not one point and a year is not 365. Each point's period and value are in its hover title, and the series sums to the number above it.
- A **Session length** tile with the p50 and p95 of active time — a mean would hide the one long session worth opening behind fifty short ones. Clicking it sorts the listing by duration.
- A **Failing tools in this window** panel ranking which tools actually failed, scoped to the same filter as the table (so the panel and the rows describe the same population, not the whole window). `agnes admin sessions kpis` prints the same ranking and the percentiles.

### Internal

- Three new methods on the frozen `usage` pair, both siblings with cross-engine contract tests: `sessions_bucketed_series` (grouped by period **and** model, so each bucket's cost is priced per model rather than pooled at one rate), `sessions_duration_percentiles` (`None`, never `0`, on an empty window) and `sessions_failing_tools` (scoped to the filtered sessions via `session_file`). They ride on `GET /api/admin/sessions/kpis` rather than new endpoints, for the same reason `/api/admin/session-analysis/summary` carries its own trend: one render, one window, no second chance for the halves to disagree.
