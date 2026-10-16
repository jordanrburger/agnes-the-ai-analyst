### Fixed
- **A report an admin resolved while it was being filed to the support
  tracker now stays resolved.** The tracker created the ticket anyway, and its
  first push reopened the report, linked it to that ticket and erased the
  resolution note. `POST /api/support/changes` now counts such a change
  `stale` and applies nothing from it; close the ticket in the tracker.
- **A report whose filing raced the tracker's first push is no longer logged
  as resolved locally.** When the push linked the report to the same ticket
  before the filing answer was recorded, the filing now counts as delivered.
