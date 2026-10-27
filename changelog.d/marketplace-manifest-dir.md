### Added
- **A registered marketplace can read its manifest from a folder of its
  repository.** Set `manifest_dir` (`POST`/`PATCH /api/marketplaces`, or
  `agnes admin marketplace set-manifest-dir <slug> <folder>`) and every sync
  reads `<folder>/.claude-plugin/marketplace.json` instead of the root one, with
  plugin sources resolved from that folder as Claude Code resolves them. The
  folder must stay inside the repository; `..`, absolute paths and a symlink out
  of the clone are refused. Behind the `marketplace_manifest_dir` rollout
  switch, off by default; Postgres only. See `docs/marketplace.md`.
