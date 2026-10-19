### Added
- The browser sign-in page and `POST /cli/auth/start` accept `redirect=ios` instead of `port` and hand the sign-in code to the Agnes iPhone app through its registered URL scheme; exactly one of `port` or `redirect` is required.
- `POST /cli/auth/exchange` returns `token_id`, so a client can revoke its own token with `DELETE /auth/tokens/{token_id}`.
