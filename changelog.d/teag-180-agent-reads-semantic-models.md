### Fixed
- **An agent can read the semantic models its owner granted it.** An agent
  built in the `/agents` builder saw the metrics and glossary of a semantic
  model but never the model document itself — `semantic_model_search` came
  back empty and `semantic_model_get` answered 403 — because the read check
  turned every agent and chat-session caller away. Such a caller now reads a
  model through a direct grant or a linked Data Package inside its own
  scope, never through admin authority (TEAG-180).
