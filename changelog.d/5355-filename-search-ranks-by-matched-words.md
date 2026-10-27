### Fixed
- A document search now finds a file whose name contains every word of the query even when a common word matches more file names than the search's
  candidate limit. Files are ranked by how many query words their name contains before the limit applies, on both app-state backends.
