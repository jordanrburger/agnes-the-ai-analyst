### Added
- **Report authors can give readers non-date filters without writing JavaScript.** `<agnes-filter param="…">`
  now drives the reader parameters of an artifact's own SQL, with single or multiple choice, searchable
  options from a list or from another query, and an All choice when the query guards for an empty list.
  A SQL query can declare list parameters (`string[]` or `int[]`), for example several accounts at once:
  a list goes in `col IN ($accounts)`, and `($accounts IS NULL OR col IN ($accounts))` makes an empty choice
  read every row. Values are typed and checked against the allowed list; at most 100 per list; a reader value
  with a backslash or a control character is refused. `agnes artifact query --param` takes a repeated name for
  a list and `NAME=list:` for an empty one; the MCP `artifact_query` tool takes a JSON array.
