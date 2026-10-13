### Fixed

- A busy instance no longer stalls when many people start sessions at once: the self-scoped access read (`GET /api/me/effective-access`, which every MCP `server_info` call makes) reads the table registry once instead of once per table and runs off the event loop, and the admin setup chain in the rail is refreshed in the background instead of inside page rendering.
