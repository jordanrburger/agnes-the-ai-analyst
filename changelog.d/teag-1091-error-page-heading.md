### Fixed
- **Error pages name themselves with a page heading again.** Page not found, no
  access, any other error page and a feature that is turned off render their
  title as the page's `h1` instead of an `h3`, so screen readers announce the
  page by its title, as the server-rendered error page did before the move to
  React.
