### Fixed

- Publishing a new artifact version with a title (`agnes artifact update --title`, MCP `artifact_update`, `POST /api/artifacts/{id}/versions` with `title`) now renames the artifact too. Before, the version was published but the artifact kept its old name with no warning. A version without an explicit title still leaves the name alone.
