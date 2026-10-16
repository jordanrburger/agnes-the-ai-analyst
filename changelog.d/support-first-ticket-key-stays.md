### Fixed
- **A report linked to a support ticket stays linked to it.** When the
  tracker raised a second ticket for the same report, its push switched the
  report to that ticket while replies kept going to the first. `POST
  /api/support/changes` now counts a change carrying a different key than
  the report's `stale` and applies nothing from it; an unlink still lets the
  next filing or push link the report again. When a filing comes back after
  the tracker's push already linked the report to another ticket, the filing
  counts as delivered and the log names both tickets.
