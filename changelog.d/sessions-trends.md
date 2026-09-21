### Added

- Analyst sessions (`/admin/sessions`) now answers **"is this getting worse?"**: the Sessions, Tool error rate and Cost tiles each carry a sparkline of the window's own trend, bucketed to fit it (hourly up to two days, daily up to four months, weekly beyond) so a 24-hour window is not one point and a year is not 365. Each point's period and value are in its hover title, and the series sums to the number above it.
- A **Session length** tile with the p50 and p95 of active time — a mean would hide the one long session worth opening behind fifty short ones. Clicking it sorts the listing by duration.
- A **Failing tools in this window** panel ranking which tools actually failed, scoped to the same filter as the table (so the panel and the rows describe the same population, not the whole window). `agnes admin sessions kpis` prints the same ranking and the percentiles.

### Fixed

- The trend now draws **every period in the window**, not only the ones with sessions. SQL returns no row for a quiet period, so the line joined non-adjacent points as if they were neighbours — a month with activity on the 1st and the 30th drew them side by side, reading as two consecutive periods of steady use — and the client kept only the last twelve returned points, silently dropping older history.
- A period whose sessions have **no token counters** no longer prices to `$0`. The headline already withholds an unmeasured window's cost; the sparkline dipped to zero instead, which is a measurement the data does not support. Those periods break the line and say "not measured" on hover, while a genuinely quiet period stays a real zero.
- Trend buckets are cut in **UTC on both backends**. `date_trunc` reads the session time zone, so a Postgres deployment outside UTC bucketed "days" from the wrong hour and disagreed with both the window boundary and the DuckDB sibling. (The two siblings need different SQL to get there: the DuckDB column is a naive `TIMESTAMP` already holding UTC, where `AT TIME ZONE 'UTC'` would convert the wrong way.)
- A failed KPI load now clears **everything that read draws** — the sparklines, the session-length percentiles and the failing-tools panel, not just the five headline numbers. They came from the same response, so leaving them beside five dashes showed the previous window's shape under the current window's label.
- The KPI response pins its window at **both ends**, so the four reads behind it (totals, series, percentiles, failing tools) describe one interval even when a session arrives mid-request.

### Internal

- Three new methods on the frozen `usage` pair, both siblings with cross-engine contract tests: `sessions_bucketed_series` (grouped by period **and** model, so each bucket's cost is priced per model rather than pooled at one rate), `sessions_duration_percentiles` (`None`, never `0`, on an empty window) and `sessions_failing_tools` (scoped to the filtered sessions via `session_file`). They ride on `GET /api/admin/sessions/kpis` rather than new endpoints, for the same reason `/api/admin/session-analysis/summary` carries its own trend: one render, one window, no second chance for the halves to disagree.
