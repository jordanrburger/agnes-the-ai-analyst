### Fixed
- **An uploaded `.xlsx` with a text column that starts empty keeps its number and date columns.** A
  sheet whose notes column is empty in its first data row and holds text further down used to be loaded
  with every column as text, so `SUM` over its numbers failed with `sum(VARCHAR)`. The reader now retries
  with empty cells read as text and keeps that result unless it would turn a column of numbers into text;
  only then is every column loaded as text, with the note saying so, as before. Applies to collection
  uploads and chat uploads.
