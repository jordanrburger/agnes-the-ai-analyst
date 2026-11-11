### Fixed
- **Listing users is fast on instances with many accounts.** `agnes admin
  list-users`, the People page and the setup health check no longer time out
  with around a thousand accounts: `GET /api/users` reads every listed user's
  group memberships in one query instead of several queries per user, and
  reads the Google group configuration once per request. The response is
  unchanged.
