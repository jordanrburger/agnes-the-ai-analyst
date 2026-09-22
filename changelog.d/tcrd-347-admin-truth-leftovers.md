### Fixed
- **Admin sources & wizards.** The three remaining "connect a source" CTAs
  (two on Tables, one on the Library create menu) now open the add-source
  wizard directly instead of landing on the plain list. Any connection —
  not just SharePoint — can now be renamed from its overflow menu or its
  Name fact, so a half-finished Keboola connection stuck at its generated
  "Untitled project &lt;epoch&gt;" name is reachable through Rename, not
  just Delete. Rotate storage token / Semantic-layer token / Make default
  project no longer appear on a Snowflake/Databricks/BigQuery/Jira/local
  row's overflow menu — they are Keboola-only concepts. "Rotate storage
  token" reads "Set token" when no token was ever set. Finishing the
  Snowflake wizard no longer reopens an empty wizard on reload. The Data
  page's lede now names all seven connector types the picker offers.
- **Access page.** The corpus-file preview note now shows the total file
  count next to "not every file is listed". The tier sentence and the
  column key's facet now use the same Automatic/Optional vocabulary
  instead of disagreeing (Required/Available vs. Automatic/Optional).
  Deleting the seeded Everyone group's membership now returns a 409
  explaining that Everyone is automatic membership, instead of a
  misleading 404.
- **Docs, marketplace, store & tokens.** The Jira setup-recipe link in the
  add-source wizard now points at `docs/DATA_SOURCES.md` instead of a
  deleted file. A marketplace sync's bad-input errors (`ValueError`) now
  return 400 instead of the generic 500. A contributed skill's group grant
  now carries `assigned_by`, matching every other grant-writing call site.
  The tokens page explains what a token grants, and its empty state no
  longer offers to "clear filters" when none are set. The user-list Active
  checkbox now confirms before deactivating a human user, matching the
  detail page and the service-account toggle. The review queue's Status
  column now shows a human label ("In review", "Blocked", "Review error")
  instead of the raw enum. The flea-market plugin detail page's title and
  hero now run through the same display-name filter the admin queue uses.
  A quarantine-adjacent tooltip no longer points admins at an Override
  button that only exists on the submission detail page. Two settings
  hints on the server-config page no longer contradict the code they
  describe (stack auto-membership's true default; how many sections are
  actually editable).
- **Create menu.** "Connect an MCP source" is now "Connect a tool server",
  and it plus "Connect a source" now appear before "New data package" —
  a package depends on having a source or tool connected first. "Build an
  agent template" is now hidden when the agent-profiles feature is
  disabled, matching the gate `/agents` itself already uses — the menu no
  longer offers to build a template that has nowhere to be consumed.
