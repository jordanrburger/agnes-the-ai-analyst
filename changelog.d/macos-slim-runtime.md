### Changed
- **The macOS app downloads are about 45% smaller.** The Apple Silicon and Intel
  packages shrink from roughly 183 MB and 191 MB to roughly 102 MB and 103 MB,
  because the CLI inside the app now carries only what the app's own commands
  need. The built-in CLI runs the app's commands (sign-in, library, chats,
  agents, artifacts, channels, inbox, search); another command such as
  `agnes query` or `agnes pull` answers `command_unavailable_in_app` and points
  to installing the full CLI from the How it works page. A CLI installed in your
  terminal is unaffected.

### Internal
- The bundled CLI runtime is built from `uv export --locked --prune` for
  `duckdb`, `pyarrow`, `numpy`, `pillow`, `anthropic` and `openai` with a pinned
  `uv`, the Agnes wheel is installed `--no-deps`, and
  `clients/macos/scripts/check_closure.py` verifies per architecture that no
  retained distribution needs an excluded one. The runtime marker gains
  `"edition": "app"`, and `smoke-cli.sh` now runs signed-out, unreachable-server
  and unavailable-command scenarios on each packaged variant.
