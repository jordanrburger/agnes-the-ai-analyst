### Fixed
- **`GET /api/library?query=`, `agnes library list` and the MCP tool `library_list` find
  what the Library page's search box finds.** A query of several words, such as
  `sales orders`, now lists a row that holds every word in any order across its name,
  description, type, owner, tags and table names, ignoring case and accents (`cafe` finds
  `Café menu`). Before, the whole query had to appear as one piece of text in the name or
  description, so a multi-word search on the CLI or through an agent returned nothing.
