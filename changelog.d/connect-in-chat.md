### Added
- **Agents offer to add a missing connection right in the chat.** When a task needs a service, the agent
  shows a card: "Connect Gmail" signs you in and brings you back to the conversation, and the agent uses it
  at once (with an Undo). A service an admin limited to other groups gets "Ask an admin for access": one
  click puts the request in every admin's Inbox, where they approve or decline it inline, and you get a
  notice when they decide. A service nobody registered says only an admin can add it, with a link to MCP
  sources for an admin. Behind the `agent_chat_setup` switch.
