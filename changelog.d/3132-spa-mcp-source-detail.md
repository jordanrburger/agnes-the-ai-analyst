### Changed

- `GET /api/admin/mcp-sources/{source_id}` and the MCP tool endpoints the source detail page reads now declare typed response models in the OpenAPI schema. The source detail endpoint also accepts the `connected` / `connect_error` query the OAuth callback redirects with and returns a `connect_result` carrying the resolved message.

### Internal

- Staged React head for `/admin/mcp-sources/{source_id}` (not yet served to users): a `DetailPage` with the vault secret, OAuth client and personal token forms, discover-tools in `EditableRows`, and a link to the builder in place of the inline configuration form.
