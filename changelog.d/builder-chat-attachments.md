### Added
- **The builder's conversation takes files.** `/skills` (skill, plugin and
  agent template) now has a paperclip in its composer — plus drag-and-drop
  onto the conversation and paste — for handing the assistant the raw
  material a draft should come from: a runbook, an export, the `.sql` that
  encodes how a team actually does the thing. Markdown, plain text, logs,
  SQL, CSV, TSV, JSON and YAML, up to 512 KB; only the first 20,000
  characters of a file are read, and the composer says so. The material rides one
  turn and is never stored — what survives is whatever the author accepted
  into the panel.
- **A proposal can be read, kept, and taken back.** The card shows the whole
  proposed text in a scrollable box — opening on content rather than on the
  file's frontmatter block — states how many lines it is, and says what the
  button commits to before it is pressed (the draft, not the published item).
  Accepting leaves an **Undo** on the receipt, because replacing a body writes
  straight to local storage and the browser's own undo cannot reach a field
  written by script. *Keep mine* now shuts the proposal instead of destroying
  it, and it can be reopened. Asking a clarifying question no longer throws
  the decision away.
- **An attachment offers; it never overwrites.** Fields the panel has not
  filled yet are written straight away. Anything the file would put over
  work the author already did is parked and shown as a question under the
  reply, with Replace and Keep mine. This is the difference between the two
  doors: the panel's *Upload a .md file* means "this IS the skill" and
  replacing is the point; dropping source material into a conversation is
  not a request to throw away what you already wrote.
- **A `.zip` dropped on the plugin builder's conversation goes to Contents.**
  No turn can read inside a bundle or write one, so it is routed to the slot
  that does take it and the conversation says so, instead of being accepted
  into a dead end.
