### Changed
- **Report numbers from MCP tools load faster.** Within one refresh, calls to
  the same source for the same reader reuse one connection instead of
  connecting and signing in again for every page, and a page-paged fetch that
  declares the new `paging.total_path` (GitHub search: `total_count`) asks for
  its later pages in parallel while keeping rows in page order. A stale total
  never cuts rows: the first short page ends the fetch, and full pages past the
  total carry on page by page. The new `artifacts.limits.max_fetch_page_concurrency`
  (default 4, 1 to 10, Server settings) caps how many MCP tool calls one
  reader's refresh makes at once. Behind `artifact_mcp_live_data`.
