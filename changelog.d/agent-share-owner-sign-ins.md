### Added
- **An agent's owner chooses, per connection, whose sign-in a shared agent
  uses.** For a connection where each person signs in with their own login,
  someone chatting with an agent shared with them now uses their own sign-in
  by default, and only for tools their own groups may use. The owner can
  instead lend their own sign-in for that connection ("My account") or keep it
  to themselves ("Nobody else"), under the agent's Capabilities or with `agnes
  agent sign-ins`. Postgres-backed instances only.
- **A chat tells you where to connect an account it needs.** When a tool
  fails because you have not connected your own account to that system, the
  failed step in the chat carries a **Connect …** link to your connections
  page, and a system you sign in to with your own account (OAuth) now asks you
  to sign in there instead of telling you to paste a token.
- **A shared agent's tool calls record who was driving and whose account
  signed in.** The `mcp.tool_call` and `mcp.passthrough_call` audit rows of
  an agent someone else is chatting with now carry `driven_by`; the
  `mcp.passthrough_call` row also carries `signed_in_as` when the call went
  out under that person's own account rather than the owner's.
- **Someone using an agent shared with them spends their own tool rate
  limit.** A tool's per-minute cap used to be counted against the agent's
  owner, so everyone using a shared agent shared one budget; it now counts
  against the person driving the conversation.
