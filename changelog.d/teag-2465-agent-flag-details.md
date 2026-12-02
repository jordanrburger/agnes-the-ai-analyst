### Changed
- **A flagged finding now reads like the month-end task it is.** On Home, Waiting
  on you names the agent that found it, marks a flag that blocks the close, shows
  the first document with "+1" for each more, the check and the amounts
  (+Kč49,220 / −Kč25,300, never added up), and its button is the flag's own
  action, such as Open entries. In the Inbox the row shows the documents and the
  check, and the pane adds every document with its amount, the report's readable
  name and the action. An agent sends these with new optional fields on
  `flag_raise` and `POST /api/v1/agent-flags`: `documents`, `amounts`,
  `report_label`, `check`, `period`, `blocks_close` and `action`. See
  [Findings and actions an agent flags for you](/documentation/agent-flags).
