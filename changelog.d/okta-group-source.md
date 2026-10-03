### Added
- **Groups from Okta.** An admin can connect Okta as a group source: Agnes reads each user's Okta groups with a
  service app every 15 minutes and mirrors them as read-only groups, without changing how people sign in. Set it up
  in the Group sources panel on the server configuration page or with `agnes admin group-source okta`; the signing
  key is generated in Agnes and only its public part leaves. Turning the source off removes every membership it
  wrote; while it is off, the panel and `status` show any Okta memberships that remain and how many accounts are not
  eligible. The generic server configuration editor cannot change the source. Requires the Postgres app-state
  backend. See `docs/auth-group-sources.md`.

### Fixed
- **Refreshing groups no longer works for accounts that do not sign in with Google.** `POST /auth/refresh-groups`
  answered with Workspace groups for any account whose email exists in Workspace, including a password account; it
  now answers `409 not_google_account` on the Postgres backend.

### Internal
- The group refresh engine takes a source, so Google and Okta share scheduling, the cross-replica claim and
  audit-on-change, each with its own background pool so one source's outage cannot delay another. Google behavior is
  unchanged.
