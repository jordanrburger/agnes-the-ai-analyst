### Added
- **A switch to run graph extraction on the Anthropic Batches API by default.**
  `extraction.facts.batch_by_default` (`extraction_facts_batch_default`, off) makes
  `batch` the transport whenever `extraction.facts.transport` is not set. A batch
  costs half as much per document as the synchronous API and takes up to 24 hours,
  so a new document reaches the graph later. With the switch on, a pass that
  resolves to `batch` runs as one pass instead of being split into partitions, which
  the batch transport cannot run. A transport saved on the instance or on a
  connection still wins, and an instance whose provider is Vertex AI keeps running
  `sync`.
