### Fixed

- **Codex on Windows runs sandboxed commands again in an Agnes workspace.** On a
  Windows account without administrator rights, the network proxy in the
  CLI-access block made Codex refuse every sandboxed command, even reading a
  file. On Windows the block is now the writable roots only, with no
  `[features.network_proxy]` and no `network_access`, so an `agnes` command
  from a Codex session there asks for approval, and `agnes doctor` and
  `agnes global status` report `cli_access` as `degraded` with that hint.
  `agnes update` takes back the proxy and `network_access` values an earlier
  version wrote. Agnes does not set `windows.sandbox`. See `docs/clients.md`.
