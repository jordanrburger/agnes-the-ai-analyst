### Fixed
- **A question asked from Home, ⌘K or the Ask box shows up in the chat straight away.** The chat opens
  inside the app instead of reloading the page and draws your question with "Thinking…" in its first frame,
  so the empty chat greeting and the table-shaped loading placeholder no longer flash before the answer
  starts. The chat is titled with your question from the start, and the question stays in place when the
  conversation takes over. "Ask Agnes" in the ⌘K search now sends the question instead of only filling it
  in, and the Ask box closes once the question is on its way.
- **A failed answer still says so after a reload.** Reopening a chat whose last answer failed shows "This
  answer didn't finish…" with Ask again, instead of the half-written answer alone.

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
- **Everything an answer makes starts with the same caption row.** Tables, key numbers, found documents and
  files share one header: an icon, a name, a line of context and quiet actions on the right. Numbers and
  tables sit in a white frame; documents and files sit in a tinted list. A key number has Pin to Home and
  Copy as icons in its caption. Files show what they are ("PowerPoint · 27 KB") with a Download button on
  the row and Save to Library on hover.
- **Tables printed by a lookup show in the answer.** When a data lookup prints its result as a text table,
  the table appears in the answer with Copy and CSV, like other lookups. A table the model writes itself gets
  Copy and CSV too when it holds numbers.
- **A failed answer reads the same way everywhere.** One notice where the answer stopped says what happened
  and has one button (Ask again, Connect, Try again), live and after a reload. A stopped answer is one quiet
  "Stopped" line, and the chat limit shows once, next to the message box.
- **Fewer buttons under an answer.** Save as artifact, Pin to Home, Make it an agent and Run details move into
  a ⋯ menu; Copy, the votes, Ask again and the time stay in the row.
- **The progress line reads the same way in every state.** Steps that didn't work show in amber with the
  ask-again hint inside the opened group, and stay neutral when the answer itself failed. Waiting on your
  approval shows a hand and "Waiting for your OK below". Readiness checks no longer show as steps, repeated
  identical steps collapse into one with a count, a lookup of a missing table reads "Looked for a table that
  isn't here", and "Thinking…" shows right away while a tool is being prepared.
- **Approval cards lead with what will happen.** The title says it in words ("Delete the scratch folder?",
  "Run the Nightly load job?", "Post a message to #sales-pipeline?"), the button says the action (Delete, Run,
  Post) and commands, ids and message bodies sit under Show command or Show message. Quick question cards say
  "Question 1 of 2" and show their keyboard hints on hover or focus.
- **Connecting a tool happens in the chat.** When a step can't run because a tool isn't connected, the answer
  shows a card with the tool's logo and a Connect button that signs you in and brings you back to the chat,
  instead of a link to the Library.
- **Links in an answer offer Copy link in a small card on hover**, instead of an icon over the next words.
