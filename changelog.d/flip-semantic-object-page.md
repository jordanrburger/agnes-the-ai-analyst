### Changed
- **The semantic-layer object page is React only.** `/semantic-layer/{slug}/{object_id}`
  (a dataset, metric, relationship, constraint or glossary term of a semantic
  model) is served by the React shell; its server-rendered twin is gone. A
  missing object, a mismatched `model_id` or a model the caller cannot read
  still answers 404.
