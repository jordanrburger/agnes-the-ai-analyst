### Changed
- **BREAKING** the browser sign-in of `agnes auth login` is now bound to the CLI that started it
  (PKCE S256) and to the server it was started for. The sign-in page of an older CLI, which sends no
  challenge, no longer offers Authorize and asks the user to run `agnes self-upgrade` and sign in
  again; `POST /cli/auth/start` without a valid `code_challenge` answers `400`. Setup codes
  (`agnes onboard --setup-code`) are unchanged.
- `agnes auth status --json` gains `server`: the server the active profile signs in to, or `null`
  when none is configured.
- `agnes auth login --server` accepts only `https` addresses (`http` only for `localhost`,
  `127.0.0.1` and `[::1]`) without credentials, query or fragment.
- A CLI that ships inside an app bundle is never upgraded by `agnes self-upgrade` or `agnes update`;
  both report the step as skipped (`reason: app_bundle`) and tell the user to update the app.
- The loopback sign-in callback is checked before the code is exchanged: a wrong `state` or a
  duplicated parameter is ignored and the CLI keeps waiting, and a callback whose `iss` does not name
  the server the sign-in started for is refused. The code exchange is sent without any stored or
  environment token and does not follow redirects.
