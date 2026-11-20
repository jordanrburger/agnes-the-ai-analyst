### Fixed
- **Voice calls are a workload LLM routing and content export know.** `voice_call`, the workload a finished
  voice call is recorded under in the LLM call ledger, is now in the workload vocabulary, so
  `observability.content_export.workloads` accepts it, and a route on it is shown with the `route_not_followed`
  warning instead of being refused as unknown: a voice call runs on the model its own configuration names.

### Internal
- The LLM cost accounting rule and `docs/observability.md` now say that every call to Vertex AI goes out with a
  workload from the vocabulary, which is its `agnes_workload` billing label, and name the one path that carries no
  labels yet.
