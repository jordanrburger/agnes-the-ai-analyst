### Added

- The admin dashboards now show what the tokens cost, not just how many there were. `/admin/telemetry` gains a Cost card, `/admin/adoption` gains a Cost card and a per-user Cost column, and the adoption drill-down gains a Cost card. All four price through the same read model `/me/activity` already used, so the figures agree across surfaces, and a cost that cannot be computed renders as `—` rather than `$0.00`.
- `GET /api/admin/adoption/top-users` now returns `cost_usd` per row. The three other surfaces already returned it and only the templates ignored it; this row was the one that genuinely had no cost to show.
