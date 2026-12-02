### Changed
- **Changing an account's email and merging duplicate accounts no longer need a switch.** `POST /api/users/{user_id}/email`,
  `POST /api/users/{user_id}/merge`, `agnes admin change-email` and `agnes admin merge-accounts` work on every Postgres
  instance for a super admin. Following the email an identity provider asserts at SSO sign-in is on by default and has
  its own emergency off switch, `sso_email_follow`. The `account_email_change_and_merge` setting is gone; a value left
  in `instance.yaml` is ignored.
