### Fixed
- **The Brain no longer learns from agent text in Claude Code telemetry sessions.**
  Task notifications, messages from other agent sessions, CI-monitor and
  side-session events, compaction summaries and skill bodies arrived as the
  person's own messages, so session analysis and the fast path could turn them
  into company memory. Messages from other sessions are now shown as another
  session's words, the rest is dropped, and system blocks are removed from the
  person's messages. Uploaded transcripts follow the same rules.
