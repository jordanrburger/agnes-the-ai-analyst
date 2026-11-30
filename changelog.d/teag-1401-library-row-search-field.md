### Internal
- The Library no longer builds a `search` text for every row. Nothing read it:
  the `query` filter matches on the row's name, description, type, owner, tags
  and match terms, and neither `GET /api/library` nor the Library page ever
  returned the field. Search results are unchanged.
