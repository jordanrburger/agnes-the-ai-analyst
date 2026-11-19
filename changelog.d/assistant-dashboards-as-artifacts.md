### Changed
- **Agnes builds a dashboard or report as an artifact by default, not as a
  hosted app.** An app runs its own container and costs many times more, so
  the assistant builds one only when you ask for an app or the need calls for
  one (its own code, a multi-step workflow, records it stores, input that must
  be saved). When unsure, it builds the artifact and mentions an app only if
  one clearly fits.
