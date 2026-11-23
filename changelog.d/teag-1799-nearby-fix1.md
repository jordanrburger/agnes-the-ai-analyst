### Fixed
- **Nearby artifacts compares short documents and finds a section by its own heading.**
  A source whose sections are all short is compared instead of answering `not_indexable`,
  `--heading "Root cause"` finds the one section whose path ends with it (several such
  paths answer `409 ambiguous_heading` with the full paths), and the comparison step is
  faster.
