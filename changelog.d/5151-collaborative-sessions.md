### Added
- **Contributed channels and Collaborative Sessions, behind the switch `channel_shared_context`
  (default off, Postgres only).** A contributed channel lets every member bring their own tables,
  data packages, collections, read-only connection tools, skills, uploads, notes and instructions
  for the channel's agent; each runs as the member who brought it and is checked again at every
  use. A Collaborative Session is a contributed channel made by promoting a conversation
  (`POST /api/v1/collaborative-sessions`, `agnes collab promote`): invited people accept, lend
  their harness (signed-in connections with their read-only tools, data reach, Store skills,
  memory notes, standing instructions) under guard rails they write, and get a member session
  beside the main session. Before every use of a lent harness a decision function reads the
  lender's guard rails and answers allow, refuse or ask the lender; it fails closed, its model is
  `chat_channels.guard_rail_classifier_model`, and exact repeats are decided from earlier answers.
  Member sessions summarise what changed, carry agreed text into the main session, exchange
  messages and receive requests; the session can share one artifact. Leaving stops the harness at
  once. Surfaces: `agnes collab`, `agnes channel context|collab`, the read-only
  `collaborative_session*` MCP tools and the user guide pages. No web page yet. Migrations
  `0407_channel_contributions` to `0411_collab_artifact_grants`.
