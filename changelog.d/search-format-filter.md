### Added
- **Document search can be narrowed to file formats.** `GET /api/collections/search` takes an optional repeatable
  `format` parameter (for example `?format=pdf&format=docx`; file extensions without the dot, case-insensitive), matched against the file's recorded type, or its name's extension when no type was recorded.
  The filter is applied while candidates are selected, not to the top results afterwards, so it never hides a real
  match. The response echoes the applied list as `searched_in.formats`. The `collections_search` MCP tool takes a
  matching `formats` list and `agnes collections search` takes a repeatable `--format`. When nothing is found, the
  search `hint`, the chat caption and the CLI say which formats were searched.
