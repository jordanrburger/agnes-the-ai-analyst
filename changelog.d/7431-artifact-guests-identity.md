### Added
- **Guest sign-in for artifacts, behind a switch that is off by default.** With `artifact_guests` on, a person
  outside the organization who was invited to one artifact signs in on the reader host at `/p/{share}/guest`
  with a six-digit code or a one-time link sent to that email, and gets a separate guest session for that
  artifact only, never an Agnes account. The answer is the same whether or not an address was invited, a code
  works once, for 15 minutes and for five attempts, and a member's own sign-in always wins. The kill switch
  `artifact_guests_enabled` ends every guest session and unused code at once and they stay ended when it is
  turned on again; an Admin can also end every guest session at once
  (`POST /api/admin/artifact-guests/end-sessions`, whatever the switches say) and replace the sign-in key
  (`POST /api/admin/artifact-guests/challenge-key/rotate`, which also ends every guest session). Reading, commenting and inviting guests come in later releases behind the same switch.
  Postgres only.
