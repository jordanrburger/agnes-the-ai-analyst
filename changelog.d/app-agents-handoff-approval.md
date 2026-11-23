### Added
- **Approve agent handoffs once for an app's agents.** When an app's reading is
  limited to chosen agents, its owner or an admin can switch on **Agents can hand
  questions to each other** under **Only some agents**, or run
  `agnes app agent-access <slug> --approve-handoffs`. A question that one of those
  agents, such as the default agent in a chat, hands to another agent on the list
  then goes through without the approval card each time. It applies only to people
  who can open the app, never widens what an agent can read or write, and is
  recorded in the audit log. See [Data apps](/documentation/data-apps).
