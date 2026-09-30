### Added
- **The Library lists the external systems your agents can reach.** The
  Capabilities tab has a new **Connections** section with one row per MCP
  source you have at least one tool on that your agents may call. Opening a
  row shows the tools it brings, which of them can change data, and which
  are blocked because no group of yours is allowed to write; a connection
  that runs on your
  own sign-in says whether you still need to sign in and links to
  [My connections](/me/connections). The rows are read-only: an admin
  decides which connections you get. The same rows are served as kind
  `mcp_source` by `GET /api/library`, `agnes library list|show` and the
  `library_list`/`library_show` MCP tools. On an instance with
  `named_browse_destinations` on, the section is on the Marketplace page.

### Internal
- `app/library_model.py` keeps one copy of the Library's section vocabulary.
  `build_library_model` carried a second, identical set of the same
  constants as locals, so a new section had to be added in two places.
