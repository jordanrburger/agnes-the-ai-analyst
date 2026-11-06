### Added
- **Artifacts know where they came from, and the list can filter by it (off by default).** Every
  artifact now has an Origin, set when it is created and never changed: `agent` when an agent made
  it, `person` otherwise, and the archive's value (`confluence`, `notion`) for an import. Behind the
  rollout switch `confluence_import` (#6640) the Artifacts page gets an Origin filter (People,
  Agents, Confluence, Notion; a value shows once it has artifacts) with counts that ignore your own
  Origin choice, and `origin` works on `GET /api/artifacts`, `/api/artifacts/facets`,
  `agnes artifact list --origin` and the MCP `artifact_list`; while the switch is off an explicit
  `origin` answers `404 confluence_import_disabled`. A ZIP export of a non-person artifact keeps its
  Origin (required capability `origin`) and an archive that needs it is refused while the switch is
  off. Existing agent-made artifacts are backfilled as `agent`.
