### Added

- `GET /api/me/stats/summary?days=` returns the Activity center header (activity strip, team leaderboard when enabled, last session upload) as JSON, so the `/me/activity` page can be rendered from the API.

### Internal

- The four `/api/me/stats/*` reads declare response models, so the SPA gets typed schemas for them.
