### Added
- **Change an account's email and merge a duplicate account, behind a rollout
  switch.** With the `account_email_change_and_merge` switch on (off by
  default, Postgres instances), an admin can change a person's email with
  `agnes admin change-email` (everything stored under the old address follows,
  `--relink` for an identity provider that created a new user) and fold a
  duplicate account into the original with `agnes admin merge-accounts`
  (dry run first; a merge cannot be undone). An account signed in through
  single sign-on now follows the email its identity provider asserts, and the
  audit log records the cases where it keeps its email and why. The admin
  guide has the runbook.
