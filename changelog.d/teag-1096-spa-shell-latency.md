### Fixed
- Pages served by the web app shell (Home, Chat, Library and every other
  React page) load faster again: the shell answers its access checks once per
  request instead of repeating the same database lookups, and works out which
  fixed paths take precedence over a page's path pattern once instead of on
  every page load.
