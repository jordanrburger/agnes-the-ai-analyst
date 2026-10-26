### Fixed
- **A hosted data app's responses can no longer replace your Agnes session cookie.**
  The app proxy now drops any `Set-Cookie` an app sends for an Agnes cookie
  (`access_token`, `web_csrf`, `agnes_*`, `adp_preview*`) or for a domain other
  than the app's own host, and drops `Clear-Site-Data`, so an app response no
  longer signs the viewer out of Agnes or into another account. Other cookies an
  app sets still reach the browser, now each as its own header: an app that set
  several cookies in one response used to get them merged into one.
