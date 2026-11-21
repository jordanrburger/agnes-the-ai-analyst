### Changed
- **Directory sync reads each identity provider once and says plainly when a permission is missing.** Group sync
  writes the profile it already reads; the company-wide pass runs on the Group Source's own clients, so Google
  works keyless; the Sync tab, the Directory banner, the group-source pages, `agnes admin directory sync status`
  and `admin_directory_sync_status` name the permission, where to grant it, what is missing without it and
  when group sync stops too. A refusal that comes after a token was issued never
  asks for the scope that token proves: Okta names the Read-only Administrator role and Google the admin's role.
  The Google group source card's **Last failure** shows only provider-wide failures, no longer a user with no
  groups. See [Directory](/documentation/admin-directory).
