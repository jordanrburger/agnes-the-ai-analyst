### Fixed
- **The CLI installs and updates on Intel Macs again.** The newest
  `cryptography` ships no Intel macOS build, so installing or updating the CLI
  tried to compile it and failed. `agnes self-upgrade`, `agnes update`,
  `install.sh` and the setup prompt now use the newest `cryptography` that has
  a ready-built Intel macOS wheel (48.0.1 today), and the CLI package caps it
  there on Intel Macs too, so an update started by an older CLI works as well.
- **A failed CLI update no longer leaves you without `agnes` while claiming a
  rollback.** When `uv tool install --force` fails after removing the CLI,
  self-upgrade now reinstalls the previous version and, when it knows which
  version that was, checks that it runs. `agnes update` reports what really happened (still installed, rolled
  back to a version, or the command that restores the CLI) instead of
  "install failed; rolled back to current".
