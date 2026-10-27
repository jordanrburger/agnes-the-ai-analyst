### Changed
- **`agnes global enable` and `agnes global status` now name the workspace folder the global layer
  reads from.** With a workspace already set up, `agnes global enable` says that the folder stays
  as it is, that other folders read its local data unless they are a workspace themselves, and
  that only sessions run in it or in its git worktrees are uploaded. `agnes global status` has a
  `workspace` row with its path, and marks it `drifted` once the folder has been moved or deleted,
  together with the fix, `agnes init --force --server-url <your server>` in its current folder,
  printed with the server filled in. Before, a moved workspace left the data tools in other
  folders finding nothing, with no warning.

### Fixed
- **The advice for a moved or copied workspace now works.** The hint for a workspace whose profile
  marker this machine did not create, and the user guide's "Moved a workspace folder?" entry, said
  to run `agnes init` there, which refuses a folder that still carries its finished setup and needs
  `--server-url`. They now give `agnes init --force --server-url` with the server of the profile
  saved on this machine, never the one written in the folder.
