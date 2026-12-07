### Fixed
- **The ontology builder's Sample step says why a collection cannot be sampled.** It used to
  answer "wait until they are indexed" for every case. It now tells you apart: no permission
  to read the collection's text, no indexed documents yet, or indexed documents without text.
  The API answers `422` with `collection_not_readable`, `no_indexed_documents` or
  `documents_without_text`.
