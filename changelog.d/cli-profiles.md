### Added
- **One `agnes` CLI, several instances.** Named CLI profiles (`agnes --profile <name> …`,
  `agnes profile list|show|remove`, `AGNES_PROFILE`) keep a sign-in, workspace, hooks, MCP server and
  marketplace per instance side by side. Existing setups are the `default` profile and change nothing;
  a workspace stays bound to the profile it was initialised with and refuses commands from another.
  `curl … /cli/install.sh | AGNES_PROFILE=<name> bash` installs straight into a profile. See
  `docs/cli-multiple-instances.md`.
