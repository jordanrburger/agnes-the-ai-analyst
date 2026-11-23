### Fixed
- **Live tables no longer show 0 rows or a recent sync time on Admin → Tables.**
  A Live (remote) table now reads "Live" in the Sync column, with when the
  source was last checked when known, and the registry API returns no row count
  or size for it instead of 0.
