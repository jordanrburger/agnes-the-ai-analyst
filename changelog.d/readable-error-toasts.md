### Fixed
- **Error toasts on React pages say what went wrong in plain words.** A failed save, delete or
  load used to put the raw API detail into the toast, so a validation error read as a JSON list
  and a server error as `HTTP 500`. About a hundred toasts across the admin, agents, issues,
  memory, metrics and catalog pages now show the same readable message with a next step as the
  rest of the app, and a lint rule keeps new toasts from showing the raw text.
