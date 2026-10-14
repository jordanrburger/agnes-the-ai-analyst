### Fixed
- **Analyst (Claude Code) sessions are analysed again.** The analyst
  session-analysis pass used to stop after 50 files per run. Files that cost
  nothing to read also counted toward that limit: empty transcripts, exported
  chat sessions, and sessions already analysed at the current prompt version.
  On an instance with a large upload backlog, every run spent the whole
  allowance on those files and never reached a real session. That also meant
  corporate memory never received knowledge signals from Claude Code work.
  Such files are now recorded as processed without using up the allowance, so
  the limit applies only to sessions sent to the model.
