### Changed
- **A proposal Brain autopilot holds for people now says why.** Its page reads
  **Held for people** instead of a stale check status and gives the reason under
  **Held because**. A proposal held because it names an agreed definition lists
  each word that matched and, for an admin, the metric or glossary term it
  matched, so an admin can tell a real overlap from an accidental one. The proposal API returns
  `held_for_people`, and `agnes admin memory proposals show` prints the reason.
  See [Brain](/documentation/brain).
