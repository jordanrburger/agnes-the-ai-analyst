### Fixed
- **A refused browser sign-in no longer tells you to retry the address that just failed.** When
  the server does not identify itself in the sign-in callback of `agnes auth login` or
  `agnes onboard`, the message now says the server is older than the CLI or is not an Agnes
  server and points at its administrator or the manual token fallback, instead of
  `sign in with --server` the same address. The manual fallback now names the server you signed
  in to, including in `agnes onboard --server-url`, and gives `agnes auth import-token --server`.
