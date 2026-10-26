### Fixed
- **Library search finds a data package by the name of a table it holds.** Searching the
  Library (the page's search box, `GET /api/library?query=`) for a table's name or id
  returned nothing unless the text also appeared in a package's name or description; a
  data package granted to you now matches the names and ids of its tables.
