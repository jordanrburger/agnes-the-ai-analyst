### Added
- **Agent-led units.** An agent can lead a unit whose members are the agents
  under it, shown in Units, the unit tree and the agent's Place section with an
  Agent-led mark, the lead agent when you may see it and the person who answers for it, and counted
  in its parent unit's agents, never its people. Set from chat or the Place
  section as the Settings Change `leads_unit`, with Undo; the lead is told when
  an agent joins. An agent leads a unit only when the directory places its
  owner in one, and never under a unit of the same name; an admin may make any
  agent lead one. Behind the `people` switch. Guide: [People](/documentation/people).
- **Capabilities.** A person or an agent's owner declares what they can be asked
  for (`agnes capabilities`, `/api/directory/me/capabilities`, MCP
  `capabilities_list`, `capability_declare`); the people who received their work
  confirm it from the Inbox ("Did ‹name› help you?", `capability_confirm`), from
  records Agnes already keeps and never from a conversation's text; Agnes
  proposes Capabilities from confirmed work grouped by Conversation Topic and
  marks unconfirmed ones stale. "Who can help with…" (`agnes directory
  capabilities`, MCP `find_capability`) and People search rank confirmed
  Capabilities first, and a Help Record can say which Capability it was about.
  New settings `capabilities.propose_after` and `capabilities.stale_after_days`.
  Behind the `capabilities` switch, which needs `people`. Guide: [People](/documentation/people).
