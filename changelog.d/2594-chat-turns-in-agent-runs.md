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
  person watching — which is why a chat run that ends badly is acknowledged as
  it closes and never lights the owner's attention badge for an error they
  just watched happen. The `api` surface is deliberately excluded (that is the
  `/responses` path, which opens its own row).
