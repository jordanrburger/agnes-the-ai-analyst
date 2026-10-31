### Fixed
- **`agnes query` and `agnes explore` print table values exactly as stored.**
  A value or column name with square brackets (`[draft] Q3 plan`, `[i]`) is no
  longer read as Rich markup, so it is not shortened, restyled or turned into a
  hidden link, and control characters such as ESC are shown as `\u001b` instead
  of reaching the terminal, so data cannot recolour or retitle it. CSV and JSON
  output are unchanged.
