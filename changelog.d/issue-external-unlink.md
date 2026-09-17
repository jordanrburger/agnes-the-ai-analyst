### Added
- **A stuck issue report can be released from its external support tracker.**
  Once `external_key` is set the tracker owns the report's status and the
  local Resolve answers `409 externally_managed` on REST, CLI, MCP and
  `/admin/issues` alike — so a key set wrongly (a sender pushing the wrong
  `issue_id`, or a tracker that was decommissioned) left the report
  unresolvable with SQL against the database as the only recovery. `POST
  /api/admin/issues/{id}/unlink-external` (admin, `{reason}`), `agnes admin
  issue unlink <id> --reason "<why>"` and the `issue_unlink_external` MCP
  tool clear the link so it resolves locally again. The `reason` is required
  and recorded as `issue.external_unlinked`; the refusal's hint and the
  `/admin/issues` banner now name the command. It releases rather than
  severs — a tracker that still holds the item re-asserts ownership on its
  next push — and answers `409 not_externally_managed` when there was no
  link. See `docs/api-reference.md` → `/api/issues`.
