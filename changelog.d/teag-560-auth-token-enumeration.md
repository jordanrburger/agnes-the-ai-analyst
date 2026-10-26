### Fixed
- **`POST /auth/token` no longer tells an anonymous caller whether an address has an account or a password.**
  Every failed credential now answers `401 Invalid email or password`, as `/auth/password/login` does,
  instead of `User not found`, `Invalid password`, `Password required` or the external-authentication
  message. `POST /auth/password/setup` likewise answers `400 Invalid setup token` for an unknown
  address instead of `404 User not found`. `agnes auth login --password` now adds the hint to use the
  browser flow whenever the server answers `Invalid email or password`, since it can no longer tell a passwordless account apart.
