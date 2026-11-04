### Changed

- When a per-viewer artifact query fails because your own source account is not connected or has expired, the artifact data read (`GET /api/artifacts/{id}/data/{name}`, `agnes artifact query`, the `artifact_query` MCP tool) now names that connection in `error_connection` (`key`, `label`), and Home's **Connect your account** opens that connection in Settings → Connections instead of the whole list.
