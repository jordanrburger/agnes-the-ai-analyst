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
- **The instance-wide Cost card withholds a figure it cannot reconcile.**
  Instance-wide pricing can only use the Postgres `usage_turns` ledger, which
  may cover a subset of the session summaries while a backfill runs — so the
  adoption and telemetry cards showed every summary token beside a fraction of
  its cost, with nothing saying the figure was partial. The totals are now
  reconciled first; when they disagree the tokens are still reported and
  `cost_usd` is `null` with a `cost_partial_reason`, because an understated
  bill is worse than no bill.
- **A partial-cost warning says how much went unpriced, not just how often.**
  `cost_unpriced_sessions` counted sessions, so a $0.001 legacy session and an
  expensive one produced the same sentence; `cost_unpriced_tokens` rides
  alongside it and the card shows both.
- The telemetry Cost card says it is unfiltered. Every other KPI in that row
  narrows with the filters below it; this one is instance-wide for the window,
  and the label now says so instead of leaving the difference to be inferred.
  A guard also pins the four pages' `fmtUsd` to one another, so the same spend
  cannot start rendering two ways depending on which card you read.
