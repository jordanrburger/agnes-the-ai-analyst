### Changed
- **Similar questions and source gaps now include ones that say the same thing in other words.** Admins see
  them under Similar in the improvement lists, next to the look-alikes found by shared words, and still decide
  every merge. With Brain autopilot, a stored fact is also checked against the open questions closest to it in
  meaning, so more questions it answers get closed; a model call still says yes or no to each. Open questions
  and gaps are embedded by the hourly improvement run when the search embedding model is bge-m3 (built in or
  through the embedding endpoint); other models keep the word-only behaviour. See `docs/corporate-memory-v2.md`.
