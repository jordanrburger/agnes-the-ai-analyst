### Fixed
- **An admin's agent now says which connection tools it does not get, instead of
  losing them silently.** A named agent gets only the tools, and the permission to
  change data, granted to its owner's groups, even when the owner or the person
  chatting is an admin. The check at the start of a conversation used to leave out
  tools granted to none of those groups, so the agent was not told about them and
  the Library still said "Agents can use this". With the `connection_agent_tool_grants`
  switch on, that check lists those tools as unavailable with the reason on both
  chat engines. The Library row counts the tools agents the admin creates get, and
  the connection page, `GET /api/mcp/passthrough/sources/{id}` and `agnes library
  show` mark the rest **Not granted to your groups** or **Writes not allowed**
  (`agents_allowed`, `agents_refusal`). Off by default; see `docs/feature-flags.md`.
