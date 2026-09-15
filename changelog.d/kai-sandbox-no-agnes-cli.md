### Fixed
- **The engine sandbox no longer opens a data question by running a command it does not
  have.** The workspace prompt is rendered from one template for every surface, and its
  opening rules told the agent to start with `agnes catalog` / `agnes schema`. That is right
  on an analyst's laptop and in the native/docker sandbox, whose image stages the CLI wheel
  at build time — but the embedded engine's sandbox image ships no `agnes` binary at all, so
  the agent's first move was a Bash call that exited 127, followed by a whole round trip to
  work out what to do instead. On a dev instance 4 of 175 chats paid that (only 11 used Bash
  at all). `GET /api/kai/workspace` now renders with `has_cli=False`, which replaces those
  opening rules with the `catalog` / `schema` / `describe` / `query` tools that actually
  exist there and states plainly that the CLI reference further down the document describes
  a laptop. Every other surface renders byte-identically to before.
