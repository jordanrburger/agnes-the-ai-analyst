### Changed
- Team channels open faster: the channel, its members, topics and the selected topic's messages load in parallel instead of one after another, a topic deep link no longer fetches the topic twice, and the navigation shows Agents, Channels and Chats as each arrives, with placeholder rows so nothing jumps.
- The channel message box now matches the private chat box: a round arrow Send button inside the box, Enter sends and Shift+Enter starts a new line, and the @ menu lists each agent or person with an avatar, name, handle and an Agent or Person label.
- New messages in a channel are marked by a faint tint that fades out after about three seconds; the New since divider stays.

### Fixed
- `GET /api/v1/agents?runnable=true` and `GET /api/v1/chat-channels/{id}` no longer repeat per-agent and per-check queries, which made the chat page and channel opens slow on instances with many agents or members.
