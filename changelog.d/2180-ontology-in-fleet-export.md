### Changed
- **The fleet export says whether an instance has an ontology.** The `graph_size` table gains four columns: the
  number of ontology models, entity types and relationship types, and a 16-character fingerprint of the rendered
  ontology and extraction prompt. Counts and the fingerprint only; no name, type name or description leaves the
  instance. See `app/user_docs/ops-export.md`.

### Fixed
- **A relationship note written as an object no longer breaks the ontology prompt.** A relationship whose
  `ai_context` was an object with `instructions` made the rendering fail, which stopped the extraction prompt and
  the graph export; it now renders the instructions like a text note.
