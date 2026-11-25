### Added
- **Any LangChain document loader can be a document source.** `LangChainSource` wraps a loader's `lazy_load()` as a
  `DocumentSource`, so what the loader returns is chunked, embedded and searchable like any other source, and a document the
  loader stops returning is removed. It reads the whole source on every run, and refuses to remove most of a Collection's
  synced documents in one run unless `allow_mass_delete` is set. See `docs/document-sources.md`.
