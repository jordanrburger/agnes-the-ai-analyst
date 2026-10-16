### Changed

- The sign-in pages (`/login`, `/login/email`, `/login/password`) and the sign-out confirmation (`/auth/logout`) are now React pages; the offered providers, the `next` redirect, the OAuth callback errors and the instance branding behave as before. The previous pages stay reachable at `/_legacy/login`, `/_legacy/login/email`, `/_legacy/login/password` and `/_legacy/auth/logout`.

### Added

- `GET /api/auth/login-options` — a public endpoint that tells the signed-out sign-in pages which providers to offer, the instance branding and the message for an OAuth callback error. It returns nothing sensitive and keeps `next` only when it is a same-site path.
