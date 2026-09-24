### Fixed
- **The CLI no longer sends one instance's saved sign-in to another instance.**
  Pointing `AGNES_SERVER` at a different server than the one `agnes auth login`
  saved used to send the saved token to that server. The CLI now withholds it,
  warns once, and uses `AGNES_TOKEN` if set, otherwise it acts signed out.
  Setting `AGNES_SERVER` and `AGNES_TOKEN` together (headless / CI) is
  unchanged. To work with several instances, give each its own
  `AGNES_CONFIG_DIR`; see `docs/cli-multiple-instances.md`.
