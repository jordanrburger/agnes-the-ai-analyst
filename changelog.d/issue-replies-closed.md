### Added
- **A report the support tracker has closed stops taking replies.** The
  reporter sees "This report is closed. If you still need help, report a new
  problem." in place of the reply box, with a link to the Report a problem
  dialog; the admin's report panel says replies are turned off. Commenting or
  uploading onto such a report answers `409 replies_closed` for the reporter
  and for an admin, through the API, CLI and MCP alike. The support push
  carries a new optional `replies_closed` boolean, applied with `status`
  under the same ordering fence, and clearing a report's external link resets
  it. Issue rows expose it as `external_replies_closed` (migration `0215`).
