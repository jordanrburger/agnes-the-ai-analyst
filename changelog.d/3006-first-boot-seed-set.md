### Added
- **A new instance can start on your model server.** The instance module takes `search_models` per instance and writes `search.embeddings` and `search.reranker` into the first `instance.yaml`. The API key is not seeded: store it with `agnes admin search-key set`, best before the first upload, since documents uploaded earlier match by words until they are embedded.

### Changed
- **A new instance starts with more of search and the Knowledge Graph on.** A VM created from the instance module writes these switches as on into its first `instance.yaml`: `better_search`, `search_index_mirror`, the Library knowledge map, graph name resolution, reconciliation and merge tools, Source Record claims and their sweep, typed values, exact answers, document status and the extraction coverage manifest on. None of them calls a language model. Existing instances keep their own values, `features.bge_m3_default` is not seeded, and an admin can change each in `/admin/server-config`.
