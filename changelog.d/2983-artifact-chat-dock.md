### Added
- **The artifact sits beside its conversation in the chat.** A conversation
  opened from Ask Agnes (or `/chat?artifact=<ref>&ask=1`) shows the document
  next to the transcript as a live, sandboxed frame. Text, Pick and Region
  selections are staged above the composer and are sent with your next
  message, together with the artifact and version they came from. **Show
  beside chat** on an artifact the conversation touched, or on a staged
  "+ → Artifact" chip, shows any artifact you can read there instead. When a
  selection is refused, the message is kept as "Not sent" with the reason,
  and **Restore** puts it back once the same version is shown again. A
  conversation the server closes is explained in the chat with a way to start
  a new one. See `docs/artifacts.md` → *The artifact docked beside the
  conversation*.

### Changed
- **Answers in a conversation about an artifact never load a remote image.**
  The image is shown as a link to where it points instead.
- **The `companion_access` chat error frame names its reason** (`reason`,
  e.g. `artifact_chat_disabled`), beside the existing message.
