### Fixed
- In the `document` SharePoint read model, deciding which collections a reader may see (a collection is shown only
  when the reader can read at least one document in it) no longer scans every document permission of the reader on
  each request; at one million documents it took several seconds per request and now takes milliseconds.

### Internal
- Alembic revision `0296_sp_binding_corpus_id` (Postgres only) adds `sp_file_bindings.corpus_id`, kept equal to the
  bound file's collection by a foreign key that follows a file moved to another collection, an index of
  `sp_file_bindings` by collection and permission set, and two indexes on `corpus_files` (`(id, corpus_id)` and the
  collection of non-SharePoint files).
