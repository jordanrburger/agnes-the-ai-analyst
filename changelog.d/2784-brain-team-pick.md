### Fixed
- **Company knowledge hinted for one team no longer waits for a person just
  because its author is in several groups.** When exactly one of the author's
  groups is granted the lesson's memory domain, and everyone behind the lesson
  is in that group, Agnes keeps the lesson to that group and says why in Review
  (`team_hint_group.reason` in `/api/memory/proposals`). Under automatic
  approval, lessons already waiting for that choice get their group on the
  next check run and are checked again for it, then go to the approval policy
  as before. A person can still change the group, and when no
  single group fits, a person still chooses. Applies while
  `memory_team_hint_scope` is on.
