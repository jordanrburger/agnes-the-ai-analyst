### Changed

- The MCP source admin API now declares the response shape of create, introspect, grant, OAuth client register/configure and tool-create, so they appear typed in the OpenAPI schema. When no public URL is set, `POST /api/admin/mcp-sources/{id}/oauth/register` now answers with a structured `{"error": "public_url_not_configured", "message": …}` detail instead of a plain string. An OAuth discovery failure now carries `manual_client: true` when the admin can recover by entering the client details by hand.
