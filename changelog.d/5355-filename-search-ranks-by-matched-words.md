### Fixed
- A document search now finds a file whose name contains every word of the query even when a common word matches more file names than the search's
  candidate limit. Filename candidates are ordered by how many query words the name contains before the limit applies, on both app-state backends.
  On Postgres a filename lookup that runs past 10 s now ends with the existing `search_unavailable` outcome instead of running on.
