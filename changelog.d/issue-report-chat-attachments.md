### Added
- **The chat agent can attach a screenshot or file to the problem it reports.**
  `report_issue` takes `screenshot_file` and `issue_comment` takes
  `attachment_file`: a file in the conversation's workspace, such as a
  screenshot the user pasted (`uploads/<name>`) or a chart the agent made
  (`outputs/<name>`). The server reads the file from the caller's own
  conversation, so the image never passes through the model; a JPEG, WebP or
  GIF screenshot is stored as a PNG of at most 3 MiB. `POST /api/issues` and
  `POST /api/issues/{id}/comments` accept the same fields, and refuse them
  outside a chat (`400 not_in_a_chat`) or for a file the conversation does not
  hold (`404 chat_file_not_found`).
