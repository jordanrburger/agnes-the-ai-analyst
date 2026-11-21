### Changed
- **People colours up to 2,000 members of a group, loaded in one request.**
  With Groups lit, each coloured group now loads in one call instead of page by
  page, and a group larger than that says "first 2,000 of N members" (it was
  1,000). `GET /api/directory/groups/{group_id}` takes `limit` up to 2,000 (100
  stays the default), and so do `agnes directory group --limit` and the MCP
  `directory_group` tool. See [People](/documentation/people).
- **The People List search answers to `/` again and Nobody matches offers a way
  out.** `/` jumps to **Find a person, unit or group** on both tabs, and when
  nobody on the List matches, **Clear search and filters** empties the search
  and puts Display back to its defaults.
- **An exported org chart shows the group colours.** With Groups lit, the PNG
  and SVG export draws each card's group dots in their places and adds a key
  under the chart naming the group of each colour with its member count.
