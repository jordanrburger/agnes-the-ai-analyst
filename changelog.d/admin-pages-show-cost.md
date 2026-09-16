### Added

- The admin dashboards now show what the tokens cost, not just how many there were. `/admin/telemetry` gains a Cost card, `/admin/adoption` gains a Cost card and a per-user Cost column, and the adoption drill-down gains a Cost card. All four price through the same read model `/me/activity` already used, so the figures agree across surfaces, and a cost that cannot be computed renders as `—` rather than `$0.00`.
- `GET /api/admin/adoption/top-users` now returns `cost_usd` per row. The three other surfaces already returned it and only the templates ignored it; this row was the one that genuinely had no cost to show.
- **A user's Cost card no longer claims it priced tokens it could not.** The
  adoption numbers match `user_id OR username`, so a legacy session ingested
  before the v45 backfill (no `user_id`) counts toward that person's tokens,
  while pricing — keyed on `users.id` — cannot attribute it. The card still
  read "those tokens, priced" beside a figure covering fewer sessions. The
  drill-down now reports `cost_unpriced_sessions`, measured with the same
  query and predicate as the tokens themselves, and the sub-label says how
  many sessions went unpriced instead. The leaderboard's em dash for such a
  row is unchanged and stays deliberately distinct from `$0`: the spend is
  unknown, not zero.
- **A partial-cost warning says how much went unpriced, not just how often.**
  `cost_unpriced_sessions` counted sessions, so a $0.001 legacy session and an
  expensive one produced the same sentence; `cost_unpriced_tokens` rides
  alongside it and the card shows both.
- The telemetry Cost card says it is unfiltered. Every other KPI in that row
  narrows with the filters below it; this one is instance-wide for the window,
  and the label now says so instead of leaving the difference to be inferred.
  A guard also pins the four pages' `fmtUsd` to one another, so the same spend
  cannot start rendering two ways depending on which card you read.
- **The adoption leaderboard prices a whole page in one query.** Each row
  called the per-user pricing read, and each of those did three reads — one a
  Python fold over that user's ENTIRE session list, because the windowed
  by-model split had no repository aggregate. A `limit=100` page therefore
  issued hundreds of sequential queries and a hundred unpaginated history
  reads. `usage.tokens_by_model_for_users` (both backends, with a contract
  test) supplies the windowed `(user, model)` split directly, and the page is
  priced from that in Python. Same figure as before: the per-model groups are
  summed rather than a lump total being priced, so a row still matches what
  the user's own drill-down reports.
