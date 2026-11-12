### Added
- **Service accounts for automations, behind the `service_accounts_v2`
  switch (off by default).** A service account now names an owner group and
  a purpose, gets its own `svc:<slug>` group, and may hold only data-sharing
  grants (data packages, collections and their files, MCP servers,
  artifacts); adding it to a group with any other right, or granting such a
  right to its group, is refused with the account, group and right named. A
  service account can no longer join the Everyone group. An admin can mint
  its token with the token scope `read:data`, so a leaked CI token can only
  read data. A service account's token minted without an expiry lasts
  `service_accounts.default_token_ttl_days` (90), and every admin gets one
  Needs you item `service_accounts.expiry_warning_days` (14) before it
  expires. New CLI: `agnes admin service-account show` and `update`, and
  `--purpose`, `--owner-group`, `--no-group` and `--scope` on `create` and
  `token`. See `/documentation/service-accounts`.
