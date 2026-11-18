### Added
- **Assign a telemetry identity from Telemetry health.** Each identity under
  Sessions without an account gets an Assign action and, from its identity
  hint, a suggested account (the same e-mail, a contractor `c_` address, or a
  matching name at lower confidence); a suggestion is never applied on its
  own. Admins get one Inbox update when identities newly need an account.
  Behind the `telemetry_identity_assign` switch, default off. See
  [Sending your Claude Code and Codex sessions](/documentation/session-telemetry).
