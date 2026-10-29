### Added
- **Issue triage now picks a responder for each new report** (behind the
  `issue_triage` switch, off by default), where until now every report went
  to the default responder. One LLM call on the instance's own
  `ai:` key reads the report against the rubric's responder descriptions and
  answers a responder, a confidence and a staff-only reason. A report it is
  less sure of than `issue_triage.confidence_threshold` (default 0.6), or
  that it cannot triage (no AI key, a timeout, an answer outside the rubric),
  goes to the coordinators, with the model's pick, confidence and reason kept
  in the report's assignment history. The model is `issue_triage.model`
  (default `claude-sonnet-5-5`), both in `/admin/server-config`. The
  new-instance doctor warns when most recent reports went to the coordinators
  that way. See `docs/issue-reporting.md`.
