### Added
- **Review filters and waiting counts cover every proposal.** With the
  `improvement_review_counts` switch on, the Review page's Target, Action,
  Check and Domain filters apply on the server to every proposal in Waiting,
  Applied and Rejected, with counts over all of them; semantic-layer edits are
  "Edit" in the filter as on the row, Domain offers "No domain", and the
  "N of M proposals shown" line appears only while more can be loaded.
  `GET /api/memory/proposals` takes repeatable `action`, `domain_id` (`none`
  for no domain) and `check`, and returns `total`, `action_counts`,
  `domain_counts` and `check_counts`.
- **One waiting number for Review.** With the same switch on, the Review tab,
  the admin Overview, the Memory review Inbox item and the Improvement badge
  count memory proposals and semantic-layer edits the same way; the badge's
  label names each part; the separate Semantic findings row and Inbox items
  close, since Memory review counts those edits. Improvement and metric-owner Inbox items are titled
  by name with the count on the second line, and the Memory review item opens
  a short list of what waits instead of the whole Review page.

### Fixed
- The admin menu badges and the Inbox count update right after a Review
  decision instead of on the next page load, and the Inbox picks up proposals
  that conversation analysis writes, and a restart, within seconds instead of
  at the next five-minute refresh.
