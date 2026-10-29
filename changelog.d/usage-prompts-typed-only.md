### Fixed
- **Prompts count only the messages a person typed.** The prompt count in the
  Activity center (the usage ranking, prompts per session, prompts per day),
  in admin adoption and on a session's detail also counted every tool result,
  command output and message Claude Code, Codex or their apps add on their
  own, so one question in a busy session could show as dozens of prompts.
  Sessions that were only uploaded are recounted on their own after the
  upgrade; sessions that arrived through live telemetry are recounted once an
  admin runs `agnes admin telemetry reprocess`.
