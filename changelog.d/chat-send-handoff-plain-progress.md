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
- **Answers show the data they talk about.** When Agnes looks up a table, the table appears in the answer
  where the lookup happened (first rows, "Show all" in a scrolling box with a fixed header), with Copy
  (pastes as columns in Sheets and Slack) and CSV download. A single-number result shows as a key number
  card with what it counts, where it came from and Pin to Home. Suggested follow-ups send when clicked
  (a pencil puts one in the box to edit first) and appear only once the answer is complete. Links in an
  answer have a copy button on hover, Copy on an answer pastes clean text instead of markdown symbols,
  and sources read as names ("Orders", "FX rates daily") instead of table ids.
- **Documents Agnes found show as a list you can share.** A document search shows each file once, its name
  linking to the original, the passage that matched and a "Matched by name only" hint for weak matches, with
  a copy button on each row and Copy all links for the whole list.
- **Approvals say what will happen.** A tool without its own preview asks in words ("Let Agnes update CRM
  opportunity?") instead of naming the tool, and a command says what it does ("This looks up data. Nothing
  is changed."); one that deletes files or data is marked as dangerous.

### Fixed
- **A failed answer still says so after a reload.** Reopening a chat whose last answer failed shows "This
  answer didn't finish…" with Ask again, instead of the half-written answer alone.
