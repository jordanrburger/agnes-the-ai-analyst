### Added
- **Admins can tell who sent unassigned telemetry sessions.** Behind the
  `telemetry_identity_hints` switch (off by default), a client identity seen
  through a shared telemetry token keeps the latest `user.email` and
  `agnes.user` its sessions sent that matched no account, and
  `agnes admin telemetry identities` shows them as a hint for `assign`. A hint
  never attributes a session. `agnes admin telemetry claims <identity-id>`
  shows what the identity's telemetry from the last 7 days sent.
- **Telemetry sessions name their client identity.** Admin session rows and
  transcripts carry `identity_id` and `identity_kind`, and
  `agnes admin sessions list --identity <identity-id>` lists one identity's
  sessions.
