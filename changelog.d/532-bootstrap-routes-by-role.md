### Fixed
- **A page opened without signing in carries a shorter list of app routes.**
  The sign-in page and other pages a visitor reaches without a session no longer embed the admin-only
  routes, the routes behind a switch that is off, or the routes that need a signed-in person. A signed-in
  person still gets the full list, which the app uses to explain why a page is refused.
