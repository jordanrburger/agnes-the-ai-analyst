### Added
- **Groups kept by the Power BI sync, behind the `synced_row_rules` switch
  (off by default).** A Power BI sync job running as a service account can
  create, fill and delete groups named `pbi:<model ID>`, `pbi:<model ID>::all`
  and `pbi:<model ID>:<role>` through `/api/sync/groups`. Only the account
  that first wrote a model's groups may change them, every write carries the
  time Power BI was read and an older one is refused, and members are matched
  through linked Entra identities, never service accounts. Admins see these
  groups as **Synced from Power BI**, read-only. Nobody can create or rename a
  group into the `pbi:` prefix. Deleting a service account that owns such
  groups asks for confirmation first (`agnes admin remove-user --force`).
