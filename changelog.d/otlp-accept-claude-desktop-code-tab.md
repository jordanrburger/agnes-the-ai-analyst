### Fixed

- Session telemetry from Claude Code in the Claude desktop app's Code tab now arrives. The desktop app reports itself as `service.name=claude-code-desktop`, which the OTLP intake did not recognise, so every Code tab session was accepted and then silently dropped; only the terminal CLI's sessions showed up.
