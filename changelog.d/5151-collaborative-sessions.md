### Added
- **Collaborative Sessions: promote a conversation into a session several people work in, each
  lending their whole harness under their own guard rails.** Behind the new switch
  `collaborative_sessions` (default off, needs `channel_shared_context`):
  `POST /api/v1/collaborative-sessions` turns one of your conversations into a contributed channel
  of kind `collaborative_session` whose main session starts with the transcript, invites people
  (inbox notice and Slack or Telegram), and lends your harness under the guard rails you write.
  Each person who accepts (`…/invitations/{id}/accept`, with their guard rails and consent) lends
  everything they can use now as one `harness` contribution, resolved live at every use: their
  signed-in connections, their data reach, their Store skills, their memory notes, standing
  instructions and Job Description, each read by the agent through `channel_context_read` with
  `item=`; they get their own member session beside the main session, which everyone reads and
  only they write in. Leaving stops the harness at once. `agnes collab …` on the CLI, the user guide
  page *Collaborative Sessions*, migration `0396_collaborative_sessions`. Postgres only.
