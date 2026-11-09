### Added
- **Session analysis can use how a run really ended.** With the
  `session_analysis_run_end` switch on (off by default), a conversation's panel
  shows **How the run ended**, and a run the platform recorded as stopped counts
  as a technical failure instead of taking the model's opinion. It costs no AI
  call and changes no prompt. Conversations already analysed keep their verdict
  until they are analysed again. See `docs/session-analysis.md`.
