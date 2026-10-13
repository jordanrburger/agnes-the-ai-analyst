### Added
- **Agnes can propose personal notes from your conversations.** With the new `personal_memory_capture`
  switch on (it needs corporate memory, session analysis and chat user memory), session analysis
  proposes a note when a person said something about themselves, their work or the people they work
  with, from their chats and the Claude Code sessions they upload in the last 14 days. Every note waits
  on their notes page until they save or dismiss it, and is not proposed again once dismissed. It is
  taken only from what they typed, never from tool results, quoted or pasted blocks, and is never
  shown to anyone else. Shared conversations and conversations started without memory are never used.

### Changed
- **Session analysis prompt version 4.** A fifth knowledge-signal kind for what a user says about
  themselves; instances with corporate memory on re-extract their corpus once.
