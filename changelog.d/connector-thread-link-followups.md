### Added
- **A report shows the chat thread it is discussed in.** An Issue Connector can send the thread's web address when it files a report or opens a thread (`thread_url`), and the report shows **Discussed in <connector> · Open thread**. When an enabled connector opens threads for reports, the report form says the report is also posted there.

### Changed
- **The support tracker gets the conversation before routing with the filing.** A report held for an automated answer is filed with that answer and the replies written while it was held (`before_routing`), so support sees what happened before the report reached them as its own part of the ticket; the comments the tracker takes this way are not sent again as replies.

### Fixed
- **An answer-first connector can add follow-ups after escalating without a body.** `POST /followups` now accepts a follow-up on any report the connector answered, so later answers in the thread reach the report and the support tracker instead of being refused with `not_answered`.
