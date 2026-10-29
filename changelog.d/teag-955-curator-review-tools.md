### Added
- **Domain curators get the review tools admins have**, behind the
  `memory_curator_tools` switch (off by default): one rolling Inbox item per
  curated domain ("Finance memory review · 7 ready to decide · 14 waiting")
  that comes back only when more become ready, Improvement in the main
  navigation with that count (also for metric owners), an Inbox note when a
  group is given a curation grant, a warning on Access when the curated domain
  reaches nobody, a read-only Open questions tab for the curator's domains
  (`GET /api/memory/curated-questions`), and a co-sign for proposals that name
  two domains (`PUT /api/memory/proposals/{id}/cosign`, shown as
  "Sales: approved by Tomás · Finance: waiting"); admins keep the decision.

### Changed
- The curation grant now reads "Review memory proposals and retire items in
  this domain", keeping "decide" for decision rights.
