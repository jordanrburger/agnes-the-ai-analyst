### Added
- **A workflow step can use any tool of a connection.** `call: tool.read` and
  `call: tool.write` name a connection binding, the tool and its arguments, so
  an author is no longer limited to the built-in actions, for example listing
  the accounts of a SaaS admin tool and opening a ticket for IT. A tool counts
  as a read only when an admin marked it read-only; every `tool.write` needs an
  agent or person approval that shows the exact arguments, is sent once, and a
  call that times out is settled by a person, never repeated by itself. Each
  step's tool is pinned when the workflow is activated: if an admin changes
  its inputs or whether it changes things, readiness turns red and runs stop
  before calling it. See [Workflows](/documentation/workflows).
