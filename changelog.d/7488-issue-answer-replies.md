### Added
- **The reporter decides after an automated answer.** With the `issue_answer_first` switch on, a reporter's thanks
  resolves a report waiting on them after a `solved` answer, any other reply sends it to its responder, and seven
  working days of silence resolve it; a later reply reopens it. **Ask for a person** on the report, `agnes issue
  escalate`, the `issue_escalate` MCP tool and `POST /api/issues/{id}/escalate` send a held report to its responder at
  once. A connector can pass its own reading of a reply as `verdict` on `POST /api/issue-connector/v1/comments`, and
  admins can change the thanks list with `issue_answer_first.thanks_phrases` (#7488).
