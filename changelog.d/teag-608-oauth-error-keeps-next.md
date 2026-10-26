### Fixed
- **A failed Google, Microsoft, Keboola or SSO sign-in keeps the page you were
  going to.** The sign-in page an OAuth failure returns to now carries the
  requested destination, so trying again lands on it instead of the home page.
  The destination is checked with the same same-site rule as every other
  sign-in redirect.
