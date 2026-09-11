### Removed
- **The assistant's follow-up suggestion chips.** "Make it stricter about
  numbers" does not say what it will do until after it has done it, and no
  labelling fixed that — a chip is a command whose effect cannot be known
  before the click, aimed at work that already exists. The starters on a
  blank panel stay: those are examples of what to build, not instructions to
  change something. The turn no longer asks the model for suggestions either.

### Fixed
- **Saving to the Library now actually ends in the saved state.** On the
  default private save the page stayed in the create flow: the green "Saved
  to your private Library" banner stuck around through any amount of further
  editing, still offering *Open in Library* as its primary action; the header
  never became *Save changes*, so an author who kept typing could only ever
  create a second copy; and the finished item stayed in the browser's draft
  slot, so a reload handed it back as unsaved work that could only be refused
  for a duplicate name.
- **One card per turn.** A turn that both wrote something and proposed
  something drew two stacked cards with no relationship between them, plus a
  third line above repeating one of them. It is now a single card: what was
  written (with *Undo*), what is proposed (with the two choices), and one
  footer stating the stakes once.
- **Asynchronous work can no longer land on the wrong item.** Switching
  between Skill, Plugin and Agent template while a reply or a file read was
  still in flight wrote the result into whichever draft was open when it
  finished — a skill's drafted fields into the agent template, a runbook
  attached to the wrong conversation, an uploaded `.md` into the wrong body
  past a confirmation given about a different item. The reply still waits in
  the transcript it belongs to, and says plainly that it wrote nothing.
- **Discarding a proposal leaves a line behind.** The card vanished with no
  trace while the reply above it still said the file's work was "offered, not
  applied" — promising an offer that was nowhere on screen.
- **A chat attachment no longer leaves the panel naming the wrong file.**
  Upload a file in the Configuration panel, then attach a different one in
  the chat and take its version: the panel's file card kept the first file's
  name and byte size over the second file's text, and marked it "edited
  here". The upload relationship ends when another file writes the body —
  the panel shows the text itself, editable, with "Drafted from <file>"
  naming the one that actually wrote it.
- **Save is gated on every floor the server enforces.** The description
  minimum was checked by the store and not by the page, so the column read
  "ready to save" directly above its own warning that the description would
  be refused — and the save came back refused. The line now names the
  shortfall: "needs 60 characters of the description (you have 15)".
- **"Upload a .md file" in the Configuration panel now switches.** With any
  text already written the button did nothing at all — the mode fell back to
  the editor on re-render, so the toggle never moved and no dropzone
  appeared. The dropzone also says the written text is still there, untouched,
  and how to get back to it.
- **A long proposal no longer fills the conversation pane.** A 405-line
  document rendered inline pushed the chat off the screen. The card states
  the size and offers *Read it first*; short proposals are still shown
  inline. Measured after: 21% of the pane closed, 53% expanded.
- **Suggested actions pre-fill the composer instead of sending themselves.**
  A chip is the model's sentence in your voice, and one click made a
  destructive rewrite cheaper than typing — measured on a real draft,
  "Shorten the body" cut it by 73% and removed five rules. The chat made this
  change after two live incidents; the builders had kept it. Applies to
  `/skills` and `/agents`.
- **A turn's receipt says how much changed, shows what changed, and stays.**
  It was one sentence naming a field ("Wrote the instructions.") in a
  variable the next turn overwrote. It now rides the message it describes,
  carries the shape of the edit (`−5 +2 lines`), and opens a line diff.
- **The header reports the state the page is in.** It read "Ready · nothing
  left to settle" beside a Save disabled by a review, and again over an item
  already published. The blocker is also visible now rather than hidden in a
  tooltip on a disabled button, and the count covers what is required so
  "4 of 5 · ready to save" cannot happen.
- **"Build another" no longer hands back what you just published** (it wrote
  the published item into the draft slot and read it straight back, then
  409'd on the name).
- **A review that is still running cannot settle against another draft.** Its
  poll survived a type switch and would discard whichever draft was open when
  the verdict landed.
- **A failed share gives the page back** instead of leaving Save dead until a
  reload.
- **Editing a published item starts from that item.** It inherited the
  unsaved draft's sharing, components and provenance; sharing is now shown
  rather than offered, because the update endpoint cannot carry it; and an
  existing item is no longer greeted as a blank page.
- Jumping to a fault opens the section it is in, the access summary keeps its
  group count, the review banner names the type it is about, and the
  conversation no longer carries one type's receipt, chips, error and
  half-typed message into another's.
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

### Changed
- **Every builder treats a suggestion chip the same way.** The Skill/Plugin
  builder, the agent builder, the semantic-model builder, the MCP-source
  builder and the data-package builder had drifted into three different
  behaviours. All five now show only the page's own starter chips, withdraw
  them once you have said something, and fill the message box on click instead
  of firing a turn — so you read what you are about to ask for before it is
  asked. The model's follow-up chips ("Make it stricter about numbers", aimed
  at work that already exists) are gone everywhere, and no turn asks for them.
  The MCP-source builder had no starters at all and now has three.
- **Every builder lets you stop a turn.** Only the Skill/Plugin builder turned
  Send into Stop while the assistant was working; on the other four a slow turn
  left a spinner and no way back. Stopping hands your message back into the box
  and changes nothing, and it is not reported to you as an error.
- **The semantic-model builder says what a semantic model is.** Every other
  builder opens with a card explaining the thing you are about to make; this
  one had only the "tell me which tables" greeting, which answers the easier
  of a first-time author's two questions.
