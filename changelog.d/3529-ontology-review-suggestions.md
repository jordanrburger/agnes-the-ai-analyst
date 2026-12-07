### Fixed
- **The ontology builder no longer lists a relationship suggestion you cannot add.** A relationship
  suggestion shows only while both of its entity types are in the draft or are pending suggestions, so
  dropping or dismissing an entity type takes its relationships off the list and restoring brings them back.
- **Dismissing a suggestion can be undone.** The dismissed suggestion is kept, the dismissal asks no
  confirmation, and its toast offers Undo (`POST /api/admin/ontology/drafts/{id}/suggestions/{id}/restore`).
