### Added
- **Agnes for macOS gains a real chat screen.** A conversation list from
  `agnes chat sessions --json`, an agent picker from `agnes agent list --json`,
  a streamed transcript with tool activity and follow-up suggestion chips, Stop,
  file upload, and resume of any conversation that has an agent. It drives one
  `agnes chat --jsonl` process per conversation — the CLI stays the only
  credential boundary and the only protocol authority; the app never calls REST
  and never reads the token. Protocol reference: `docs/cli-chat-jsonl.md`.
  Uncertainty is surfaced, not hidden: when a turn ends without the CLI being
  able to assert the server stopped executing, the conversation shows a banner
  offering a best-effort cancel, a fresh conversation, a history refresh, or an
  explicit "I checked on the web, continue", and sending stays disabled until
  one is chosen. Quitting cancels an in-flight turn and waits for the child to
  exit rather than killing it. The one-shot screen is unchanged and is now
  called "One-shot runs".
- **"Continue anyway" reconnects the conversation before Send comes back.**
  After a turn ends uncertain the CLI keeps refusing new messages in that
  process, so continuing now resumes the same conversation on a fresh `agnes
  chat --jsonl` process (your unsent draft is kept) and only then re-enables
  Send; if the reconnect fails, the uncertainty banner stays.
