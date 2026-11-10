### Added
- **The SharePoint completeness report lists folders that no scope covers.**
  When a connection has two or more folder scopes under one parent folder,
  every other folder under that parent is listed as never crawled: for
  example a customer folder created after the scopes were confirmed. It
  appears as **Folders no scope covers** in the source card's
  **Completeness** panel and in `agnes admin sharepoint completeness`, and
  as `uncovered_folders` in the API. Nothing about what is crawled changes;
  add a folder as a scope to crawl it.
