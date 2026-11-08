### Fixed
- **A page lists only the app routes its visitor can open.**
  The route list embedded in every page, including the sign-in page, no longer carries admin-only
  routes, routes behind a switch that is off, or routes that need a signed-in person, unless the
  visitor can open them. An admin still gets the full list. A signed-in person who follows a link to
  a page they may not open still sees why, without the page reloading.
