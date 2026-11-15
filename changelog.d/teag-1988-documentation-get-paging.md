### Fixed
- **The MCP tool `documentation_get` reads long documentation pages again.** The
  admin guide and the artifacts page had grown past the 100,000-character tool
  output cap, so the tool refused them and chat agents and MCP clients could
  not read them. Pages are now paged like `documentation_api`: a short page
  comes whole in one call, a longer one in consecutive parts of at most about
  20,000 characters, each ending at a line end unless one line is longer than a
  part. The response says `truncated` and gives a `next_offset`; calling again
  with `offset` set to it returns the next part. `GET /api/documentation/{slug}`
  and `agnes docs show` are unchanged.
