### Fixed
- **Reports stay current when a few sessions grow very large.** After a session's
  telemetry changes, its usage is projected again from all of its events. On a
  session with tens of thousands of events, that took up to a minute and a half
  and repeated every half minute. It held the worker lane that projects every
  other session, so everyone's reports fell minutes behind. Projecting a session
  with more than 2,000 events now waits 30 s per 2,000 events, at most 15 minutes,
  after telemetry changes it. Smaller sessions keep the 30 s delay. Admin
  reassignments and re-projections are not delayed.
