### Changed
- **Chat on Vertex AI runs the command line's background work on the latest Haiku by default.**
  A blank `chat.vertex_background_model` resolves to `claude-haiku-5-5` instead of the command
  line's own default, which answers 404 in a project that has not enabled it. A saved
  `chat.vertex_background_model` still wins, and the latest Haiku must be enabled in the project.
- **Graph extraction uses the Anthropic Batches API by default.** `extraction.facts.transport`
  starts as `batch` where it is not set. A batch costs half as much per document as the
  synchronous API and takes up to 24 hours, so a new document reaches the graph later. A pass that
  resolves to `batch` runs as one pass instead of being split into partitions. A transport saved
  on the instance or on a connection keeps its value, and an instance whose provider is Vertex AI
  keeps running `sync`. Extraction itself is still off until `extraction.facts.enabled` is on.
