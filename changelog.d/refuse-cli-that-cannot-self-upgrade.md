### Fixed

- A CLI older than 1.0.0 never upgraded itself again: it could not compare the build-stamped server version and reported itself as current. The server now refuses `/api/*` calls from such a CLI with `426 Upgrade Required` and a message naming the one-time reinstall command (`curl -fsSL <server>/cli/install.sh | bash`, or the served wheel on Windows). The fix is documented under *Troubleshooting → The CLI is too old to upgrade itself*.
