### Fixed
- **An admin can query the table made from a CSV or Excel file they uploaded, in the web
  chat, over MCP and with `agnes query`, without adding it to a data package first.** On a
  stack-scoped credential an admin lost every table made from an uploaded file, their own
  included; such an admin now reads the tables of the collections they created or that are
  shared with them. The note under an uploaded spreadsheet no longer says collection search
  finds it by name.
