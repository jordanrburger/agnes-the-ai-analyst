### Changed
- **A chat session's memory now comes from one selection with one budget.**
  The organisation's items, the person's own notes and the agent's notes share
  15,000 tokens (40% / 40% / 20%), and room one part leaves unused goes to the
  others. A conversation with no notes can now carry up to 15,000 tokens of
  organisation knowledge, up from 6,000; `GET /api/memory/bundle` and
  `agnes pull` get the whole budget. The four new `memory:` keys
  (`rules_budget_tokens`, `rules_share_organisation`, `rules_share_personal`,
  `rules_share_agent`) are editable in `/admin/server-config` and apply to the
  next session without a restart. Both chat providers ship the same memory
  files from the same selection.
- **Your notes now reach agents you own**, read-only, in conversations that are
  yours alone. Someone else's agent never receives them.
- **Personal notes reach only Private Conversations**: a web chat, a Slack
  direct message or a call with your own key, with nobody else reading.
  Scheduled runs, conversations started through an agent's key, shared or
  co-driven conversations and channel threads no longer receive them, and
  neither does a conversation one agent delegated to another unless every
  conversation above it is private to you on your own agents.
- **On the embedded engine, an agent's notes no longer reach channel seats or
  action-mode runs**, matching what the docker runtime already did.
- **A note's date is the date its fact was stated or observed**, not the date
  it was saved, and an agent's notes now show their id and date in the same
  `- [id] (YYYY-MM-DD) text` form as personal notes.
