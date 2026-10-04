### Fixed

- **BREAKING** A CLI older than 1.0.0 never upgraded itself again: it could not compare the build-stamped server version and reported itself as current. The server now refuses `/api/*` calls from such a CLI with `426 Upgrade Required`, so commands like `agnes query` on a pre-1.0 CLI stop working until it is reinstalled once. The message names the repair: `curl -fsSL <server>/cli/install.sh | bash`, or the guided setup on Windows. The fix is documented under *Troubleshooting → The CLI is too old to upgrade itself*.
