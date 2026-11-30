### Changed
- **Reports that fetch each reader's numbers from a connected system open faster.** Within one refresh for one
  reader, Agnes reads that reader's access rows (their groups, grants, the connection and tool settings) once and
  reuses them for every page it fetches, for at most 10 minutes, instead of reading them again before each page.
  The connected system still checks the reader's permissions on every call, the reader's own sign-in, rate limits
  and fetch budgets are still checked on every page, and the final check at the end of the refresh reads everything
  fresh. Nothing changes outside a reader's refresh.
