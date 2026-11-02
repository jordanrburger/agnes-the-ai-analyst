### Fixed
- On an instance with more than 200 design systems, the Systems tab search, the
  design-system picker of a library file's Publish dialog and of the New
  artifact dialog, the starter design-system offer, `agnes design-system list`
  and the `design_system_list` MCP tool now see every design system, not only
  the 200 most recently updated. `GET /api/design-systems` takes optional `limit` (default 200, at most 1000),
  `order=id` and `after=<id>` parameters to read the whole catalogue page by
  page; without them the response is unchanged.
