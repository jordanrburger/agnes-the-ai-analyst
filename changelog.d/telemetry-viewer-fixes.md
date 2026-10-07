### Fixed

- The token totals in the transcript viewer's header of a merged session (uploaded transcript + telemetry) now include the calls only telemetry recorded, such as subagent model calls, matching the Sessions list. The transcript itself and its download are still the uploaded file.
- A Codex tool call received over telemetry whose arguments are plain text (the `exec` tool's code) shows them as `arguments` in the transcript instead of an empty input, as the uploaded rollout already did.
