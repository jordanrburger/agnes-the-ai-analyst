### Changed
- **The built-in re-ranker is one model, `minilm-multilingual`.** `search.reranker.builtin_model` takes `none` or `minilm-multilingual`; the English-only `minilm-en` is gone, and a stored `minilm-en` now reads as no built-in re-ranker (the search-models check shows `off`). The image carries one re-ranker instead of two.
