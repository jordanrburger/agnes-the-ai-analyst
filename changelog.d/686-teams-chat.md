### Added
- **You can chat with Agnes in Microsoft Teams.** Behind the `teams_bot`
  switch, a person who has linked their Teams account writes to the bot in
  their 1:1 chat and gets Agnes's answer there, the way a Slack direct
  message works: the same chat access rules and message limits apply, long
  answers arrive in several messages, tables and charts arrive as text, and
  Teams shows the typing indicator while Agnes works. Send `new` to start a fresh conversation. When a tool
  needs an approval or a question needs an answer, the bot sends a link to
  continue the chat on the web. Teams chats keep the person's own source
  access, like a Slack direct message. Guide: `/documentation/admin-teams`.

### Internal
- A reply origin on a forwarded chat message (`reply_origin`, registered in
  `app/chat/reply_origins.py`) lets the gateway that owns a session build the
  reply sink for a surface without a dedicated field; Teams is the first.
