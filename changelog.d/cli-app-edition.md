### Added

- The CLI bundled in the Agnes app for macOS can now be a slimmed-down app edition (its bundle marker says `"edition": "app"`). A command outside the app's built-in set, such as `agnes query`, fails at once with `command_unavailable_in_app` and a pointer to installing the full CLI, instead of a Python traceback. `agnes --help` says which edition it is.

### Changed

- `agnes search` in the app edition reports the connection error when the server is unreachable instead of falling back to a local index, which the app edition does not contain.
- Starting the CLI no longer imports DuckDB, PyArrow, NumPy, Pillow, Anthropic or OpenAI; they load only when a command that needs them runs.
