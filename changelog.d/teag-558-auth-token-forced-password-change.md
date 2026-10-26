### Fixed
- **`POST /auth/token` now refuses an admin-set password until the user chooses their own.**
  It answers `403 password_change_required`, like `/auth/password/login`, instead of issuing a
  session that could mint a long-lived personal access token. `agnes auth login --password`
  explains that the user has to sign in once in the browser to set a new password.
