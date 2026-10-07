### Fixed

- The session transcript viewer shows a merged session (uploaded transcript + telemetry) from the merged data, so its header totals include subagent model calls, matching the Sessions list. Downloading still returns the uploaded file.
- A Codex tool call received over telemetry whose arguments are plain text (the `exec` tool's code) shows them as `arguments` in the transcript instead of an empty input, as the uploaded rollout already did.
