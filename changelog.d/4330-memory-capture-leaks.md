### Fixed
- **Knowledge signals no longer go missing between session analysis and
  corporate memory.** A capture left `pending` (for example because the facet
  call finished after the tick's budget) is now retried at the start of every
  session-facets tick, wherever the walk is, instead of only while its page
  is held. A memory signal skipped for budget no longer counts toward the three
  attempts that abandon a capture. A capture that fails or cannot be stored
  is recorded `pending` instead of being forgotten. A signal the signal pass
  rejects is logged and recorded on the capture with its reason
  (`dropped:quote_not_in_user_turn` and the like) instead of disappearing.
  See `docs/session-analysis.md`.

### Added
- **Loop health shows how many memory signals found in conversations were stored.** `/admin/improvement/health`,
  `GET /api/memory/pipeline` (`captures`) and `agnes admin memory pipeline`
  report the knowledge-signal references found against the signals stored in
  the window, drops by reason, and pending and abandoned captures.
