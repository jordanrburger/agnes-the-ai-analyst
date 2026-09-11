### Fixed
- **Editing what you just published no longer disappears.** After a save the
  panel stayed live and the assistant kept writing to it, but nothing was
  stored and Save had been replaced by "Open in Library" — every keystroke
  was discarded in silence. Editing now becomes an edit *of* the saved item,
  with Save changes; where a review queue blocks that, the button says so
  instead of failing on the press.
- **Any turn that rewrites a field can be undone**, not only one carrying a
  file. A suggested chip is one click and its wording does not say which
  fields it will rewrite.
- **A kept proposal can be thrown away.** "Show it again" was the only
  control on it, so a reader who had finished deciding could not clear the
  row.
- **A turn that changes nothing says so.** The receipt was suppressed
  whenever a proposal existed — including a dismissed one — so a suggested
  action could be clicked and leave the screen silent.
- **Refusing a file now says what to do instead.** A PDF or `.docx` — the
  likeliest first drop, and the one the feature's own pitch names — got the
  same "only text files" list as everything else, with no next move. Each
  refusal now names the gap and the one thing that works today.
- **The composer says a file is an option.** Nothing on the page mentioned
  attaching: the greeting, the placeholder and all three starters asked the
  author to type, so the affordance was discoverable only by hovering an
  unlabelled paperclip.
- **An attachment lost to a reload is named.** A file attached and never sent
  vanished silently; the conversation now says which one it was and that it
  needs attaching again. (The name is kept, never the contents.)
- **An instance with no model no longer strands the file.** A turn that came
  back `503` handed the attachment back above a composer that was by then
  permanently disabled.
- **Filling an empty panel from a file is undoable too**, matching the path
  that asks first. The draft also records which file it was drafted from,
  and stops claiming it once the text is hand-edited.
- Two files of the same name are distinguishable in the transcript, and a
  multi-file drop names the ones it did not take.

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
- **A turn can be stopped.** Send becomes Stop while the assistant is
  answering; stopping hands back the message and the attachment and leaves
  nothing changed. Previously the only way out was a 60-second deadline with
  a dead composer. Applies to every builder, not just this one.
- **Failures say something a person can act on.** A network error read
  `Failed to fetch` and an HTTP 500 read `internal` — the browser's exception
  text and an internal slug, shown as though they were answers.
- **A `.zip` dropped on the plugin builder's conversation goes to Contents.**
  No turn can read inside a bundle or write one, so it is routed to the slot
  that does take it and the conversation says so, instead of being accepted
  into a dead end.
