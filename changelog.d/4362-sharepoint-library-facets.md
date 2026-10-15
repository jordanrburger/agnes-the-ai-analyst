### Fixed
- **Library facets and the facet typeahead work in SharePoint `document` mode
  at large scale.** The typeahead used to hit its statement timeout and answer
  with no values. The knowledge tab took 15–21 s on a collection with about
  a million SharePoint documents. Both now read fact counts per collection and
  per SharePoint permission set. This keeps the counts exact for each reader:
  a reader never sees a value only from documents they cannot open. The
  collection card's fact count uses the same counts. Postgres triggers keep
  the counts current in the same transaction as every claim, binding and file
  change. The migration fills them, which blocks writes to claims, documents
  and SharePoint bindings for its duration (about 15 s for 2.4 million
  claims). `agnes admin graph stats rebuild` recomputes them if needed.
  `collection` mode is unchanged.
