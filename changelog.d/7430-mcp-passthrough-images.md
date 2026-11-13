### Added
- **An image returned by a tool on a connected MCP source now reaches the agent.**
  A tool that answers with a picture, such as a dashboard view rendered as PNG,
  used to look like "completed with no output"; with the new rollout switch
  `mcp_passthrough_images` (off by default, `/admin/server-config` → **Images
  from MCP tools**) the image reaches the agent as an image in web chat, agent
  runs (including agents on the in-process tool runtime), the `agnes mcp`
  bridge and the MCP server, and the REST passthrough
  response carries it in a new `images` list (empty while the switch is off).
  Each image is checked first (PNG, JPEG, GIF or WebP matching its declared
  type, not animated, within the `mcp.passthrough_image_*` limits: 3.5 MB an
  image, 7 MB and 4 images a result, 8,000 pixels a side, 20 million pixels);
  one that fails is withheld, never cut, and a one-line note says what was
  returned and what was withheld. Images from a tool that masks personal
  fields and from a result that reports or reads as an error are always
  withheld. The
  `mcp.passthrough_call` and `mcp.tool_call` audit rows count received,
  delivered and withheld images, never their content. Independently of the
  switch, the image bytes in a tool result now count toward the response size
  budget an artifact's MCP data fetch enforces, so an image can no longer slip
  past it. See [Admin guide](/documentation/admin-guide).
