### Added
- **The answer-first connector can answer a held report.** With the `issue_answer_first` switch on, the connector
  reads an `answer.requested` event and answers once through `POST /api/issue-connector/v1/answer` with a verdict:
  `solved` posts the answer and moves the report to waiting on its reporter, who is told; `escalate` sends the report
  on to its responder. The answer shows as "Automated answer via <connector>" on the report, in the admin drawer and
  in `agnes issue show`, and reaches the support tracker as a staff reply once the report is filed there (#7488).
