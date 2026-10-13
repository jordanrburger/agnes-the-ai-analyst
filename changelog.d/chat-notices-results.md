### Changed
- **Chat problems read as plain notices.** An error, a stopped turn or a
  limit now shows as one design-system notice in the conversation, in words
  that say what to do next, with the technical message behind "Technical
  details" instead of quoted in the sentence. An overloaded model reads as
  "busy, try again in a moment" in warning colour, not as a red failure. The
  status line no longer prints raw error codes, and reloaded history shows
  interrupted turns with the same notice as the live chat.
- **The inline artifact result is a design-system card.** Same behaviour as
  before (preview of a new artifact, Open, Undo and Restore, a compact row
  for a new version), now rendered by the chat's React transcript layer.
