### Fixed
- **A hosted data app can no longer replace your Agnes sign-in through its own responses.**
  The app proxy now drops any `Set-Cookie` an app sends for an Agnes cookie
  (`access_token`, `web_csrf`, `agnes_*`, `adp_preview*`), so opening an app no
  longer signs the viewer out of Agnes or into another account. Other cookies
  an app sets still reach the browser, now each as its own header: an app that
  set several cookies in one response used to get them merged into one.
