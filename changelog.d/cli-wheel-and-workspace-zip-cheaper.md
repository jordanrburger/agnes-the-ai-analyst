### Changed

- `GET /cli/download` and `GET /cli/wheel/{name}` stream the CLI wheel in 1 MiB pieces instead of 64 KiB, so a download costs the server a quarter of the CPU and sixteen times fewer event-loop turns. `GET /api/initial-workspace.zip` no longer compresses the whole template tree on every request: the tree is zipped once per content fingerprint and only `CLAUDE.md` (the per-user admin overlay or the clone's own file) is added per request.
