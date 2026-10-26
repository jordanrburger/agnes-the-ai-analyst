### Fixed
- **A group or a collection can no longer get a blank name.** Renaming a group to an empty or
  whitespace-only name answers 400 "Group name is required", as creating one already did, and a
  rename that collides with another group's name on Postgres reads "Group … already exists"
  instead of a message about DuckDB. Creating a collection (`POST /api/collections`,
  `agnes collections create`) trims the name and refuses one with no visible character
  (spaces, tabs, line breaks, zero-width characters) with 400 `collection_name_empty`, as
  renaming already did; renaming now also refuses a name made only of zero-width characters.
