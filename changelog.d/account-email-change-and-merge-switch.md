### Added
- **Change an account's email and merge a duplicate account, behind a rollout
  switch.** With the `account_email_change_and_merge` switch on (off by
  default, Postgres instances), an admin can change a person's email with
  `agnes admin change-email` (everything stored under the old address follows,
  `--relink` for an identity provider that created a new user) and fold a
  duplicate account into the original with `agnes admin merge-accounts`
  (dry run first; a merge cannot be undone). After a merge, the duplicate's
  personal access tokens, the tokens of the agents that moved with it and its
  connected MCP clients keep working as the original account, except when
  the duplicate was already deactivated: then its credentials are revoked,
  its group memberships, access grants, connections to outside systems and
  phone PIN stay with it, its phone numbers are released so the person can
  verify them again on the original, and its agents and workflows are
  paused. An account signed in through single sign-on now follows the email
  its identity provider asserts, and the audit log records the cases where it
  keeps its email and why. The admin guide has the runbook.
