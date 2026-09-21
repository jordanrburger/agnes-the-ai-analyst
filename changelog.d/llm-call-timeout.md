### Fixed
- **A slow or stuck LLM call can no longer outlive a worker job's own tick
  budget.** The structured-extraction protocol (`extract_json`) now accepts
  an optional per-call `timeout_s` — a whole-call wall-clock budget spent
  across every provider request and retry a call makes. The session-facets
  chat driver passes its remaining tick budget (a call is not even started
  once too little of it is left); the analyst driver passes a fixed 120s
  cap. Without a caller-supplied budget, behavior is unchanged. A provider
  5xx is now classified as a transient, retryable error instead of an
  unclassified SDK exception.
