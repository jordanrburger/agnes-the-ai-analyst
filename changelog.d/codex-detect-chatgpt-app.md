### Fixed

- On macOS, the CLI now finds Codex when it comes only with the ChatGPT app (`/Applications/ChatGPT.app` or `~/Applications/ChatGPT.app`) and is not on `PATH`. `agnes telemetry enable`, `agnes global enable`, `agnes update` and their `status` commands used to report such a Codex as not installed.
