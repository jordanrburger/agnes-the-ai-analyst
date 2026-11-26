### Fixed
- **Uploaded Claude Code sessions are analysed several at a time.** Session analysis now runs the analyst corpus (uploaded and imported transcripts) through `session_analysis.max_concurrent` parallel calls, as it already did for web chats, inside the same per-tick time budget. A backlog of uploaded history, which drained at about eight sessions per tick, now drains several times faster.
