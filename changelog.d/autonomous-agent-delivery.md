### Added
- **An agent that works on its own can now tell its owner in Slack.** With the new `autonomous_agent` switch on, a message that an unattended run (schedule, trigger, delegation) posts with `post_to_conversation` also sends its owner one Slack direct message per run and conversation, carrying only the conversation title and a link. A failed send is retried once, then a note appears in the conversation; with Slack not set up or not linked, the note says the person is notified in Agnes only. The message itself always stays in Agnes. In the worst case a crash or a lost Slack answer delivers two direct messages for one post.
- **`post_to_conversation` and `POST /api/v1/agent-posts` take `sources`.** The references behind a message are stored under its text as a Sources list.

### Internal
- New `agent-notify-sweep` worker job, `agent_notify_outbox` table (Postgres only, claim tokens) and a Slack sender that checks Slack's answer and turns link previews off.
