### Fixed
- **SharePoint "Test connection" no longer fails for a `Sites.Selected` app
  registration.** Graph refuses every site listing for that permission, and the
  test read the 403 as a broken connection even though the certificate and
  token had already authenticated. It now reports the connection as
  authenticated, checks each site added by URL, and shows a warning naming any
  saved site the app has no grant on. Other errors still fail as before (#2952).
