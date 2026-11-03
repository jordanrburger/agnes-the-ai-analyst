### Added
- **Contributed channels and Collaborative Sessions, behind the switch `channel_shared_context`
  (default off, Postgres only).** A contributed channel lets every member bring their own tables,
  data packages, collections, read-only connection tools, skills, uploads, notes and instructions
  for the channel's agent; each runs as the member who brought it and is checked again at every
  use. A Collaborative Session is a contributed channel made by promoting a conversation
  (`POST /api/v1/collaborative-sessions`, `agnes collab promote`): invited people accept, lend
  what they pick of their harness (signed-in connections with their read-only tools, data reach,
  Store skills) under guard rails they write, and get a member session
  beside the main session. Before every use of a lent harness a decision function reads the
  lender's guard rails and answers allow, refuse or ask the lender, on the instance's own model
  (`chat_channels.guard_rail_classifier_model`), and exact repeats are decided from earlier answers.
  Member sessions are private to their member: they summarise what changed in the main session,
  carry agreed text into it, exchange messages and receive requests; the session can share one artifact. Leaving stops the harness at
  once. Surfaces: `agnes collab`, `agnes channel context|collab`, the read-only
  `collaborative_session*` MCP tools, the user guide pages, and in the chat: Make collaborative and
  Collaborative Sessions in the ⋯ menu, the invitation with what you lend and your guard rails, the
  main session and member sessions beside each other, and Uses of what you lend. A lender picks what
  they lend (connections, data, skills; never memory notes, standing instructions or the Personal
  Knowledge Repository, and no channel accepts a memory note captured from the repository), fixed
  rules refuse any change and any deleting, granting, sending or administering tool before the judge, and when the judge cannot
  answer only a read inside the picked scope goes ahead. A person's guard rails start from their
  Sharing Rules where they set any, and they narrow them from there. Migration `0468_channel_shared_context`.
