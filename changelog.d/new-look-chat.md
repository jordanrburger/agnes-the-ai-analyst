### Added
- **Ask anywhere (new look).** New chat in the sidebar and ⇧⌘O open a floating Ask Agnes
  input over the page you are on; Enter starts a new chat with the question. Opened from a
  page about one thing, it shows that thing as a removable chip and sends it with the
  question, and the conversation shows a small "About" chip instead of the raw context.
- **@ mentions in the chat composer (new look).** Typing @ opens a picker of tables,
  artifacts and (for admins) people; picking one inserts it with its id.

### Changed
- **In the new look, chat uses the shared Composer**: one pill with a + menu matching
  Home's, a slow ring while you write, a beam while Agnes answers and a thinking orb in
  place of the dots (static under reduced motion). Data files and documents open the
  file picker straight away and upload as a card in the composer.
- **In the new look, every answer keeps a quiet action row**: Copy, Save as artifact,
  Make it an agent and the thumbs. Answers that used data list what they rested on, and
  "How I got this" opens the steps behind the answer (each query with its SQL, the
  definitions read and the documents found).
- **A failed answer reads calmly and survives a reload**: a grey note with Retry and
  folded technical details, saved with the conversation. An upload that can't be added
  says why on its card.
- Today's look keeps its chat as before.

### Fixed
- Opening an agent or a chat no longer makes requests that 404.
- The Files count no longer drops to zero on reload on an instance without a chat engine.

### Internal
- `Composer` (`web/src/patterns/Composer.tsx`), one input for every place a person
  writes to Agnes, and `AskPalette`.
