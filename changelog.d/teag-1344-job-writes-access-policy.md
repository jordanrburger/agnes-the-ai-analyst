### Added
- **A service app job can write a table's access policy.** With the `synced_row_rules` switch on, an admin gives a service account the new job right **Write access policies** (`write:access-policies`), and the jobs of the apps bound to it replace the access policy of the tables the account may write through `PUT /api/access-policies/{table_id}`. The write runs through the same code as an admin's edit, so every check of the admin route applies; each write is audited with the app's deployment and commit, and the table shows the service account as the policy's last editor.

- Admins manage each service account's **Access policy tables** in its detail page or with `agnes admin service-account policy-tables list|add|remove`. One account may write a table; this grants no data access. New allowances apply to the next job run, and removal is serialized with in-flight writes and takes effect immediately after completion. Re-adding an allowance does not revive an older run. The feature requires Postgres app-state.
- Policy-writing jobs can read only the synchronization times of named mapping tables and the existence and ownership of a named full-access group through `POST /api/access-policies/context`, without table contents, schemas or group members.

### Fixed
- App job containers check out the commit recorded for the deployed job and pass repository credentials through a host-bound Git credential helper instead of clone arguments.
- Local table samples and scans can evaluate access policies that depend on populated mapping tables.
