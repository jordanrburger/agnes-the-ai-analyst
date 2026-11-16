### Changed
- **Graph extraction uses the Anthropic Batches API by default.**
  `extraction.facts.transport` now starts as `batch`, which costs half as much per
  document as `sync`. A batch usually finishes in under an hour and takes up to 24
  hours, so a new document reaches the graph later than before. An instance that
  saved `transport` keeps its value, a connection can still override it, and an
  instance whose provider is Vertex AI keeps running `sync`, because the Batches
  API has no Vertex equivalent. Extraction itself is still off until
  `extraction.facts.enabled` is turned on.
