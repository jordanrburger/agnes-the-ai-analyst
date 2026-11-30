### Added
- **Report authors can give readers non-date filters without writing JavaScript.** A SQL query in a report
  can declare list parameters (`string[]` or `int[]`) that readers pick from, for example several accounts
  or regions at once. A list goes in `col IN ($accounts)`, and `($accounts IS NULL OR col IN ($accounts))`
  makes an empty choice read every row. Values are typed and checked against the allowed list; at most 100
  per list. `agnes artifact query --param` takes a repeated name for a list and `NAME=list:` for an empty
  one; the MCP `artifact_query` tool takes a JSON array.
