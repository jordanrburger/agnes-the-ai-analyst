### Added
- **An answer-first connector can add follow-up answers to a report it answered.** `POST
  /api/issue-connector/v1/followups` stores each like the first answer, as an automated staff comment, and a report
  waiting on its reporter after a solved answer waits seven working days from the follow-up.
