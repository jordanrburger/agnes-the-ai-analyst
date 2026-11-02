### Internal
- The MCP tool parity guard builds the streamable MCP server the same way the
  app mounts it, instead of booting a whole seeded app to read its tool list.
  The check takes about 4 s instead of about 20 s and no longer hits the
  60-second test timeout on the single-CPU queue-guards runner.
