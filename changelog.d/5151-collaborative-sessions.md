### Added
- **Collaborative Sessions: promote a conversation into a session several people work in, each
  lending their whole harness under their own guard rails.** Behind the new switch
  `collaborative_sessions` (default off, needs `channel_shared_context`):
  `POST /api/v1/collaborative-sessions` turns one of your conversations into a contributed channel
  of kind `collaborative_session` whose main session starts with the transcript, invites people
  (inbox notice and Slack or Telegram, with guard rails drafted from your message), and lends your
  harness under the guard rails you write. Each person who accepts lends everything they can use
  now as one `harness` contribution, resolved live at every use: their signed-in connections with
  every tool (writes included), their data reach, their Store skills, their memory notes, standing
  instructions and Job Description. Before every use of a lent harness a decision function reads
  the lender's guard rails and answers allow, refuse or ask: a refusal is final, an ask reaches the
  lender as a question with a proposed answer (`…/guard-rail-questions`), and their answer is kept
  as a precedent and retried. Every member gets a member session beside the main session, which
  everyone reads and only they write in; their agent carries what they agree on into the main
  session, sessions' agents message each other, and the main session can address requests to a
  member. Leaving stops the harness at once. `agnes collab …` and `agnes channel collab …` on the
  CLI, read tools (`collaborative_sessions_list`, `collaborative_session_get`,
  `collaborative_session_guard_rails_get`, `collaborative_session_questions`) on the main MCP
  server, the user guide page
  *Collaborative Sessions*, migrations `0396_collaborative_sessions`, `0398_member_sessions` and
  `0399_collab_artifact_grants` (one live session per promoted conversation; leaving restores the
  artifact access a member had before), settings `chat_channels.guard_rail_classifier`,
  `guard_rail_classifier_url` and the vault row `guard_rail_classifier_key`. Postgres only.
