### Fixed
- **Reports stay current when a few sessions grow very large.** After a session's
  telemetry changes, its usage is projected again from all of its events. On a
  session with tens of thousands of events, that took up to a minute and a half
  and repeated every half minute. It held the worker lane that projects every
  other session, so everyone's reports fell minutes behind. After telemetry
  changes a session, its projection now waits 30 s for every full 2,000 of its
  events: still 30 s below 4,000 events, at most 15 minutes. Admin reassignments
  and re-projections are not delayed. They run within 30 s even when a delayed
  projection of the same session is already queued.
