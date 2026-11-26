### Changed
- **On the Copilot engine an approval request in chat no longer expires.** The
  reply ends at the request, the conversation shows it needs you, and the card
  stays answerable after a reload, a sandbox restart or a deploy, for days if
  need be; approving it later runs the action with its original arguments and
  the agent continues in a new reply. Sending a new message instead counts as
  not answering: the action is not done and the agent asks again at the end of
  its reply if it is still needed. The Claude engine keeps
  `chat.approval_timeout_seconds`. See
  [Chats](/documentation/chats).
