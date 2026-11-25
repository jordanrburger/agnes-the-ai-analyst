### Fixed
- **An archived chat channel can no longer be renamed or given a new description.** `PATCH /api/v1/chat-channels/{id}`
  answered `200` for a `name` or `description` on an archived channel, although archiving makes the channel read-only.
  It now answers `409 channel_archived`, as creating a thread already did. Archiving an archived channel again still
  answers `200`.
