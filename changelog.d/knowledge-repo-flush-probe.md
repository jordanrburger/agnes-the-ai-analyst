### Fixed
- **A push of more than 1 MiB to a Personal Knowledge Repository no longer fails with `HTTP 400`.**
  Before such a push git sends a 4-byte probe, and Agnes refused it as a malformed push. Agnes now
  answers the probe the way `git http-backend` does, on the git URL and on the sandbox route, so a
  vault no longer needs `git config http.postBuffer` raised. The probe needs the same credential as
  a push, records nothing and takes no writer lease; the push that follows meets every check.
