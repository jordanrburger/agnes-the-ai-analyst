### Fixed
- **An uploaded `.xlsx` whose column starts with empty cells keeps its number and date columns.** A
  sheet with a mostly empty column that holds text further down (a notes column) used to be loaded with
  every column as text, so `SUM` over its numbers failed with `sum(VARCHAR)`. The reader now first retries
  with empty cells read as text, and loads every column as text only when a column really mixes numbers
  and text. Applies to collection uploads and chat uploads.
