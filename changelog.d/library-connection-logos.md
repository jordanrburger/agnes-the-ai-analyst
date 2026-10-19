### Changed
- **Library connections show the service's logo.** Connection rows, cards,
  the details panel and the Overview tile now draw the same brand logo the
  admin MCP sources list uses (GitHub, Slack, Linear, …), matched from the
  MCP catalog by endpoint. A connection that is not in the catalog shows its
  initials, as it does for admins. The Library row's `connection` block gains
  `catalog_slug` and `catalog_name`.
- **A connection's sign-in state looks the same everywhere, and its page
  shows the service's logo.** Sign in needed and Sign-in expired are the same
  muted amber pill in the Library list, cards, details panel and search
  results, on a connection's page and in My connections (before, plain text in
  the Library). Connected stays quiet in lists. The connection page and the
  admin MCP source page now show the brand logo in their header. New
  `SignInStatus` pattern; page header media gains a `logo` shape; the
  connection detail API gains `catalog_slug` and `catalog_name`.
