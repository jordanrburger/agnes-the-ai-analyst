### Fixed
- **Every page list's search survives a reload, Back and a shared link.** The last 45
  page searches that kept their term in memory (admin Access, Agents topics and runs, the
  Inbox share-request review, Improvement, Semantic layer, Session analysis, Store lint,
  Studio suggestions, Tokens, People, Adoption, Activity, Home, Linked apps, MCP sources,
  workflow versions, working copies, artifact detail sections, the Knowledge explorer and
  more) now keep it in the page address. A page with several lists gives each its own
  parameter (`members_q`, `runs_q`, `pages_q`, …); the main list keeps `q`. Old
  `/admin/tokens?user=<email>` links still open the filtered list.
