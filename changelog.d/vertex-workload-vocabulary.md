### Fixed
- **Voice calls are a workload LLM routing and content export know.** `voice_call`, the workload a finished
  voice call is recorded under in the LLM call ledger, is now in the workload vocabulary, so `ai.routes` and
  `observability.content_export.workloads` accept it instead of refusing it as unknown.

### Internal
- The LLM cost accounting rule and `docs/observability.md` now say that every call to Vertex AI runs with a
  workload from the vocabulary, which is where its `agnes_workload` billing label comes from.
