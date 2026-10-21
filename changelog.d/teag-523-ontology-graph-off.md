### Fixed
- **The Ontology builder no longer sends failing requests when the fact graph is off.**
  The page created a draft through `/api/admin/ontology/drafts` on every load,
  which answered 404 twice and logged console errors before the "off on this
  instance" message appeared; it now shows its heading and that message at once
  and asks for a draft only when `graph.enabled` is on.
