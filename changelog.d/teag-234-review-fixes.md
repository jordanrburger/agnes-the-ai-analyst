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
- **A chat sandbox credential bound to one session can no longer list or mint
  links for the owner's other sessions** through the session file routes.
- **`cli/commands/agent.py` keeps its `noqa: E402` markers,** so the lint check
  passes again.
