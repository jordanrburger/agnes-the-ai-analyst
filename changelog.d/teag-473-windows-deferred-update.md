### Fixed
- **A Windows self-update no longer leaves the CLI uninstalled while a Claude session is open.** The deferred
  update used to force `uv tool install --force` over the tool venv after five minutes of waiting, even while a
  running `agnes mcp` server still held it, which half-deleted the venv and broke every `agnes` command with
  `ModuleNotFoundError: No module named 'cli'`. It now first moves the whole venv aside, which Windows refuses
  while any file in it is in use. If the move fails, the venv is left alone, the downloaded update is kept and the
  outcome is recorded as `deferred`, so the next session tries again. If the install or its check fails after the
  move, the previous venv is moved back; if even that fails, the recorded reason says the CLI needs a reinstall
  and gives the command.

### Internal
- A `windows-latest` workflow runs the deferred update against a venv held open by a running process, checking
  that the update defers without touching the venv and installs once the process exits.
