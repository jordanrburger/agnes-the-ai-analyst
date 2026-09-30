### Added
- **A bound artifact conversation shows the artifact beside the chat
  (web chat; no page links to it yet).** `/chat?artifact=<ref>&ask=1`
  continues the reader's newest conversation bound to the artifact's chat
  settings or starts one, and docks the artifact next to the transcript as a
  live, sandboxed frame. Text, Pick and Region selections are staged above
  the composer and ride the next message with the artifact and version they
  came from. **Show beside chat** on an artifact the conversation touched, or
  on a staged "+ → Artifact" chip, docks any artifact the reader can read. A
  conversation the server closes is explained in the chat with a way to start
  a new one. Plain `/chat?artifact=<ref>` is unchanged. See
  `docs/artifacts.md` → *The artifact docked beside the conversation*.

### Changed
- **Answers in a conversation about an artifact never load a remote image.**
  The image is shown as a link to where it points instead.
- **The `companion_access` chat error frame names its reason** (`reason`,
  e.g. `artifact_chat_disabled`), beside the existing message.
