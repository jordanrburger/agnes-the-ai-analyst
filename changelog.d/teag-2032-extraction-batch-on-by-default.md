### Changed
- **Graph extraction uses the Anthropic Batches API by default.**
  `extraction.facts.batch_by_default` is now on, so `extraction.facts.transport`
  starts as `batch` where it is not set. A batch costs half as much per document
  as the synchronous API and takes up to 24 hours, so a new document reaches the
  graph later than before. An instance or a connection that saved `transport`
  keeps its value, an instance whose provider is Vertex AI keeps running `sync`,
  and turning `extraction.facts.batch_by_default` off restores `sync` as the
  default. Extraction itself is still off until `extraction.facts.enabled` is on.
