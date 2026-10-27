### Fixed
- A document search now finds a file whose name contains every word of the query even when a common word matches more file names than the search's
  candidate limit. Filename candidates are ordered by how many query words the name contains before the limit applies, on both app-state backends.
  A filename lookup that runs past 10 s now ends and answers `search_unavailable`, so a broad reader's search no longer outlives the 60 s client timeout.
