### Fixed
- **The card for an agent you just created from a chat opens its conversation.**
  The agents page now checks its list again before calling a newly made agent
  unknown, so an admin is no longer sent to the admin agents page and nobody
  sees "We couldn't open that agent".
- **A new agent greets you in your language.** Its opening question about what
  to check with you before acting, its choices and the answer a click sends
  follow the language you use, instead of always English.
- **A handoff started from an ordinary chat says where to allow it.** When the
  card and the result go to your conversation with the handing agent rather than
  the chat you asked in, the agent now tells you so, with a link to that
  conversation.
- **The default assistant appears under the instance's name** in handoff cards
  and chain lines, instead of "Default".
