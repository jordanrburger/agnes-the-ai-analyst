### Fixed
- **An admin on a narrowed credential no longer gets the admin view of the
  Library or of the web-chat prompt.** With a `surface='stack'` credential
  (the token `agnes init` / `agnes login` mint, an MCP connector, the
  web-chat sandbox), `GET /api/library/collections/{slug}` and the Library
  file page no longer report Share, Manage, admin status or the SharePoint
  permission list for a collection the admin reaches through a grant, and
  the Library index counts a collection's facts with the credential's own
  read scope instead of the admin total. The web-chat sandbox's workspace
  prompt and data overview now list only the collections and tables the
  sandbox credential can read, so an admin's chat is no longer told about
  other people's private collections it would be refused. A browser session
  and a full-surface token are unchanged.
