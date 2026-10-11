### Added
- **Microsoft Entra ID group source.** An admin can now connect an Entra app
  registration (directory ID, application ID, client secret with
  `User.Read.All` + `GroupMember.Read.All` application permissions) under
  Group sources, and Agnes re-reads each active user's transitive Entra groups
  through Microsoft Graph at most every 15 minutes, independently of how they
  signed in. It writes the same `microsoft_sync` memberships and
  `entra:<object id>` groups the Microsoft sign-in sync writes, so a person
  removed from a group in Entra loses the Agnes group, its grants and its
  `$user_groups` policies within 15 minutes instead of at their next sign-in;
  a disabled or deleted Entra account loses them the same way, and a Graph
  outage leaves them untouched. Configure it in the Group sync card of
  `/admin/server-config` or with `agnes admin group-source entra …`; the
  endpoints live under `/api/admin/group-sources/entra` (Postgres app-state
  only). See `docs/auth-group-sources.md`.
