### Added
- **A hosted data app's card now shows an app screenshot of its first screen.**
  After a new deployment reaches running, Agnes opens the app as a neutral
  visitor (no name, email or groups, at most three times per deployed code) and
  takes an app screenshot for its card on `/apps` and in Artifacts, unless the
  owner uploaded a cover image, which always wins. Only for apps that read data
  as their owner or a Service account, on an instance where apps have their own
  web address; the app screenshot stops showing when the app
  changes owner or the identity it reads data as, or when new code is deployed
  (until the new deployment's app screenshot is taken). `GET /api/data-apps` and
  `GET /api/data-apps/{slug}` carry it in `cover_url` with the new
  `cover_source` (`author`, `rendered` or `null`), served by
  `GET /api/data-apps/{slug}/screenshot`. An app can mark its first screen as
  ready with `window.__agnesReady = true` or `<meta name="agnes-ready">`. Kill switch `data_app_screenshots`
  (on). See [Data apps](/documentation/data-apps).

### Fixed
- **Deploying a hosted data app by branch name records the commit it deployed.**
  `POST /api/data-apps/{slug}/deploy` with a branch name such as `main` as
  `sha` now records and serves the full commit id that name pointed at, so a
  later deploy of the same branch after new commits counts as new code.
