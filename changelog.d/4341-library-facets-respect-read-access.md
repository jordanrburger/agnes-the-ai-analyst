### Fixed
- **Library entity facets and the entity typeahead no longer show a name the
  reader cannot read.** A label now comes only from an alias minted in a
  collection the reader can open, so an entity mentioned in two collections
  shows the name from the readable one, and typing part of a name that only an
  unreadable collection uses finds nothing. Subjects an admin marked `wrong` or
  `restricted` leave the menu, a `revealed` subject keeps its name, and counts
  and rows in a tiered collection follow the reader's audience class. Library
  labels and counts can change on upgrade: fewer names, corrected subjects gone.
