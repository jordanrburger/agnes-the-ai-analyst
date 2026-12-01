### Added
- **A hosted data app's card now shows a picture of its first screen.** After a
  new deployment reaches running, Agnes opens the app once as a neutral visitor
  (no name, email or groups) and takes a picture for its card on `/apps` and in
  Artifacts, unless the owner uploaded a cover image, which always wins. Only
  for apps that read data as their owner or a Service account, on an instance
  where apps have their own web address; the picture stops showing when the app
  changes owner or the identity it reads data as. `GET /api/data-apps` and
  `GET /api/data-apps/{slug}` carry it in `cover_url` with the new
  `cover_source` (`author`, `rendered` or `null`), served by
  `GET /api/data-apps/{slug}/screenshot`. An app can mark its first screen as
  ready with `<meta name="agnes-ready">`. Kill switch `data_app_screenshots`
  (on). See [Data apps](/documentation/data-apps).
