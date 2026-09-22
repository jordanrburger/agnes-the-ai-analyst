### Fixed
- **Corporate memory now actually reads session transcripts.** The
  transcript detector looked for each turn's `role`/`content` at the top
  level of a session JSONL record, but every producer — Claude Code's own
  files, copied verbatim by the session collector, and the web-chat export
  that mimics them — nests the conversation under `message`. Every real
  transcript therefore reached the model as a run of empty
  `<turn role="unknown"></turn>` wrappers, so the detector analysed a blank
  conversation and found nothing, for both the CLI and web-chat corpora,
  since the feature's first release. Turns are now normalised through one
  shared reader before the prompt is built: bookkeeping records (attachments,
  titles, queued-prompt rows) are dropped rather than rendered as anonymous
  turns, tool calls and tool output are no longer presented as the analyst's
  own words, and the `max_turns` window is spent on conversation instead of
  on records the model never sees. A session with nothing said in it no
  longer costs an LLM call. The processor version is bumped so already-scanned
  transcripts are re-examined once and backfill what the fix can now see
  (#2694).
