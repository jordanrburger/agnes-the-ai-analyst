### Changed

- `/admin/data-sources` now renders the React page.
  - **Cards:** each source shows its status, connection identity and pipeline.
  - **Detail panel:** every per-source control of the previous page is here:
    - rename, test and delete;
    - tokens, the semantic-layer token, the bound project and the default project;
    - BigQuery enforcement;
    - chat tools and their grants;
    - importing a Keboola source configured in instance settings.
  - **Add source wizard:** covers Keboola, BigQuery, Snowflake and Databricks (connect, choose tables, bundle them into data packages, share them with groups). It points to CSV/files and Jira.
  - **SharePoint:**
    - connect, scope and share;
    - run, stop and watch crawls, with retries, crawl history, completeness and claim extraction;
    - access: sharing, captured permissions, site-group mapping, Permission Walk and Permission Refresh, document permissions;
    - settings: credential, crawl schedule and filter, claim extraction policy, configuration, redaction and shard previews;
    - the legacy split, consolidate and merge tools.
  - The previous page stays available at `/_legacy/admin/data-sources`.
