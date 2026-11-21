### Changed
- **A new chat no longer opens with a "Some tools are unavailable" warning.**
  The general chat, and any agent that uses every connection, now start
  clean. When a request needs a service you have not connected, the reply
  shows a Connect card for it; once you have connected, send the message
  again. The
  chat box's + menu has a **Connections** entry that lists which services
  the general chat can use for you. An agent that works with connections its
  owner picked still shows one quiet line when one of them does not work for
  you, naming the service ("Slack isn't connected yet · Connect"); Connect
  signs you in and brings you back to the conversation. Dismissing that line
  now holds for the agent until something else stops working, instead of for
  one conversation. Tools that
  change data your groups may not change are no longer part of the warning.
  The agent explains them in one sentence when a request needs one and
  offers a draft instead. A connection that signs in with the agent owner's
  account is no longer reported as yours to connect when the owner's account
  is missing (new reason `owner_credential_missing`). The run-start tool snapshot gains `tools_scope`
  (`all` or `selected`).

### Internal
- The run-start tool notes in an agent's instructions are grouped by
  connection and reason, instead of one line per tool, so an agent that
  reaches many connections gets a much shorter prompt.
