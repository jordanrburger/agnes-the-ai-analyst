### Added

- **`/admin/session-analysis` now has a conversation drill-through.** The
  page previously showed aggregates only: an operator could see that a
  category failed often, but nothing about why any single conversation in it
  did. A Conversations view lists each analysed conversation with its label,
  summary and outcome badges, and selecting one opens every stored facet —
  the verdict and what decided it, the model's confidence, the failure
  detail, what it would have done differently, what the user actually said,
  the conversation's shape and tool use, and its cost. All of it was already
  returned by `GET /api/admin/session-analysis/facets`; none of it was shown.
- **An Audit view answering whether the numbers can be trusted**, backed by
  the new `GET /api/admin/session-analysis/audit`. Reports the share of
  verdicts the model was unsure of, the share that contradict the sentiment
  the same extraction produced, the share the category vocabulary could not
  place — the catch-all `other` and the rows with no category at all, which
  mean the same thing here — and the share resting on the model's unaided opinion
  rather than user feedback or a recorded error — plus the individual
  conversations behind each count. A success rate means something different
  when most of it is model opinion, and this is what says so.
- `GET /api/admin/session-analysis/tools` and a Most-used tools panel.
- Task categories on the overview now carry token volume, spend and
  tool-error counts — reported separately, because model prices differ and
  token volume is not a stand-in for cost — and every column sorts, so a
  rare-but-expensive or rare-but-always-failing category can be found
  rather than buried under the ones with the most conversations.
  Selecting a category opens its conversations.
- `GET /api/admin/session-analysis/facets` gained `sentiment`, `failure_type`,
  `days` and `flag` filters, and now returns `total` alongside the page so
  the drill-through can page. `flag` selects the rows behind one audit check
  or `any` for the union, computed from the same conditions the audit counts
  with, so a card and the table it opens cannot disagree.

### Security

- **Reading the per-conversation drill-through is now audited.**
  `GET /api/admin/session-analysis/facets` was declared `exempt:ui_support`
  — a reason defined as "list/lookup backing a page, no sensitive content" —
  while returning task summaries, failure detail and what the user said, for
  other people's conversations. It now writes a
  `session_analysis.facets_browse` row, matching how the comparable
  cross-user read (`GET /api/admin/sessions/list`) has always behaved. The
  aggregate routes stay exempt: they carry no conversation content, and
  auditing a polling dashboard would only make the trail harder to read.

### Changed

- **The `days` window on `/api/admin/session-analysis/*` is now aligned to
  the UTC day.** Each route previously evaluated `now()` at its own instant,
  so the four requests the page fires together could land microseconds apart
  and a conversation sitting exactly on the boundary could be inside one
  response and outside another. Truncating to midnight makes every request in
  the same day compute the same instant, and lines the window up with the
  daily trend's buckets — the earliest bar is now a whole day rather than a
  partial one that shrinks as the day goes on. A window of N days is today
  plus the N-1 dates before it, so "last 7 days" covers seven calendar
  dates.
