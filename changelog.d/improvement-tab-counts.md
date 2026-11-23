### Added
- **Improvement tabs show what is waiting on them.** For an admin, Review,
  Source gaps, Open questions and Data requests each show their count next to
  the tab name, the same numbers the Improvement badge in the admin menu adds
  up, so work waiting on another tab is visible from Review. The admin
  overview API (`GET /api/admin/dashboard/overview`) returns them as `tabs`.
