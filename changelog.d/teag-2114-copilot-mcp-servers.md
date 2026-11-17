### Fixed
- **Browser use works in Copilot chats.** With the Copilot chat harness, a
  conversation running on a Computer with the browser can now use it: the
  browser's read tools run without a card and clicking, typing and other
  actions ask for approval, as with the Claude harness. Copilot now accepts
  tools of every MCP server the conversation was set up with, including in
  fast private chats, and still refuses any other server. Behind the
  `copilot_conversations` switch.
