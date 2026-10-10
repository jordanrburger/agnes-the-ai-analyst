### Added
- **`agnes admin store submissions list|retry|override`.** Admins can list the store review queue, re-queue a held or blocked review and force-publish a blocked submission from the terminal. `override` requires `--reason` (4-2000 characters) and always publishes.

### Changed
- **A blocked store submission now says what to fix.** `agnes store status`, `GET /api/store/entities/{id}/status` and the `store_status` MCP tool return the reviewer's findings (severity, file, message, fix hint) and the content-quality issues instead of only a summary.
- **A duplicate store name names the entity holding it.** The `409 conflict_owner_name` on create and rename is now structured and carries the conflicting entity's id, name, type and status plus a next step.
