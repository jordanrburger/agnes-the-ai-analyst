### Added
- **A "Use <brand> in your AI tool" page at `/connect`.** One short page sets up
  Claude (claude.ai and Claude Desktop, recommended), Claude Code, other tools
  (Codex, Cursor, VS Code, ChatGPT) or the terminal, in three short steps each,
  with a picture of where to click, example questions, a "Having trouble?"
  section (including a request to send a Claude admin when custom connectors
  are locked) and a first question that names the instance brand. It is behind the new rollout
  switch `features.connect_page` (off by default, set in the admin server
  config). On, the Help menu entry, the Getting started checklist step, a new
  person's first sign-in landing and every old `/home#connect`, `/home#cli` and
  `/home?tool=` link lead to `/connect`, and the welcome tour no longer starts
  by itself on `/chat` (Restart getting started still runs it). Off, nothing
  changes.

### Changed
- The connect guide layout and copy changes (numbered steps with one short
  instruction each, "Sign in" and "Ask your first question" titles, one copy box
  style for URLs, commands, configuration and the first question) are not behind
  the switch: they also show on `/home` while it is off.
- The server key in the connect guides (`claude mcp add`, Codex, Cursor and VS
  Code configuration) is now a slug of the instance's short brand name (at most 20 characters) instead of `agnes`,
  and the check question is "Using <brand>, what can you see for me?".
- The MCP connector now reports the instance brand as its server name instead
  of `Agnes`, so a person sees the same name in their AI tool as in the product.

### Fixed
- The first chat reply, the empty-knowledge prompt, the add-packages toast and
  the store upload messages no longer talk about "your Stack"; they use plain
  words instead.
