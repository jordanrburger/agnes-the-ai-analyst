### Fixed
- **Web chat: shortcuts no longer eat text typed outside the message box.**
  Typing while the message box was not selected used to drop everything up to
  the first `/`, leave the rest starting with `/` (so a link like
  `https://…` lost its start and could open the skills list), and start a new
  chat on every `n`. The single-key shortcuts **N** (new chat) and **/** (back
  to the message box) now work only right after **Esc** from an empty message
  box, once per **Esc**; any other key, a click or a focus change cancels
  them. The skills list opens only for a `/` typed into the empty, selected
  message box, never for pasted or leftover text, and IME composition never
  completes or sends a message.
