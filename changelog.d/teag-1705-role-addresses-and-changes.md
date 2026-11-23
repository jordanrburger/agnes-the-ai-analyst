### Added
- **Name a role instead of a person, and see what changed in the directory.** With the People
  section on, `agnes directory resolve ADDRESS`, `GET /api/directory/resolve` and the
  `directory_resolve` MCP tool (offered in every chat and to every agent) say who holds a role
  right now: `lead:<unit path>`, `manager:<email>` or `responsible:<topic>`, with why and since
  when, or why nobody does. `agnes directory changes [--since 7d]`, `GET /api/directory/changes`
  and the `directory_changes` MCP tool list who joined, left, moved unit, changed manager or
  title, newest first; an admin also sees agents whose owner was deactivated. The log starts
  with this release. A workflow binding of kind `role` (`{role: "lead:Finance / Controlling"}`)
  stands wherever a person approves or answers a human step: it is resolved when the step runs,
  the audit log records which address went to whom, and the readiness check reports an address
  that no active person holds. A role binding is not accepted as an email recipient, because
  the disclosure acknowledgements are given per fixed address.

### Fixed
- **Role addresses and directory changes.** A hidden member is never named as a manager in the
  changes, and `manager:<email>` of a hidden person is refused like any unresolved role; a workflow
  role binding keeps the account it resolved instead of the oldest account with that email;
  `GET /api/directory/changes`, `agnes directory changes` and `directory_changes` read older
  entries with `cursor` and answer `data`, `has_more` and `next_cursor`; names in the changes and
  in manager roles follow the account first, then the directory.
