### Added
- **Session analysis shows how a run really ended.** A conversation's panel shows
  **How the run ended**, from its latest agent run: end reason, status, trigger,
  compactions and stop reason. With the `session_analysis_run_end` switch on (off
  by default), a run the platform recorded as stopped also counts as a technical
  failure instead of taking the model's opinion, which can turn a success into a
  failure. It costs no AI call and changes no prompt, and conversations already
  analysed keep their verdict until they are analysed again. See
  `docs/session-analysis.md`.
