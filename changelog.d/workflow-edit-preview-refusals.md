### Fixed
- **A workflow edit the server refuses is an answer the agent can fix, not a failed tool call.** When
  `workflow_edit_preview` sends operations of the wrong shape (an `insert` with an action's name as its kind, an
  unknown field), an unknown `base_version`, or `working_copy` in a turn that carried none, the MCP tool now
  answers `{"refused": true, "checked": false, "valid": false, "errors": [{"code", "path", "message"}]}` instead
  of an error. The designer reads the errors and sends the corrected list, the refused operations are no longer
  handed to the diagram editor, and the Inbox's tool error rate no longer counts these as failures.
