### Added
- **A page for each service account, behind the `service_accounts_v2`
  switch.** On People, a service account's name opens
  `/admin/service-accounts/<id>`: its owner group, purpose, groups, grants and
  tokens, with Edit, Deactivate, Mint token and Revoke. The New service
  account dialog takes a purpose and an owner group and can skip the account's own group, and the Mint token
  dialog takes an expiry in days and mints a read-only token (`read:data`)
  unless **Only read data** is unticked. The Needs you item about an expiring
  service account token opens the account's page. See
  `/documentation/service-accounts`.
