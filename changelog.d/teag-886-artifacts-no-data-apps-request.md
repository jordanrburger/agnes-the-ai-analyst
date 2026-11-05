### Fixed
- **Artifacts no longer requests data apps when data apps are off.** With
  `artifacts_apps_merged` on and `data_apps.enabled` off, opening Artifacts
  called `GET /api/data-apps`, which answered 404 and left a failed request in
  the browser console. The page now treats apps as folded into Artifacts only
  when data apps are on too, as the switch describes, and lists only pages
  otherwise.
