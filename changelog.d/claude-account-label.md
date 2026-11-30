### Added
- **Claude Code sessions are labelled by the Claude account they ran under.** Telemetry now keeps the
  organization a session was signed in to, and the session is labelled `enterprise_org` (the
  organization listed in the new `session_telemetry.enterprise_organization_ids` setting),
  `other_account` or `no_account` (an API key, Bedrock or Vertex). The label is the `claude_account`
  column of `agnes_sessions`, and the Activity center shows a **Claude account** split of your sessions.
  Sessions from before this release stay unlabelled until they are projected again; see
  [session telemetry](/documentation/session-telemetry).
