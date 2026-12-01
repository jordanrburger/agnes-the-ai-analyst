### Added
- **An agent can add rows to a hosted data app's own tables.** With agent access to
  data apps on, an app whose owner turned agent access on and named the agent under
  **Limit to these agents** accepts rows from that agent through `agnes app tables
  append`, the `data_app_table_append` tool or the REST append route, when both the
  agent's owner and the person it runs for can edit the app. A scheduled agent can
  so keep its state in the app's tables. The agent can only append: declaring and
  deleting tables stay with the app's editors. Rows are stamped `agent:<agent id>`
  and the audit entry names the agent. See [Data apps](/documentation/data-apps).
