### Changed
- **Reports show progress while they fetch numbers from MCP tools.** Instead of
  only the author's "Loading..." for up to a minute, the reader status bar says
  how far the reader's own refresh has got, for example "Fetching numbers from
  Linear and GitHub: 1 of 2 sources done, 9 pages received", then "Computing
  numbers..." until the data arrives. A new reader-host route
  `GET /p/{share_id}/fetch-progress` answers the caller's own run only, after
  the same checks as a refresh, and authors can show the same progress in a
  panel with `Agnes.onProgress(fn)` or the `agnes:data-progress` event. Behind
  `artifact_mcp_live_data`.
