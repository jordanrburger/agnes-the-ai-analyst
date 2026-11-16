### Added
- **Triaged reports can wait for an automated answer.** With the `issue_answer_first` switch on, Issue Connectors and
  triage on, and one connector set to answer first (`agnes admin issue connector update <name> --answers-first`), a
  triaged report is held before it reaches its responder: no Needs you item, no admin queue item, no send to the
  support tracker. With no answer within the connector's `--answer-timeout` (default 15 minutes), or when a person
  acts on the report, it is routed as before. A rubric responder marked `"sensitive": true` gets its reports at once
  (#7488).
