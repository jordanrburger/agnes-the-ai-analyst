### Added
- **The workflow diagram editor lists the tools of a connection.** A workflow with a connection binding now offers that
  connection's tools in the Action step's list, in a group called "Tools of" and the binding's name, and in the **+**
  menu's "Find an action". Picking a tool makes the step read when an admin marked the tool read-only and change
  something otherwise, and a tool step's **Tool** field is a list of the connection's tools instead of free text. Its
  **Arguments** are drawn from the tool's input schema, with a value from an earlier step allowed in a text or number
  argument, and an agent step can switch on each read-only tool of a connection where everyone signs in as themselves.
  The editor reads the list from the new `GET /api/workflows/connection-tools?connection=<id or name>`. Nothing changes
  in the workflow language or in how a step runs.
