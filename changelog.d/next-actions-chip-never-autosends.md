### Changed
- **A suggested follow-up under an answer now fills the composer instead of
  sending itself.** Clicking a `next_actions` chip used to submit the model's
  own sentence immediately, as a message from the reader — persisted as a plain
  user row under their address, with nothing in the transcript to say it came
  from a chip. One click reported on a live instance as "Agnes made up a query
  from me. This was not my query", and started an eight-minute agentic turn the
  reader had to stop twice. The chip still does its job in one click — text in
  the composer, cursor in it — and Enter sends. The placeholder-detection
  special case that pre-filled only fill-in-the-blank suggestions is gone with
  the send it guarded.
