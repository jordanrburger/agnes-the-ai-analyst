### Fixed
- **A semantic-model metric's synonyms are now scoped to its own dataset.**
  Every metric of a model used to carry the union of ALL its datasets'
  `ai_context.synonyms` — a model with 20 datasets and 114 synonyms total gave
  every metric the same full list, so synonyms could not tell metrics apart.
  A metric now gets the model's own synonyms plus only its bound dataset's.
- **Chat landing's starter questions and `GET /api/metrics` no longer show a
  raw metric id** (`What is actual_hours right now?`). A model author can
  declare an explicit `display_name` via the AGNES `custom_extensions`
  payload on a metric; absent that, an id-like name is humanized
  (`actual_hours` → `Actual Hours`) instead of shown verbatim. See
  `docs/semantic-layer.md`.
