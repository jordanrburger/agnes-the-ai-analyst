### Fixed
- Pages served by the web app shell (Home, Chat, Library and the other
  React pages, including their error and feature-off pages) load faster again: the shell answers its access checks once per
  request instead of repeating the same database lookups, and works out which
  fixed paths take precedence over a page's path pattern once instead of on
  every page load.
