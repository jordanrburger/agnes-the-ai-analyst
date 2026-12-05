### Added
- **Import a Confluence Space into Artifacts.** With `confluence_import`, `artifact_knowledge_spaces` and
  `artifact_space_reader` on, an admin opens **Import knowledge** on the Artifacts page and works through
  four steps. **Connect** links one Confluence Cloud site with Atlassian (OAuth 2.0) or an API token; the
  site is `knowledge_import.confluence.allowed_site` (empty refuses every connection), the OAuth app is
  `knowledge_import.confluence.client_id` with the vault secret `confluence_import/client_secret`, and an
  import closes and wipes its credentials `knowledge_import.credential_max_age_days` (14) after it was
  connected. **Inventory** lists what the connected account can see without copying page content, can be
  cancelled and resumed, and its report flags groups matching `knowledge_import.review_group_patterns`.
  **Import** previews the plan of one Space (Spaces, artifacts, pages, what is left out) and, once confirmed,
  imports it: the Confluence Space becomes a Space in Artifacts, each top-level page with the pages under it
  becomes one owner-only artifact with a page tree, every page version, comments, original authors and dates,
  the Origin and every attachment version under its file name, and a larger subtree becomes a nested Space
  (`knowledge_import.artifact_max_pages`, `knowledge_import.space_max_depth`). Restricted pages are left out
  with the reason, a Confluence database becomes a Sheet when Sheets are on, and a Space whose earlier
  imported artifacts are in the trash is refused until they are restored or deleted. **Verify** reads an
  imported Space again and compares every page, version, file, comment, link and database cell with what
  was stored; the verdict is **Nothing lost** only when nothing needs attention, and the full check results
  can be downloaded. Admin routes are under `/api/knowledge-imports`; the jobs are `knowledge-import-sweep`,
  `knowledge-import-inventory` and `knowledge-import-run`. Postgres only. See `/documentation/artifacts`.
- **Links between imported Confluence pages keep working.** A link to a page of the connected site opens
  the imported page through `/p/confluence/{cloud_id}/{page_id}`, signing the reader in first when needed,
  and explains when the page was not imported. The reader shows an artifact's page tree in a sidebar, up to
  `knowledge_import.page_tree_max_nodes` (150) pages.

### Changed
- **The worker's light lane has a configurable slot count**, `worker.light_concurrency` (default 2, 1 to 16,
  read each time a light job is claimed); a Space import handles up to `knowledge_import.concurrency` (default 4)
  artifacts at once. An artifact page tree may now be 30 levels deep instead of 11, and an artifact archive can
  carry each uploaded file's original name (capability `asset_names`).
