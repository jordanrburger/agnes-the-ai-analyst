### Fixed
- **Session analysis no longer reads a finished long run as cut off.** With personal memory capture on, shortening a
  long transcript could cut the final reply at its opening, and the model then judged the run as ended abruptly. The
  last assistant message and anything after it now keep their ending, and the model is told when the reply reads as
  finished. Conversations already analysed keep their verdict until they change. See `docs/session-analysis.md`.
