### Fixed
- **The file list in an `agent_ask` answer shows the agent's deliverables only.** It
  no longer includes uploaded input files, scratch files outside `outputs/` or
  helper scripts, so Claude Desktop does not present them next to the document.
  `agnes agent ask`, `agnes agent job` and `agnes chat` list `outputs/` files
  only, and the Slack link message skips helper scripts. The full listing stays
  available from `agent_session_files` and `GET /api/v1/sessions/{id}/files`.
- **A signed file link stops working when its owner loses access to chat.**
  Deactivation and a session revocation already ended a link; losing the chat
  grant now does too.
- **A chat sandbox credential bound to one session can no longer mint a signed
  link for the owner's other sessions.** Its own session and the sessions it
  delegated to are still allowed, listing and downloading are unchanged, and
  `agent_session_file_download` then answers with an authenticated path instead
  of failing.
- **A signed link serves only what is inside `outputs/` at the moment it serves
  it,** so a file swapped for an outward symlink after the check is refused.
- **`cli/commands/agent.py` keeps its `noqa: E402` markers,** so the lint check
  passes again.
- **The descriptor re-check behind a signed link now fails closed when `/proc`
  is unreachable,** instead of silently falling back to the path-based
  resolution the check exists to replace.
