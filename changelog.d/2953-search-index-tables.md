### Internal
- **Two empty tables for one search index.** `search_documents` and `search_vectors` (one vector per document and model), a repository with word and vector candidates behind a read scope that returns nothing when the reader reaches nothing, and isolation tests. Nothing reads or writes them yet, so search does not change.
