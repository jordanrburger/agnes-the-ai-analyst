### Changed
- **Extracting facts from documents is deprecated.** The ontology no longer takes part in ingestion; it helps search at question time (`features.ontology_query_map`). The setting **Extract facts from documents** and the `facts-extract` command keep working, off by default, until the ontology search map replaces them.
