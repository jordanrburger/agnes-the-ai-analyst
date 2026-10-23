### Fixed
- **The Library type map loads in seconds for non-admin readers on large
  graphs.** The endpoint-evidence check now starts from the edge claims the
  reader can see instead of expanding every candidate fact's edges and claims
  first; who can see which fact is unchanged.
