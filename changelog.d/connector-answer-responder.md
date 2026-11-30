### Added
- **An answer-first connector can name the team a report goes to.** `POST
  /api/issue-connector/v1/answer` now answers with `responder`, the responder
  an `escalate` routed the report to (null with `solved`), and
  `answer.requested` carries `routes_to`, where an escalation would go if it
  were sent now. A resolve's `by` gains `reporter`, true when whoever resolved
  the report filed it. All three are new fields; nothing existing changes.
