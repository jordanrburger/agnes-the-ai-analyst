### Changed
- **The tooltip on a date or time is now one readable line.** Hovering "2 hours ago"
  shows the local date and time to the minute with the zone named, then the UTC time
  in brackets, e.g. `Thu, 15 Oct 2026, 12:46 CEST (10:46 UTC)`. Seconds are gone, the
  UTC day is added when it differs from the local one, and a viewer whose zone is UTC
  sees the time once. Principle: `docs/ux-principles/dates.md`.
