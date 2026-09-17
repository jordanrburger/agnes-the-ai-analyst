### Fixed
- **A turn you take with an agent in chat now shows up in its run history.**
  `GET /api/v1/agents/{slug}/runs` (`agnes agent runs <slug>`, the MCP
  `agent_runs` tool) only ever recorded runs dispatched through the job queue
  — `POST /responses` and the scheduler — so an agent used daily in web chat
  read as an agent that had never run, while `/usage` happily counted the same
  turns' tokens. Chat turns are now recorded from the manager's own turn seam:
  one row per turn, opened when the message reaches the sandbox and closed
  with the outcome, tokens and cost the turn's trace and `usage_turns` row
  already carried. (#2594)

### Added
- **`trigger_kind=chat`** on `agent_runs`, so "what did this agent do
  overnight" can still be asked without every chat message in the way. Its own
  kind rather than `manual`: both are a person asking, but only one had a
  person watching. The `api` surface is deliberately excluded (that is the
  `/responses` path, which opens its own row).

### Changed
- **Chatting with an agent someone shared with you does not put your messages
  in front of their other grantees.** A run row is readable by everyone who may
  run the agent, while a chat session is readable only by its participants — so
  a chat run stores the message and the answer excerpt only when the agent's
  OWNER is the one chatting; otherwise `prompt` is a withheld marker and no
  `summary` is written. Outcome, tokens, cost and `session_id` are recorded
  either way, so cost and misuse review are unaffected. By the same rule, a run
  that ends badly is marked seen as it closes only when the owner was watching
  it; a grantee's failed turn stays unacknowledged and does reach the owner's
  attention feed.
