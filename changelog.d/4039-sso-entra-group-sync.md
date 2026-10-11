### Fixed
- **Signing in through external SSO with the Microsoft Entra ID preset can now
  put people into their Entra groups.** With the new switch
  `auth.sso.group_sync_enabled` on (`/admin/server-config`, off by default,
  no restart), each SSO sign-in reads the user's transitive group memberships
  from Microsoft Graph and mirrors them into the same `entra:<object id>`
  groups and `microsoft_sync` memberships the Microsoft sign-in writes, so
  admins no longer rebuild every audience by hand. The customer's Entra admin
  must grant the delegated `GroupMember.Read.All` permission first; a Graph
  error leaves memberships untouched and never blocks sign-in. See
  `docs/auth-sso-entra.md`.
