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
  place (`other`), and the share resting on the model's unaided opinion
  rather than user feedback or a recorded error — plus the individual
  conversations behind each count. A success rate means something different
  when most of it is model opinion, and this is what says so.
- `GET /api/admin/session-analysis/tools` and a Most-used tools panel.
- Task categories on the overview now carry token cost and tool-error counts,
  and selecting one opens its conversations.
- `GET /api/admin/session-analysis/facets` gained `sentiment`, `failure_type`,
  `days` and `flagged` filters, and now returns `total` alongside the page so
  the drill-through can page.
