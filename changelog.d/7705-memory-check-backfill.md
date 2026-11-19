### Added
- **Memory items applied without a check are re-checked too.** With the `memory_check_backfill` switch on,
  the hourly re-check drafts one or two memory checks for one applied item that has none, when fewer than
  three items are due and today's check budget has room, and the next tick re-checks that item like any
  other. A check that fails files the usual update proposal for a person; nothing changes on its own.
  Drafting counts toward the daily check budget, one item a tick. Off by default.
