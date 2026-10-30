### Fixed
- **A note Agnes proposes in chat now shows its card under the answer on the
  docker chat provider too.** There Agnes saves notes through the
  `agnes-foundation` MCP server, and the chat did not recognise that server's
  `remember` call, so no **Suggest for everyone** / **Save for me** card
  appeared and the person could only act on the note from **Settings →
  Memory**. A note the viewer cannot act on now says so in a line ("Only the
  note's owner can change it." or "This note isn't available to you here.")
  instead of disappearing.
