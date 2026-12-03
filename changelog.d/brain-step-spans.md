### Added
- **Traces show what the Brain decided.** Each step of the Brain's loop (fast path, analysis, capture, proposal,
  the AI judge or a hold, storing a fact, placing it on a Brain page) now sends one `agnes.brain.step` span with
  its decision, reason and the ids it acted on, and the model calls of that step appear under it. Spans carry
  labels and ids only, never text, and are sent only where an OpenTelemetry collector is configured.
