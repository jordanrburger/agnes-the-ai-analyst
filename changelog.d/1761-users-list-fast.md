### Fixed
- **Listing users is fast on instances with many accounts.** `GET /api/users`,
  which serves the People page, `agnes admin list-users` and the setup health
  check, reads every listed user's group memberships in one query instead of
  several queries per user, and reads the Google group configuration once per
  request. The response is unchanged.
