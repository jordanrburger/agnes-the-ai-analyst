### Fixed
- **A question asked from Home, ⌘K or the Ask box shows up in the chat straight away.** The chat opens
  inside the app instead of reloading the page and draws your question with "Thinking…" in its first frame,
  so the empty chat greeting and the table-shaped loading placeholder no longer flash before the answer
  starts. The chat is titled with your question from the start, and the question stays in place when the
  conversation takes over. "Ask Agnes" in the ⌘K search now sends the question instead of only filling it
  in, and the Ask box closes once the question is on its way.

### Changed
- **Chat progress reads in plain words.** Steps name what Agnes is looking at ("Looking up web sessions",
  "Checking which data is available", "Looked through company knowledge") instead of tool names, and the
  live line under a question uses the same words. A failed step says what happened in a sentence
  ("Company knowledge search is turned off. An admin can turn it on.", "That lookup didn't work.") with the
  raw error under Details. While Agnes is still working the step line keeps its spinner and says how many
  steps so far; a finished group with failed steps no longer shows a green check and counts them as
  "didn't work"; a step waiting on your approval says "Waiting for your OK".
