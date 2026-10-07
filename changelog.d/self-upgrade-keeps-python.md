### Fixed

- `agnes self-upgrade` (and the background `agnes update` that runs it) now reinstalls the CLI on the same Python it runs on. It used to let uv pick an interpreter again from `PATH`, so an update started from a client hook — whose `PATH` puts the system Python first — could move the CLI to another Python, and with an older uv onto the macOS system Python 3.9, where it no longer starts. The rollback after a failed update keeps the same interpreter too.
