### Changed

- `GET /api/admin/data-sources/{source_type}/tables` now documents its response: `SourceTablesListing` (`source_type`, `database`, and `schemas` with their tables and table types). The wire shape is unchanged.

### Internal

- Data sources: the staged React Add source wizard gains Snowflake.
  - **Connect:** account, user, password or key-pair (with an optional passphrase), database, warehouse and role. It also has an opt-in to sync semantic views. Confirmations appear when a change repoints registered tables or widens access, and the previous authentication mode is restored when a credential write fails during a switch.
  - **Tables:** pick tables from the account's schemas, or name them by hand, as live or saved queries.
  - **Then:** bundle and share them as for the other sources.
- The page itself still serves the Jinja version.
