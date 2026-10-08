### Changed

- The Connect your editor page (`/mcp-connect`) is now a React page. Each editor keeps its own tab, now with the editor's icon, and its config sits in a copy field that shows `<your-token>` until you generate a token. A generated token stays masked in the snippet until you reveal it, and the copy button always copies the real value. `GET /api/mcp-connect` returns each editor's `icon_url`. The page no longer has a `/_legacy/mcp-connect` twin.
