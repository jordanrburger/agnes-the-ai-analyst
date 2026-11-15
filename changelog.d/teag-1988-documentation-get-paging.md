### Fixed
- **The MCP tool `documentation_get` reads long documentation pages again.** The
  admin guide and the artifacts page had grown past the 100,000-character tool
  output cap, so the tool refused them and chat agents and MCP clients could
  not read them. A page over the cap now comes in consecutive parts cut at line
  ends: the response says `truncated` and gives a `next_offset`, and calling
  again with `offset` set to it returns the next part. A page under the cap
  still comes whole in one call. `GET /api/documentation/{slug}` and
  `agnes docs show` are unchanged.
