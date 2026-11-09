### Fixed
- **Session analysis no longer reads a finished long run as cut off.** With personal memory capture on, shortening a
  long transcript could cut the final reply at its opening, and the model could then judge the run as ended abruptly.
  The last assistant message now keeps its ending, and the model is told that a `[...]` is the platform's shortening.
  Conversations already analysed keep their verdict until they change. Where the shortening changed, the conversation
  panel says so and offers Re-extract now instead of showing a transcript the model never saw. Prompt & vocabularies
  now shows what the model is told. See `docs/session-analysis.md`.
