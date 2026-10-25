### Fixed
- **An uploaded `.xlsx` with a text column that starts empty keeps its number and date columns.** A
  sheet whose notes column is empty in its first data row and holds text further down used to be loaded
  with every column as text, so `SUM` over its numbers failed with `sum(VARCHAR)`. The reader now retries
  with empty cells read as text and keeps that result when the columns it turns into text hold no
  numbers; otherwise every column is loaded as text, with the note saying so, as before. Applies to
  collection uploads and chat uploads.
