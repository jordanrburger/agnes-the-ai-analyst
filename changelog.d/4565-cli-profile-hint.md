### Changed
- **`agnes auth login --server <url>` no longer silently re-points a CLI
  profile that already signs in to another instance.** On a terminal it asks
  whether to sign in to a new profile named after the server, replace, or
  cancel; without a terminal it stops and prints the `agnes --profile <name>
  auth login` command. `--replace` keeps the old re-pointing behaviour.
  `agnes whoami`, `agnes auth status` and `agnes status` now always name the
  active profile, and the How it works and `/setup` pages and the installer's hint show the
  `AGNES_PROFILE=<name>` install command with a name taken from the
  instance's host (#4565).
