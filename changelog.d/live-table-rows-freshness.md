### Fixed
- **Live tables no longer show 0 rows or a recent sync time on Admin → Tables.**
  A Live (remote) table now reads "Live" in the Sync column with no time, and
  sorts as having never synced under "Last synced"; the registry API returns
  no row count or size for it instead of 0.
